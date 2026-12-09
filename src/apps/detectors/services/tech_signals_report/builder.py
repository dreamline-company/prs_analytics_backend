"""Сборка суточного отчёта «Сигналы для технолога» на дату.

ЭВН (R2) — отбор отчёта «Обрыв штанг» (:meth:`R2LossReportBuilder.collect`):
скважины с сигналом без ремонта, которые на конец дня не добывают. ШГН (R9) —
последнее событие скважины с итогом проверки из групп отчёта
(:class:`ShgnCollector`). Скважина относится к НГДУ по месторождению (префикс
имени, справочник ``oil_fields``). На каждый подключённый НГДУ — свой xlsx в
едином бакете и строка ``detectors_tech_signals_report``.
"""

from datetime import date, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from apps.detectors.dto.internal.repositories.tech_signals_report import (
    UpsertTechSignalsReportDTO,
)
from apps.detectors.dto.internal.tech_signals_report import (
    TechSignalsReportDTO,
    TechSignalsRowDTO,
)
from apps.detectors.models.tech_signals_report import (
    TECH_SIGNALS_STATUS_COMPLETED,
    TECH_SIGNALS_STATUS_FAILED,
)
from apps.detectors.repositories.tech_signals_report import (
    DetectorTechSignalsReportRepository,
)
from apps.detectors.services.daily_sheet.selection import day_bounds
from apps.detectors.services.daily_sheet.targets import list_target_ngdus
from apps.detectors.services.r2_loss_report.builder import (
    R2LossReportBuilder,
    local_now,
)
from apps.detectors.services.r2_loss_report.errors import (
    R2LossReportDataNotReadyError,
    R2LossReportDateInFutureError,
)
from apps.detectors.services.tech_signals_report import config
from apps.detectors.services.tech_signals_report.errors import (
    TechSignalsReportDataNotReadyError,
    TechSignalsReportDateInFutureError,
)
from apps.detectors.services.tech_signals_report.render import file_name, render_xlsx
from apps.detectors.services.tech_signals_report.rows import (
    evn_row,
    shgn_row,
    sort_rows,
    total_oil_loss,
)
from apps.detectors.services.tech_signals_report.shgn import ShgnCollector
from apps.files.services.file import FileService
from apps.org.repositories.oil_field import OilFieldRepository
from apps.org.services.oil_field import well_name_prefix
from core import get_logger
from shared.database.s3.storage import AiobotoFileStorage

logger = get_logger(__name__)

_ERROR_MAX_CHARS = 1000


def file_key(report: TechSignalsReportDTO) -> str:
    built = report.built_at or local_now()
    return (
        f"detectors/tech_signals_report/{report.report_date:%Y-%m-%d}/"
        f"{report.abai_ngdu_id}/{built:%Y%m%dT%H%M%S}_{file_name(report)}"
    )


