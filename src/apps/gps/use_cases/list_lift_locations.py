"""Где подъёмники бригад НГДУ по GPS.

Цепочка: скважины НГДУ → сводки ПРС за последние дни (бригада и её машины) →
машины-подъёмники Аргуса по госномеру → их последняя точка → ближайшая
скважина. Нет сводок, подъёмника, точки или координат — этой бригады в ответе
нет.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING

from apps.gps.dto.responses.lift_location import LiftLocationDTO, LiftWellDTO
from apps.gps.services.locator import (
    LiftFix,
    WellPoint,
    lift_state,
    nearest_well,
)
from apps.gps.services.plates import plate_candidates, split_vehicles
from core.settings import get_settings

if TYPE_CHECKING:
    from apps.gps.repositories.gps import GpsMessageRepository, GpsUnitRepository
    from apps.repairs.repositories.repair import RepairRepository
    from apps.repairs.repositories.reports import RepairSummaryRepository
    from apps.wells.repositories.coords import WellCoordRepository
    from apps.wells.services import NGDUWellsService

# Машины бригады берём из сводок за эти сутки: бригада сменила подъёмник —
# старый номер уже не её.
SUMMARY_DAYS = 3
# Глубже последней точки не смотрим: без выхода на связь двое суток подъёмник
# уже нельзя показывать как «где-то там».
POSITION_WINDOW = timedelta(hours=48)


class ListLiftLocationsUseCase:
    def __init__(  # noqa: PLR0913
        self,
        *,
        ngdu_wells_service: NGDUWellsService,
        well_coord_repository: WellCoordRepository,
        summary_repository: RepairSummaryRepository,
        repair_repository: RepairRepository,
        gps_unit_repository: GpsUnitRepository,
        gps_message_repository: GpsMessageRepository,
    ) -> None:
        self.ngdu_wells_service = ngdu_wells_service
        self.well_coord_repository = well_coord_repository
        self.summary_repository = summary_repository
        self.repair_repository = repair_repository
        self.gps_unit_repository = gps_unit_repository
        self.gps_message_repository = gps_message_repository

    async def execute(self, ngdu_id: int) -> list[LiftLocationDTO]:
        wells = await self.ngdu_wells_service.list_wells(ngdu_id)
        if not wells:
            return []
        now = datetime.now(get_settings().ZONE_INFO).replace(tzinfo=None)

        plates_by_brigade = await self._plates_by_brigade(
            [w.id for w in wells],
            today=now.date(),
        )
        all_plates = {p for plates in plates_by_brigade.values() for p in plates}
        units = await self.gps_unit_repository.list_lifts_by_plates(all_plates)
        if not units:
            return []
        positions = {
            m.unit_id: m
            for m in await self.gps_message_repository.list_last_positions(
                [u.id for u in units],
                since=now - POSITION_WINDOW,
            )
        }
        if not positions:
            return []

        points = await self._well_points(wells)
        repairing = await self._repairing_well_ids(wells)

        result: list[LiftLocationDTO] = []
        for brigade_number, plates in sorted(plates_by_brigade.items()):
            for unit in units:
                message = positions.get(unit.id)
                if unit.plate_normalized not in plates or message is None:
                    continue
                fix = LiftFix(
                    time=message.time,
                    lat=message.lat,
                    lon=message.lon,
                    speed=message.speed,
                    ignition=message.ignition,
                )
                near = nearest_well(fix, points, preferred_ids=repairing)
                result.append(
                    LiftLocationDTO(
                        brigade_number=brigade_number,
                        plate=unit.plate_normalized or unit.name,
                        unit_name=unit.name,
                        state=lift_state(fix, now=now, near=near),
                        last_at=fix.time,
                        lat=fix.lat,
                        lon=fix.lon,
                        speed=fix.speed,
                        ignition=fix.ignition,
                        well=(
                            LiftWellDTO(
                                id=near.well.id,
                                name=near.well.name,
                                distance_m=round(near.distance_m),
                            )
                            if near is not None
                            else None
                        ),
                    ),
                )
        return result

    async def _plates_by_brigade(
        self,
        well_ids: list[int],
        *,
        today: date,
    ) -> dict[int, set[str]]:
        """Бригада → канонические номера машин из её последних сводок."""
        summaries = await self.summary_repository.list_by_well_ids_in_dates(
            well_ids,
            date_from=today - timedelta(days=SUMMARY_DAYS),
            date_to=today,
        )
        latest: dict[int, date] = {}
        for s in summaries:
            latest[s.brigade_number] = max(latest.get(s.brigade_number, s.date), s.date)
        plates: dict[int, set[str]] = defaultdict(set)
        # Когда номер последний раз встречался в сводках, у любой бригады.
        last_seen: dict[str, date] = {}
        for s in summaries:
            for vehicle in split_vehicles(s.car):
                for plate in plate_candidates(vehicle):
                    last_seen[plate] = max(last_seen.get(plate, s.date), s.date)
        for s in summaries:
            # Только самая свежая сводка бригады: прежние машины не в счёт.
            if s.date != latest[s.brigade_number]:
                continue
            for vehicle in split_vehicles(s.car):
                plates[s.brigade_number] |= plate_candidates(vehicle)
        # Сводка приходит с отставанием: машину уже передали другой бригаде, а у
        # прежней она ещё в последней сводке. Номер — за тем, у кого он свежее.
        result = {
            number: {p for p in numbers if last_seen[p] == latest[number]}
            for number, numbers in plates.items()
        }
        return {number: p for number, p in result.items() if p}

    async def _well_points(self, wells: list) -> list[WellPoint]:
        rows = await self.well_coord_repository.list_map_points(
            [w.id for w in wells],
        )
        return [
            WellPoint(
                id=row["well_id"],
                name=row["well_name"],
                lat=row["lat"],
                lon=row["lon"],
            )
            for row in rows
        ]

    async def _repairing_well_ids(self, wells: list) -> set[int]:
        """Скважины, где по ABAI сейчас идёт ремонт — им предпочтение у куста."""
        active = await self.repair_repository.list_active_by_well_abai_ids(
            [w.abai_id for w in wells],
        )
        abai_ids = {r.abai_well_id for r in active}
        return {w.id for w in wells if w.abai_id in abai_ids}
