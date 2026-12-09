from collections.abc import Sequence
from datetime import date

from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert as pg_insert

from apps.detectors.dto.internal.repositories.tech_signals_report import (
    UpdateTechSignalsReportMailDTO,
    UpsertTechSignalsReportDTO,
)
from apps.detectors.models.tech_signals_report import DetectorTechSignalsReport
from shared.repository.sqlalchemy import AsyncAlchemyRepository, QuerySpec

# Что перезаписывается при пересборке; судьба письма при этом сохраняется.
_MUTABLE_COLUMNS: tuple[str, ...] = (
    "abai_ngdu_id",
    "ngdu_name",
    "status",
    "file_id",
    "wells_count",
    "total_oil_loss",
    "content",
    "built_at",
    "error",
    "config_version",
)


class DetectorTechSignalsReportRepository(
    AsyncAlchemyRepository[
        UpsertTechSignalsReportDTO,
        UpdateTechSignalsReportMailDTO,
        DetectorTechSignalsReport,
    ],
):
    model = DetectorTechSignalsReport

    async def get(
        self,
        report_date: date,
        ngdu_id: int,
    ) -> DetectorTechSignalsReport | None:
        return await self.get_one(
            QuerySpec(
                filters=(
                    DetectorTechSignalsReport.report_date == report_date,
                    DetectorTechSignalsReport.ngdu_id == ngdu_id,
                ),
            ),
        )

    async def list_by_date(
        self,
        report_date: date,
    ) -> Sequence[DetectorTechSignalsReport]:
        return await self.get_list(
            QuerySpec(
                filters=(DetectorTechSignalsReport.report_date == report_date,),
                order_by=(DetectorTechSignalsReport.ngdu_id,),
            ),
        )

    async def upsert(
        self,
        data: UpsertTechSignalsReportDTO,
    ) -> DetectorTechSignalsReport:
        """Записать отчёт за дату и НГДУ; пересборка перезаписывает строку.

        Старый файл не удаляется: строка ``files_file`` остаётся, отчёт ссылается
        на новый — история версий на случай разбора.
        """
        stmt = pg_insert(DetectorTechSignalsReport).values(**data.model_dump())
        stmt = stmt.on_conflict_do_update(
            constraint="uq_detectors_tech_signals_report_date_ngdu",
            set_={
                **{name: getattr(stmt.excluded, name) for name in _MUTABLE_COLUMNS},
                "updated_at": func.now(),
            },
        ).returning(DetectorTechSignalsReport)
        result = await self.session.execute(stmt)
        return result.scalar_one()

    async def update_mail(
        self,
        report_date: date,
        ngdu_id: int,
        data: UpdateTechSignalsReportMailDTO,
    ) -> None:
        await self.update(
            data,
            filters=(
                DetectorTechSignalsReport.report_date == report_date,
                DetectorTechSignalsReport.ngdu_id == ngdu_id,
            ),
            partial=False,
        )
