"""МРП скважины: до/после каждого ремонта, индикатор качества, среднее."""

from datetime import datetime, timedelta

from starlette import status

from apps.repairs.dto.internal.mrp import RepairMrpDTO, WellKmgDTO, WellMrpDTO
from apps.repairs.dto.queries.mrp import GetWellMrpQuery
from apps.repairs.repositories.repair import RepairRepository
from apps.repairs.services.mrp import (
    RepairSpan,
    compute_kmg,
    compute_well_mrp,
    interpret_well_mrp,
    month_start,
    next_month,
    window_months,
)
from apps.repairs.services.mrp_inputs import MrpInputsService
from apps.repairs.services.repair_classifier import is_gtm_repair, is_technical_repair
from apps.wells.models.well import Well
from apps.wells.repositories import WellRepository
from core.settings import get_settings
from shared.errors import HttpError

KMG_MONTHS = 12


class WellNotFoundError(HttpError):
    message = "Well not found."
    code = "well_not_found"
    status_code = status.HTTP_404_NOT_FOUND


class GetWellMrpUseCase:
    def __init__(
        self,
        *,
        repair_repository: RepairRepository,
        well_repository: WellRepository,
        mrp_inputs_service: MrpInputsService | None = None,
    ) -> None:
        self.repair_repository = repair_repository
        self.well_repository = well_repository
        self.mrp_inputs_service = mrp_inputs_service

    async def execute(
        self,
        query: GetWellMrpQuery,
        *,
        now: datetime | None = None,
        focus_repair_id: int | None = None,
    ) -> WellMrpDTO:
        """``now`` — наивное местное время, как в ремонтах ABAI.

        ``focus_repair_id`` — ремонт, о котором говорит пользователь: в
        интерпретацию добавляется его МРП до/после.
        """
        now = now or datetime.now(get_settings().ZONE_INFO).replace(tzinfo=None)
        well = await self.well_repository.get_by_id(id_=query.well_id)
        if well is None:
            raise WellNotFoundError(details={"well_id": query.well_id})

        rows = await self.repair_repository.list_with_type_by_well_abai_ids(
            [well.abai_id],
        )
        meta = {
            repair.id: (
                repair,
                type_name,
                is_gtm_repair(
                    repair_type_id=repair.repair_type_id,
                    repair_type_name=type_name,
                    work_list=repair.work_list,
                ),
                is_technical_repair(
                    repair_type_id=repair.repair_type_id,
                    repair_type_name=type_name,
                    work_list=repair.work_list,
                ),
            )
            for repair, type_name in rows
        }
        mrp = compute_well_mrp(
            [
                RepairSpan(r.id, r.start_time, r.end_time, gtm, tech)
                for r, _name, gtm, tech in meta.values()
            ],
            now=now,
        )

        items = []
        for item in mrp.repairs:
            repair, type_name, gtm, tech = meta[item.repair_id]
            items.append(
                RepairMrpDTO(
                    repair_id=repair.id,
                    start_time=repair.start_time,
                    end_time=repair.end_time,
                    repair_type_name_ru=type_name,
                    is_gtm=gtm,
                    is_technical=tech,
                    mrp_before_days=_round(item.before_days),
                    mrp_after_days=_round(item.after_days),
                    running_days=_round(item.running_days),
                    verdict=item.verdict,
                    merged_with_adjacent=item.merged,
                ),
            )
        items.sort(key=lambda i: (i.start_time, i.repair_id), reverse=True)

        return WellMrpDTO(
            well_id=well.id,
            well_name=well.name,
            avg_mrp_days=_round(mrp.avg_days),
            intervals_count=mrp.intervals_count,
            repairs_count=mrp.repairs_count,
            worse_count=mrp.worse_count,
            interpretation=interpret_well_mrp(
                well.name,
                mrp,
                repair_id=focus_repair_id,
            ),
            repairs=items,
            kmg=await self._kmg(well, now=now),
        )

    async def _kmg(self, well: Well, *, now: datetime) -> WellKmgDTO | None:
        """МРП скважины по форме КМГ за 12 месяцев, заканчивающихся прошлым месяцем."""
        if self.mrp_inputs_service is None:
            return None
        end_year, end_month = (
            (now.year, now.month - 1) if now.month > 1 else (now.year - 1, 12)
        )
        periods = window_months(end_year, end_month, KMG_MONTHS)
        window_start = month_start(*periods[0])
        window_end = next_month(*periods[-1])
        inputs = await self.mrp_inputs_service.load_fund_inputs(
            [well],
            window_start=window_start,
            window_end=window_end,
            now=now,
        )
        group = compute_kmg(
            inputs,
            end_year=end_year,
            end_month=end_month,
            months=KMG_MONTHS,
            now=now,
        ).total
        return WellKmgDTO(
            window_start=window_start.date(),
            window_end=(window_end - timedelta(days=1)).date(),
            months=KMG_MONTHS,
            work_days=_round(group.work_days) or 0.0,
            repairs=group.repairs,
            gtm=group.gtm,
            tech_reason=group.tech_reason,
            failures=group.failures,
            mrp_with_gtm=_round(group.mrp_with_gtm),
            mrp_without_gtm=_round(group.mrp_without_gtm),
        )


def _round(value: float | None) -> float | None:
    return None if value is None else round(value, 1)
