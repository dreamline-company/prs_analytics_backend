"""Отчёты «Сигналы для технолога» за дату: сохранённые или собранные сейчас.

Сборка без LLM укладывается в секунды–десятки секунд; отсутствующий или
устаревший отчёт собирается прямо в запросе — сразу по всем НГДУ (отбор ЭВН
общий), следующий запрос отдаёт готовое.
"""

from datetime import date, datetime, time, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from apps.detectors.dto.internal.tech_signals_report import (
    TechSignalsReportDTO,
    TechSignalsRowDTO,
)
from apps.detectors.models.tech_signals_report import (
    TECH_SIGNALS_STATUS_COMPLETED,
    DetectorTechSignalsReport,
)
from apps.detectors.repositories.tech_signals_report import (
    DetectorTechSignalsReportRepository,
)
from apps.detectors.services.daily_sheet.targets import list_target_ngdus
from apps.detectors.services.r2_loss_report.builder import local_now
from apps.detectors.services.tech_signals_report.builder import (
    TechSignalsReportBuilder,
)
from apps.detectors.services.tech_signals_report.config import (
    CONFIG_VERSION,
    READY_AFTER_HOURS,
    REUSE_RECENT_MINUTES,
)
from apps.detectors.services.tech_signals_report.errors import (
    TechSignalsReportNgduNotFoundError,
)
from apps.detectors.services.tech_signals_report.render import file_name
from apps.files.services.file import FileService
from apps.org.use_cases.list_ngdus import LISTED_NGDU_ABAI_IDS
from shared.database.s3.storage import AiobotoFileStorage


class GetTechSignalsReportUseCase:
    def __init__(
        self,
        session: AsyncSession,
        *,
        storage: AiobotoFileStorage,
    ) -> None:
        self.session = session
        self.storage = storage

    async def execute(
        self,
        report_date: date,
        *,
        ngdu_id: int | None = None,
        rebuild: bool = False,
        expires_in: int = 3600,
    ) -> list[TechSignalsReportDTO]:
        """Отчёты подключённых НГДУ (или одного, по ``org.id``) со ссылками."""
        listed = {item.value for item in LISTED_NGDU_ABAI_IDS}
        targets = [
            ngdu
            for ngdu in await list_target_ngdus(self.session, ngdu_id=ngdu_id)
            if ngdu.abai_id in listed
        ]
        if ngdu_id is not None and not targets:
            raise TechSignalsReportNgduNotFoundError(details={"ngdu_id": ngdu_id})
        wanted = {ngdu.id for ngdu in targets}

        stored = {
            row.ngdu_id: row
            for row in await DetectorTechSignalsReportRepository(
                self.session,
            ).list_by_date(report_date)
        }
        now = local_now()
        if not rebuild and all(
            ngdu in stored and self.is_reusable(stored[ngdu], now=now)
            for ngdu in wanted
        ):
            reports = [self._from_stored(stored[ngdu.id]) for ngdu in targets]
        else:
            built = await TechSignalsReportBuilder(
                self.session,
                storage=self.storage,
            ).build(report_date)
            reports = [report for report in built if report.ngdu_id in wanted]

        files = FileService(self.session, self.storage)
        for report in reports:
            if report.file_id is not None:
                info = await files.get_download_info(
                    report.file_id,
                    expires_in=expires_in,
                )
                report.download_url, report.expires_at = (
                    info.download_url,
                    info.expires_at,
                )
        return reports

    @staticmethod
    def is_reusable(stored: DetectorTechSignalsReport, *, now: datetime) -> bool:
        """Готовый отчёт текущей версии правил: окончательный или свежий.

        Собранный до ``READY_AFTER_HOURS`` следующего дня (за сегодня или до
        ночных загрузок ремонтов, статусов и R9) пересобирается — но не чаще
        раза в ``REUSE_RECENT_MINUTES``: сборка идёт сразу по всем НГДУ.
        """
        if (
            stored.status != TECH_SIGNALS_STATUS_COMPLETED
            or stored.file_id is None
            or stored.config_version != CONFIG_VERSION
            or stored.built_at is None
        ):
            return False
        ready_from = datetime.combine(
            stored.report_date + timedelta(days=1),
            time(hour=READY_AFTER_HOURS),
        )
        recent = now - timedelta(minutes=REUSE_RECENT_MINUTES)
        return stored.built_at >= ready_from or stored.built_at >= recent

    @staticmethod
    def _from_stored(stored: DetectorTechSignalsReport) -> TechSignalsReportDTO:
        report = TechSignalsReportDTO(
            report_date=stored.report_date,
            ngdu_id=stored.ngdu_id,
            abai_ngdu_id=stored.abai_ngdu_id,
            ngdu_name=stored.ngdu_name,
            built_at=stored.built_at,
            config_version=stored.config_version,
            wells_count=stored.wells_count,
            total_oil_loss=stored.total_oil_loss,
            rows=[
                TechSignalsRowDTO.model_validate(row) for row in stored.content or []
            ],
            file_id=stored.file_id,
            rebuilt=False,
        )
        report.file_name = file_name(report)
        return report