class TechSignalsReportBuilder:
    def __init__(
        self,
        session: AsyncSession,
        *,
        storage: AiobotoFileStorage,
        now: datetime | None = None,
    ) -> None:
        self.session = session
        self.storage = storage
        self.now = now or local_now()
        self.report_repo = DetectorTechSignalsReportRepository(session)
        self.oil_field_repo = OilFieldRepository(session)

    async def build(self, report_date: date) -> list[TechSignalsReportDTO]:
        """Собрать отчёты всех подключённых НГДУ, сохранить файлы и строки."""
        rows = await self.collect_rows(report_date)
        ngdus = await list_target_ngdus(self.session)
        reports = []
        for ngdu in ngdus:
            part = sort_rows(rows.pop(ngdu.id, []))
            report = TechSignalsReportDTO(
                report_date=report_date,
                ngdu_id=ngdu.id,
                abai_ngdu_id=ngdu.abai_id,
                ngdu_name=ngdu.name_ru,
                built_at=self.now,
                config_version=config.CONFIG_VERSION,
                wells_count=len(part),
                total_oil_loss=total_oil_loss(part),
                rows=part,
            )
            report.file_name = file_name(report)
            await self._store(report)
            reports.append(report)
            logger.info(
                "Tech signals report %s %s: wells=%s total=%s t/day file_id=%s",
                report_date,
                ngdu.name_ru,
                report.wells_count,
                report.total_oil_loss,
                report.file_id,
            )
        if rows:
            logger.warning(
                "Tech signals report %s: rows of not listed NGDU skipped: %s",
                report_date,
                {ngdu_id: len(items) for ngdu_id, items in rows.items()},
            )
        return reports

    async def collect_rows(
        self,
        report_date: date,
    ) -> dict[int | None, list[TechSignalsRowDTO]]:
        """Строки ЭВН и ШГН по НГДУ (``org.id``; None — месторождение не найдено)."""
        if report_date > self.now.date():
            raise TechSignalsReportDateInFutureError(
                details={"date": report_date.isoformat()},
            )
        _, day_end = day_bounds(report_date)
        as_of = min(self.now, day_end)
        try:
            evn = await R2LossReportBuilder(
                self.session,
                storage=self.storage,
                now=self.now,
            ).collect(report_date)
        except R2LossReportDateInFutureError as exc:
            raise TechSignalsReportDateInFutureError(details=exc.details) from exc
        except R2LossReportDataNotReadyError as exc:
            raise TechSignalsReportDataNotReadyError(details=exc.details) from exc
        shgn = await ShgnCollector(self.session).collect(
            report_date,
            day_end=day_end,
            as_of=as_of,
        )
        fields = await self._fields()
        rows: dict[int | None, list[TechSignalsRowDTO]] = {}

        def place(well_name: str) -> tuple[int | None, str | None]:
            field = fields.get(well_name_prefix(well_name) or "")
            return (field[0], field[1]) if field else (None, None)

        for facts in evn:
            ngdu_id, field_name = place(facts.well_name)
            rows.setdefault(ngdu_id, []).append(
                evn_row(
                    facts,
                    report_date=report_date,
                    day_end=day_end,
                    oil_field=field_name,
                ),
            )
        for facts in shgn:
            ngdu_id, field_name = place(facts.well_name)
            rows.setdefault(ngdu_id, []).append(
                shgn_row(
                    facts,
                    report_date=report_date,
                    day_end=day_end,
                    oil_field=field_name,
                ),
            )
        return rows

    async def _fields(self) -> dict[str, tuple[int, str]]:
        """Префикс месторождения → (НГДУ org.id, название)."""
        fields: dict[str, tuple[int, str]] = {}
        for field in await self.oil_field_repo.list_oil_fields():
            fields.setdefault(field.prefix, (field.ngdu_id, field.name))
        return fields

    async def _store(self, report: TechSignalsReportDTO) -> None:
        """Файл в S3 (FileService сам коммитит строку файла), затем строка отчёта.

        Неудача рендера или загрузки фиксируется строкой ``failed`` — если за
        дату ещё нет готового отчёта: неудачная пересборка его не затирает.
        """
        base = {
            "report_date": report.report_date,
            "ngdu_id": report.ngdu_id,
            "abai_ngdu_id": report.abai_ngdu_id,
            "ngdu_name": report.ngdu_name,
            "wells_count": report.wells_count,
            "total_oil_loss": report.total_oil_loss,
            "built_at": report.built_at,
            "config_version": report.config_version,
        }
        try:
            db_file = await FileService(self.session, self.storage).upload(
                render_xlsx(report),
                file_key(report),
            )
            report.file_id = db_file.id
            await self.report_repo.upsert(
                UpsertTechSignalsReportDTO(
                    **base,
                    status=TECH_SIGNALS_STATUS_COMPLETED,
                    file_id=db_file.id,
                    content=[row.model_dump(mode="json") for row in report.rows],
                ),
            )
            await self.session.commit()
        except Exception as exc:
            logger.exception(
                "Tech signals report %s ngdu=%s failed to store",
                report.report_date,
                report.ngdu_id,
            )
            await self.session.rollback()
            stored = await self.report_repo.get(report.report_date, report.ngdu_id)
            if stored is None or stored.status != TECH_SIGNALS_STATUS_COMPLETED:
                await self.report_repo.upsert(
                    UpsertTechSignalsReportDTO(
                        **base,
                        status=TECH_SIGNALS_STATUS_FAILED,
                        error=repr(exc)[:_ERROR_MAX_CHARS],
                    ),
                )
                await self.session.commit()
            raise
