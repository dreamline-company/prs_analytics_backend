"""Подъёмники бригад НГДУ: связка сводка → машина → точка → скважина."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta
from types import SimpleNamespace

from apps.gps.services.locator import LiftState
from apps.gps.use_cases.list_lift_locations import ListLiftLocationsUseCase
from core.settings import get_settings

NOW = datetime.now(get_settings().ZONE_INFO).replace(tzinfo=None)
TODAY = NOW.date()
WELLS = [
    SimpleNamespace(id=1, abai_id=101, name="DMB_0087"),
    SimpleNamespace(id=2, abai_id=102, name="DMB_0088"),
]


class _Wells:
    async def list_wells(self, _ngdu_id: int) -> list[SimpleNamespace]:
        return WELLS


class _Coords:
    async def list_map_points(self, _ids: list[int]) -> list[dict]:
        return [
            {"well_id": 1, "well_name": "DMB_0087", "lat": 47.7000, "lon": 54.15},
            {"well_id": 2, "well_name": "DMB_0088", "lat": 47.9000, "lon": 54.15},
        ]


class _Summaries:
    def __init__(self, rows: list[SimpleNamespace]) -> None:
        self.rows = rows

    async def list_by_well_ids_in_dates(self, _ids: list[int], **_kw: date) -> list:
        return self.rows


class _Repairs:
    async def list_active_by_well_abai_ids(self, _ids: list[int]) -> list:
        return [SimpleNamespace(abai_well_id=101)]


class _Units:
    def __init__(self) -> None:
        self.asked: set[str] = set()

    async def list_lifts_by_plates(self, plates: set[str]) -> list[SimpleNamespace]:
        self.asked = set(plates)
        return [
            SimpleNamespace(id=10, name="730AU06", plate_normalized="730AU06"),
        ]


class _Messages:
    async def list_last_positions(self, _ids: list[int], **_kw: datetime) -> list:
        return [
            SimpleNamespace(
                unit_id=10,
                time=NOW - timedelta(minutes=3),
                lat=47.7001,
                lon=54.15,
                speed=0,
                ignition=False,
            ),
        ]


def _summary(brigade: int, car: str, day: date) -> SimpleNamespace:
    return SimpleNamespace(brigade_number=brigade, car=car, date=day)


def _use_case(rows: list[SimpleNamespace], units: _Units) -> ListLiftLocationsUseCase:
    return ListLiftLocationsUseCase(
        ngdu_wells_service=_Wells(),  # type: ignore[arg-type]
        well_coord_repository=_Coords(),  # type: ignore[arg-type]
        summary_repository=_Summaries(rows),  # type: ignore[arg-type]
        repair_repository=_Repairs(),  # type: ignore[arg-type]
        gps_unit_repository=units,  # type: ignore[arg-type]
        gps_message_repository=_Messages(),  # type: ignore[arg-type]
    )


def test_lift_of_brigade_is_found_on_well() -> None:
    units = _Units()
    rows = [_summary(1, "730AU", TODAY)]

    result = asyncio.run(_use_case(rows, units).execute(3))

    assert len(result) == 1
    item = result[0]
    assert item.brigade_number == 1
    assert item.state is LiftState.ON_WELL
    assert item.well is not None
    assert item.well.name == "DMB_0087"
    # Номер из сводки без региона дополняется регионом Атырау.
    assert "730AU06" in units.asked


def test_only_the_latest_summary_of_brigade_gives_plates() -> None:
    units = _Units()
    rows = [
        _summary(1, "111AA", TODAY - timedelta(days=2)),
        _summary(1, "730AU", TODAY),
    ]

    asyncio.run(_use_case(rows, units).execute(3))

    assert "730AU06" in units.asked
    assert "111AA06" not in units.asked


def test_moved_vehicle_belongs_to_the_brigade_with_the_fresher_summary() -> None:
    rows = [
        _summary(4, "730AU", TODAY - timedelta(days=2)),
        _summary(9, "730AU", TODAY - timedelta(days=1)),
    ]

    result = asyncio.run(_use_case(rows, _Units()).execute(3))

    assert [item.brigade_number for item in result] == [9]


def test_no_summaries_no_locations() -> None:
    assert asyncio.run(_use_case([], _Units()).execute(3)) == []
