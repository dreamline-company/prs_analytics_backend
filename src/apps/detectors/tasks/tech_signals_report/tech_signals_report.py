"""Утренний отчёт «Сигналы для технолога» за вчерашние сутки и его рассылка.

    python -m apps.detectors.tasks.tech_signals_report.tech_signals_report
    python -m apps.detectors.tasks.tech_signals_report.tech_signals_report \\
        --date 2026-12-08 [--rebuild] [--resend] [--no-mail] [--dry-run]

Celery ``detectors.tech_signals_report.build`` в 07:40 местного — после отчёта
«Обрыв штанг» (07:35), R9 за вчера (04:10) и ночных загрузок ABAI. Отчёты
берутся тем же use case, что и API: готовые — из кэша, отсутствующие —
собираются (по всем НГДУ сразу). Письмо одно на дату и НГДУ: общий список
ведомостей и список этого НГДУ; отправленное повторно не уходит (поля
``mail_*``), повтор — только ``--resend``. Без SMTP_HOST письмо не
отправляется, а логируется (dry run).
"""

import argparse
import asyncio
from datetime import date, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from apps.celery_app import celery_app, run_async
from apps.detectors.dto.internal.repositories.tech_signals_report import (
    UpdateTechSignalsReportMailDTO,
)
from apps.detectors.dto.internal.tech_signals_report import TechSignalsReportDTO
from apps.detectors.models.tech_signals_report import (
    TECH_SIGNALS_MAIL_STATUS_FAILED,
    TECH_SIGNALS_MAIL_STATUS_SENT,
)
from apps.detectors.repositories.tech_signals_report import (
    DetectorTechSignalsReportRepository,
)
from apps.detectors.services.daily_sheet.mail import (
    parse_recipients,
    parse_recipients_by_ngdu,
)
from apps.detectors.services.r2_loss_report.builder import local_now
from apps.detectors.services.tech_signals_report.errors import (
    TechSignalsReportDataNotReadyError,
)
from apps.detectors.services.tech_signals_report.mail import (
    build_message,
    recipients_for,
)
from apps.detectors.use_cases.get_tech_signals_report import (
    GetTechSignalsReportUseCase,
)
from apps.files.errors import FileMissingError
from apps.files.services.file import FileService
from apps.models_registry import *  # noqa: F403
from core import get_logger
from core.settings import get_settings
from shared.database.s3.storage import AiobotoFileStorage
from shared.database.sql.setup import session_makers
from shared.dependencies.db import (
    get_aioboto_client_factory,
    get_aioboto_presign_client_factory,
)
from shared.integrations.mail import SmtpMailer, smtp_config_from_settings

logger = get_logger(__name__)
settings = get_settings()

TECH_SIGNALS_REPORT_TASK = "detectors.tech_signals_report.build"
_ERROR_MAX_CHARS = 1000


