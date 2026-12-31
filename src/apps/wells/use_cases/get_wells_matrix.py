"""Build a matrix of wells under a given NGDU.

Resolution chain:
  1. Resolve the NGDU's wells via ``NGDUWellsService`` (org subtree → ABAI
     ``well_org`` → local ``Well``s).
  2. Mark ``is_on_repair`` when an unfinished ``Repair`` exists for the same
     ``abai_well_id``.
  3. For wells currently on repair, build a legend: the active repair,
     the unique brigade linked to it (nullable), and — if a brigade is
     found — the confirmed (``is_processed``) danger-zone violation screens
     accumulated during that repair's interval. A brigade linked to several
     active repairs gives each screen to one of them, not to all.
  4. A repair with no brigade in summaries takes the brigade whose lift stands
     at the well by GPS. Violation screens are not attributed to such a brigade.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from apps.gps.services.locator import LiftState
from apps.kpi.use_cases.get_mrp_summary import default_end_month
from apps.org.dto.internal.brigade import BrigadeDangerDTO, BrigadeShortDTO
from apps.org.services.cm_brigades import match_cm_brigades
from apps.repairs.dto.internal.repair import RepairDTO
from apps.repairs.services.regime_miss import REGIME_MISS_DAYS, regime_miss_of
from apps.repairs.services.mrp import (
    compute_kmg,
    month_start,
    next_month,
    window_months,
)
from apps.wells.dto.internal.well_matrix import (
    RegimeMissDTO,
    WellLegendDTO,
    WellMatrixItemDTO,
)
from apps.wells.services.well_status import WellStatusService
from core.settings import get_settings

if TYPE_CHECKING:
    from apps.gps.use_cases.list_lift_locations import ListLiftLocationsUseCase
    from apps.org.models.brigade import UniqueBrigade
    from apps.org.repositories.brigade import UniqueBrigadeRepository
    from apps.repairs.models.repair import Repair
    from apps.repairs.repositories.analytics import RepairAnalyticsRepository
    from apps.repairs.repositories.brigade import RepairBrigadeRepository
    from apps.repairs.repositories.kpi import RepairKPIRepository
    from apps.repairs.repositories.repair import RepairRepository
    from apps.repairs.services.mrp_inputs import MrpInputsService
    from apps.wells.dto.queries.well import GetWellsMatrixQuery
    from apps.wells.models.well import Well
    from apps.wells.repositories.spo import SPORepository
    from apps.wells.services import NGDUWellsService
    from shared.integrations.cm.models import BrigadeErrorScreen
    from shared.integrations.cm.repositories.brigade_error_screens import (
        CMBrigadeErrorScreenRepository,
    )
    from shared.integrations.cm.repositories.brigades import CMBrigadeRepository

DANGER_TYPE_VIOLATION = "violation"
# Откуда известна бригада на ремонте: из сводки ПРС или по точке подъёмника.
BRIGADE_FROM_SUMMARY = "summary"
BRIGADE_FROM_GPS = "gps"


class GetWellsMatrixUseCase:
    def __init__(  # noqa: PLR0913
        self,
        *,
        ngdu_wells_service: NGDUWellsService,
        repair_repository: RepairRepository,
        repair_brigade_repository: RepairBrigadeRepository,
        unique_brigade_repository: UniqueBrigadeRepository,
        cm_brigade_repository: CMBrigadeRepository,
        cm_brigade_error_screen_repository: CMBrigadeErrorScreenRepository,
        spo_repository: SPORepository,
        mrp_inputs_service: MrpInputsService,
        analytics_repository: RepairAnalyticsRepository | None = None,
        kpi_repository: RepairKPIRepository | None = None,
        lift_locations: ListLiftLocationsUseCase | None = None,
    ) -> None:
        self.ngdu_wells_service = ngdu_wells_service
        self.well_status_service = WellStatusService(spo_repository)
        self.repair_repository = repair_repository
        self.mrp_inputs_service = mrp_inputs_service
        self.analytics_repository = analytics_repository
        self.kpi_repository = kpi_repository
        self.lift_locations = lift_locations
        self.repair_brigade_repository = repair_brigade_repository
        self.unique_brigade_repository = unique_brigade_repository
        self.cm_brigade_repository = cm_brigade_repository
        self.cm_brigade_error_screen_repository = cm_brigade_error_screen_repository

    async def execute(
        self,
        query: GetWellsMatrixQuery,
    ) -> list[WellMatrixItemDTO]:
        wells = await self.ngdu_wells_service.list_wells(query.ngdu_id)
        if not wells:
            return []

        active_repairs = await self.repair_repository.list_active_by_well_abai_ids(
            [w.abai_id for w in wells],
        )
        # ``list_active_by_well_abai_ids`` orders by ``start_time DESC`` so the
        # first repair per well is the most recent active one — if there are
        # ever duplicates, the latter (older) entry gets overwritten.
        active_repair_by_abai_well: dict[int, Repair] = {}
        for r in active_repairs:
            active_repair_by_abai_well.setdefault(r.abai_well_id, r)

        brigade_by_repair_id = await self._load_brigade_by_repair_id(
            list(active_repair_by_abai_well.values()),
        )
        dangers_by_repair_id = await self._load_dangers_by_repair_id(
            brigade_by_repair_id,
            active_repair_by_abai_well,
        )
        # После нарушений: по догадке GPS их бригаде не приписываем.
        gps_brigade_by_repair_id = await self._gps_brigade_by_repair_id(
            query.ngdu_id,
            wells,
            active_repair_by_abai_well,
            brigade_by_repair_id,
        )
        frequent_repair_abai_well_ids = await self._frequent_repair_abai_well_ids(wells)
        regime_miss_by_abai_well = await self._regime_miss_by_abai_well(
            [w for w in wells if w.abai_id not in active_repair_by_abai_well],
        )
        work_codes = await self.well_status_service.work_codes(
            {
                w.id: active_repair_by_abai_well[w.abai_id]
                for w in wells
                if w.abai_id in active_repair_by_abai_well
            },
        )

        return [
            self._build_item(
                well=w,
                active_repair=active_repair_by_abai_well.get(w.abai_id),
                brigade_by_repair_id=brigade_by_repair_id,
                gps_brigade_by_repair_id=gps_brigade_by_repair_id,
                dangers_by_repair_id=dangers_by_repair_id,
                is_frequent_repair=w.abai_id in frequent_repair_abai_well_ids,
                regime_miss=regime_miss_by_abai_well.get(w.abai_id),
                work_code=work_codes.get(w.id),
            )
            for w in sorted(wells, key=lambda w: w.name)
        ]

    async def _regime_miss_by_abai_well(
        self,
        wells: list[Well],
    ) -> dict[int, RegimeMissDTO]:
        """Скважины без идущего ремонта, не вышедшие на техрежим после последнего.

        Берётся последний ремонт, закончившийся за ``REGIME_MISS_DAYS`` суток;
        невыход — по уже посчитанному KPI ремонта (факт ниже плана режима).
        Нет аналитики или KPI — отклонения нет.
        """
        if (
            not wells
            or self.analytics_repository is None
            or self.kpi_repository is None
        ):
            return {}
        now = datetime.now(get_settings().ZONE_INFO).replace(tzinfo=None)
        finished = await self.repair_repository.list_finished_since(
            [w.abai_id for w in wells],
            since=now - timedelta(days=REGIME_MISS_DAYS),
        )
        last_by_well: dict[int, Repair] = {}
        for repair in finished:
            last_by_well.setdefault(repair.abai_well_id, repair)
        if not last_by_well:
            return {}

        analytics = await self.analytics_repository.list_by_repair_ids(
            [r.id for r in last_by_well.values()],
        )
        repair_id_by_analytics_id = {a.id: a.repair_id for a in analytics}
        kpis = await self.kpi_repository.list_by_analytics_ids(
            list(repair_id_by_analytics_id),
        )
        metrics_by_repair_id = {
            repair_id_by_analytics_id[k.analytics_id]: k.metrics for k in kpis
        }

        result: dict[int, RegimeMissDTO] = {}
        for abai_well_id, repair in last_by_well.items():
            miss = regime_miss_of(metrics_by_repair_id.get(repair.id))
            if miss is None or repair.end_time is None:
                continue
            result[abai_well_id] = RegimeMissDTO(
                repair_id=repair.id,
                ended_at=repair.end_time,
                plan=miss.plan,
                current=miss.current,
                deviation_pct=miss.deviation_pct,
            )
        return result

    async def _frequent_repair_abai_well_ids(self, wells: list[Well]) -> set[int]:
        """Скважины ЧРФ — по тому же расчёту, что и сводка ЧРФ (kpi/mrp/summary).

        Окно — скользящий год до прошлого полного месяца, три и больше ремонтов
        без ГТМ, ремонт относится к месяцу окончания, скважина в фонде. Флаг в
        матрице совпадает со списком ЧРФ в сводке.
        """
        now = datetime.now(get_settings().ZONE_INFO).replace(tzinfo=None)
        end_year, end_month = default_end_month(now)
        periods = window_months(end_year, end_month, 12)
        inputs = await self.mrp_inputs_service.load_fund_inputs(
            wells,
            window_start=month_start(*periods[0]),
            window_end=next_month(*periods[-1]),
            now=now,
        )
        result = compute_kmg(inputs, end_year=end_year, end_month=end_month, now=now)
        names = {w.name for w in result.crf.wells}
        return {w.abai_id for w in wells if w.name in names}

    def _build_item(  # noqa: PLR0913
        self,
        *,
        well: Well,
        active_repair: Repair | None,
        brigade_by_repair_id: dict[int, UniqueBrigade],
        gps_brigade_by_repair_id: dict[int, UniqueBrigade],
        dangers_by_repair_id: dict[int, list[BrigadeErrorScreen]],
        is_frequent_repair: bool,
        regime_miss: RegimeMissDTO | None,
        work_code: int | None,
    ) -> WellMatrixItemDTO:
        status = WellStatusService.status(
            active_repair=active_repair,
            work_code=work_code,
        )
        if active_repair is None:
            return WellMatrixItemDTO(
                id=well.id,
                name=well.name,
                is_on_repair=False,
                is_frequent_repair=is_frequent_repair,
                status=status,
                regime_miss=regime_miss,
            )
        brigade = brigade_by_repair_id.get(active_repair.id)
        brigade_source = BRIGADE_FROM_SUMMARY if brigade is not None else None
        if brigade is None:
            brigade = gps_brigade_by_repair_id.get(active_repair.id)
            brigade_source = BRIGADE_FROM_GPS if brigade is not None else None
        brigade_dto = (
            BrigadeShortDTO.model_validate(brigade) if brigade is not None else None
        )
        screens = dangers_by_repair_id.get(active_repair.id, [])
        dangers = [
            BrigadeDangerDTO(
                type=DANGER_TYPE_VIOLATION,
                time=s.timestamp,
                description=s.description or "",
            )
            for s in sorted(screens, key=lambda s: s.timestamp, reverse=True)
        ]
        return WellMatrixItemDTO(
            id=well.id,
            name=well.name,
            is_on_repair=True,
            repair_id=active_repair.id,
            is_frequent_repair=is_frequent_repair,
            status=status,
            legend=WellLegendDTO(
                repair=RepairDTO.model_validate(active_repair),
                brigade=brigade_dto,
                brigade_source=brigade_source,
                dangers=dangers,
            ),
        )

    async def _load_brigade_by_repair_id(
        self,
        active_repairs: list[Repair],
    ) -> dict[int, UniqueBrigade]:
        if not active_repairs:
            return {}
        repair_ids = [r.id for r in active_repairs]
        links = await self.repair_brigade_repository.list_by_repair_ids(repair_ids)
        if not links:
            return {}
        # ``repair_id`` is unique on RepairBrigade, so at most one link per repair.
        brigade_ids = list({link.brigade_id for link in links})
        result: dict[int, UniqueBrigade] = {}
        for bid in brigade_ids:
            brigade = await self.unique_brigade_repository.get_by_id(bid)
            if brigade is None:
                continue
            for link in links:
                if link.brigade_id == bid:
                    result[link.repair_id] = brigade
        return result

    async def _gps_brigade_by_repair_id(
        self,
        ngdu_id: int,
        wells: list[Well],
        active_repair_by_abai_well: dict[int, Repair],
        brigade_by_repair_id: dict[int, UniqueBrigade],
    ) -> dict[int, UniqueBrigade]:
        """Бригады по GPS для идущих ремонтов без бригады в сводках.

        Подъёмник стоит у скважины — значит, бригада на ней. Если у скважины
        подъёмники разных бригад, не угадываем.
        """
        repair_id_by_well_id = {
            w.id: repair.id
            for w in wells
            if (repair := active_repair_by_abai_well.get(w.abai_id)) is not None
            and repair.id not in brigade_by_repair_id
        }
        if not repair_id_by_well_id or self.lift_locations is None:
            return {}

        numbers_by_well_id: dict[int, set[int]] = defaultdict(set)
        for lift in await self.lift_locations.execute(ngdu_id):
            if lift.state == LiftState.ON_WELL and lift.well is not None:
                numbers_by_well_id[lift.well.id].add(lift.brigade_number)

        number_by_repair_id = {
            repair_id: next(iter(numbers))
            for well_id, repair_id in repair_id_by_well_id.items()
            if len(numbers := numbers_by_well_id.get(well_id, set())) == 1
        }
        if not number_by_repair_id:
            return {}

        brigades = await self.unique_brigade_repository.list_by_ngdu_id(ngdu_id)
        brigade_by_name = {b.name: b for b in brigades}
        return {
            repair_id: brigade
            for repair_id, number in number_by_repair_id.items()
            if (brigade := brigade_by_name.get(f"Бригада №{number}")) is not None
        }

    async def _load_dangers_by_repair_id(
        self,
        brigade_by_repair_id: dict[int, UniqueBrigade],
        active_repair_by_abai_well: dict[int, Repair],
    ) -> dict[int, list[BrigadeErrorScreen]]:
        """Подтверждённые нарушения ТБ по каждому активному ремонту.

        Бригада в один момент ремонтирует одну скважину, а в сводках к одной
        бригаде бывают привязаны несколько незакрытых ремонтов. Каждое нарушение
        относится к одному ремонту — самому позднему из начатых к моменту
        нарушения, а не дублируется на все скважины бригады.
        """
        if not brigade_by_repair_id:
            return {}
        repair_by_id = {r.id: r for r in active_repair_by_abai_well.values()}
        repairs_by_brigade_id: dict[int, list[Repair]] = defaultdict(list)
        for repair_id, brigade in brigade_by_repair_id.items():
            repair = repair_by_id.get(repair_id)
            if repair is not None:
                repairs_by_brigade_id[brigade.id].append(repair)
        if not repairs_by_brigade_id:
            return {}

        cm_ids_by_brigade = await match_cm_brigades(
            brigade_by_repair_id.values(),
            unique_brigade_repo=self.unique_brigade_repository,
            cm_brigade_repo=self.cm_brigade_repository,
        )
        if not cm_ids_by_brigade:
            return {}

        overall_start = min(
            r.start_time for repairs in repairs_by_brigade_id.values() for r in repairs
        )
        overall_end = datetime.now()  # noqa: DTZ005
        screens_by_cm_id = await self._load_screens_by_cm_id(
            cm_ids_by_brigade,
            overall_start=overall_start,
            overall_end=overall_end,
        )

        result: dict[int, list[BrigadeErrorScreen]] = defaultdict(list)
        for brigade_id, repairs in repairs_by_brigade_id.items():
            screens = [
                s
                for cm_id in cm_ids_by_brigade.get(brigade_id, [])
                for s in screens_by_cm_id.get(cm_id, [])
            ]
            for screen in screens:
                repair = self._repair_of_screen(repairs, screen, overall_end)
                if repair is not None:
                    result[repair.id].append(screen)
        return dict(result)

    @staticmethod
    def _repair_of_screen(
        repairs: list[Repair],
        screen: BrigadeErrorScreen,
        now: datetime,
    ) -> Repair | None:
        """Самый поздний по началу ремонт бригады, в интервал которого попал экран."""
        for repair in sorted(repairs, key=lambda r: r.start_time, reverse=True):
            if repair.start_time <= screen.timestamp <= (repair.end_time or now):
                return repair
        return None

    async def _load_screens_by_cm_id(
        self,
        cm_ids_by_brigade: dict[int, list[int]],
        *,
        overall_start: datetime,
        overall_end: datetime,
    ) -> dict[int, list[BrigadeErrorScreen]]:
        all_cm_ids = list({cid for ids in cm_ids_by_brigade.values() for cid in ids})
        screens = await (
            self.cm_brigade_error_screen_repository.list_by_brigade_ids_in_range(
                all_cm_ids,
                start_time=overall_start,
                end_time=overall_end,
                processed_only=True,
            )
        )
        result: dict[int, list[BrigadeErrorScreen]] = defaultdict(list)
        for s in screens:
            result[s.brigade_id].append(s)
        return result