class TechSignalsReportJob:
    def __init__(
        self,
        *,
        report_date: date | None = None,
        rebuild: bool = False,
        mail: bool = True,
        resend: bool = False,
        dry_run: bool = False,
    ) -> None:
        self.report_date = report_date or (local_now().date() - timedelta(days=1))
        self.rebuild = rebuild
        self.mail = mail
        self.resend = resend
        self.dry_run = dry_run
        self.storage = AiobotoFileStorage(
            bucket_name=settings.S3_BUCKET_NAME,
            client_factory=get_aioboto_client_factory(),
            presign_client_factory=get_aioboto_presign_client_factory(),
        )

    async def run(self) -> list[TechSignalsReportDTO]:
        async with session_makers["app"]() as session:
            try:
                reports = await GetTechSignalsReportUseCase(
                    session,
                    storage=self.storage,
                ).execute(self.report_date, rebuild=self.rebuild)
            except TechSignalsReportDataNotReadyError:
                logger.warning(
                    "Tech signals report %s: no R2 station telemetry — not built",
                    self.report_date,
                )
                return []
            if self.mail:
                for report in reports:
                    await self._send(session, report)
            return reports

    async def _send(self, session: AsyncSession, report: TechSignalsReportDTO) -> None:
        repo = DetectorTechSignalsReportRepository(session)
        stored = await repo.get(report.report_date, report.ngdu_id)
        if (
            stored is not None
            and stored.mail_status == TECH_SIGNALS_MAIL_STATUS_SENT
            and not self.resend
        ):
            logger.info(
                "Tech signals report %s %s: already mailed",
                report.report_date,
                report.ngdu_name,
            )
            return
        recipients = recipients_for(
            report.abai_ngdu_id,
            default=parse_recipients(settings.DAILY_SHEET_MAIL_TO),
            by_ngdu=parse_recipients_by_ngdu(settings.DAILY_SHEET_MAIL_TO_BY_NGDU),
        )
        if not recipients or report.file_id is None:
            logger.warning(
                "Tech signals report %s %s: nothing to mail "
                "(recipients=%s, file_id=%s)",
                report.report_date,
                report.ngdu_name,
                len(recipients),
                report.file_id,
            )
            return

        files = FileService(session, self.storage)
        try:
            _, payload = await files.download(report.file_id)
        except FileMissingError:
            # Объекта нет в бакете — пересобрать и взять новый файл.
            logger.warning(
                "Tech signals report %s: file %s missing in S3, rebuilding",
                report.report_date,
                report.file_id,
            )
            rebuilt = await GetTechSignalsReportUseCase(
                session,
                storage=self.storage,
            ).execute(report.report_date, ngdu_id=report.ngdu_id, rebuild=True)
            report = rebuilt[0]
            if report.file_id is None:
                return
            _, payload = await files.download(report.file_id)
        message = build_message(
            report,
            payload=payload.getvalue(),
            recipients=recipients,
            sender=settings.SMTP_FROM,
        )
        smtp = smtp_config_from_settings(settings)
        if smtp is None and not self.dry_run:
            logger.warning(
                "Tech signals report mail: SMTP_HOST/SMTP_FROM not set — dry run",
            )
        if smtp is None or self.dry_run:
            logger.info(
                "Tech signals report mail (dry run) %s to=%s subject=%r",
                report.report_date,
                recipients,
                message["Subject"],
            )
            return
        try:
            await SmtpMailer(smtp).send(message)
        except Exception as exc:
            logger.exception(
                "Tech signals report %s %s: mail failed",
                report.report_date,
                report.ngdu_name,
            )
            await repo.update_mail(
                report.report_date,
                report.ngdu_id,
                UpdateTechSignalsReportMailDTO(
                    mail_status=TECH_SIGNALS_MAIL_STATUS_FAILED,
                    mail_recipients=recipients,
                    mail_error=repr(exc)[:_ERROR_MAX_CHARS],
                ),
            )
        else:
            await repo.update_mail(
                report.report_date,
                report.ngdu_id,
                UpdateTechSignalsReportMailDTO(
                    mail_status=TECH_SIGNALS_MAIL_STATUS_SENT,
                    mail_recipients=recipients,
                    mail_sent_at=local_now(),
                ),
            )
            logger.info(
                "Tech signals report %s %s mailed to %s recipients",
                report.report_date,
                report.ngdu_name,
                len(recipients),
            )
        await session.commit()


@celery_app.task(name=TECH_SIGNALS_REPORT_TASK)
def build_tech_signals_report(report_date: str | None = None) -> None:
    run_async(
        TechSignalsReportJob(
            report_date=date.fromisoformat(report_date) if report_date else None,
        ).run(),
    )


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Сигналы для технолога (R2, R9)")
    parser.add_argument("--date", type=date.fromisoformat, default=None)
    parser.add_argument("--rebuild", action="store_true")
    parser.add_argument("--no-mail", action="store_true")
    parser.add_argument("--resend", action="store_true")
    parser.add_argument("--dry-run", action="store_true", help="Не отправлять письмо")
    return parser.parse_args()


async def main(args: argparse.Namespace) -> None:
    reports = await TechSignalsReportJob(
        report_date=args.date,
        rebuild=args.rebuild,
        mail=not args.no_mail,
        resend=args.resend,
        dry_run=args.dry_run,
    ).run()
    if not reports:
        print("Нет телеметрии станций R2 за дату — отчёт не собран")  # noqa: T201
        return
    for report in reports:
        print(  # noqa: T201
            f"{report.report_date} {report.ngdu_name}: скважин {report.wells_count}, "
            f"недобор {report.total_oil_loss} т/сут, file_id={report.file_id}",
        )
        for row in report.rows:
            print(  # noqa: T201
                f"  {row.well_name:10} {row.oil_loss!s:>6}  {row.group:40} "
                f"{row.confirmation}",
            )


if __name__ == "__main__":
    asyncio.run(main(_parse_args()))
