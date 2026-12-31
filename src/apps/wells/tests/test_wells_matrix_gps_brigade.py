"""Бригада в матрице скважин по GPS, когда в сводках её ещё нет."""

from __future__ import annotations

import asyncio
from datetime import datetime
from types import SimpleNamespace

from apps.gps.services.locator import LiftState
from apps.wells.use_cases.get_wells_matrix import GetWellsMatrixUseCase

WELL = SimpleNamespace(id=1, abai_id=1001, name="ATB_0117")
IDLE_WELL = SimpleNamespace(id=2, abai_id=1002, name="ATB_0118")
REPAIR = SimpleNamespace(
    id=501,
    abai_id=5010,
    well_id=None,
    abai_well_id=WELL.abai_id,
    repair_type_id=1,
    work_list=None,
    work_plan=None,
    start_time=datetime(2026, 12, 20, 8, 0),  # noqa: DTZ001
    end_time=None,
)
SUMMARY_BRIGADE = SimpleNamespace(id=10, name="Бригада №2", ngdu_id=3)
GPS_BRIGADE = SimpleNamespace(id=60, name="Бригада №6", ngdu_id=3)


def _lift(
    number: int,
    well_id: int | None = WELL.id,
    state: LiftState = LiftState.ON_WELL,
) -> SimpleNamespace:
    well = None if well_id is None else SimpleNamespace(id=well_id)
    return SimpleNamespace(brigade_number=number, state=state, well=well)


class _Lifts:
    def __init__(self, *lifts: SimpleNamespace) -> None:
        self.lifts = list(lifts)
        self.calls: list[int] = []

    async def execute(self, ngdu_id: int) -> list[SimpleNamespace]:
        self.calls.append(ngdu_id)
        return self.lifts


class _NgduWells:
    async def list_wells(self, _ngdu_id: int) -> list[SimpleNamespace]:
        return [WELL, IDLE_WELL]


class _Repairs:
    def __init__(self, repairs: list) -> None:
        self.repairs = repairs

    async def list_active_by_well_abai_ids(self, _ids: list[int]) -> list:
        return self.repairs


class _RepairBrigades:
    def __init__(self, links: list) -> None:
        self.links = links

    async def list_by_repair_ids(self, _ids: list[int]) -> list:
        return self.links


class _Brigades:
    async def get_by_id(self, _brigade_id: int) -> SimpleNamespace:
        return SUMMARY_BRIGADE

    async def list_by_ngdu_id(self, _ngdu_id: int) -> list[SimpleNamespace]:
        return [SUMMARY_BRIGADE, GPS_BRIGADE]

    async def map_ngdu_abai_ids(self, _ids: list[int]) -> dict[int, int]:
        return {}


class _MrpInputs:
    async def load_fund_inputs(self, _wells: list, **_kwargs: object) -> list:
        return []


class _Spo:
    async def map_last_work_codes(self, _since: dict) -> dict[int, int]:
        return {}


def _legends(
    lifts: _Lifts | None,
    *,
    links: list | None = None,
    repairs: list | None = None,
) -> dict:
    use_case = GetWellsMatrixUseCase(
        ngdu_wells_service=_NgduWells(),  # type: ignore[arg-type]
        repair_repository=_Repairs([REPAIR] if repairs is None else repairs),  # type: ignore[arg-type]
        repair_brigade_repository=_RepairBrigades(links or []),  # type: ignore[arg-type]
        unique_brigade_repository=_Brigades(),  # type: ignore[arg-type]
        cm_brigade_repository=None,  # type: ignore[arg-type]
        cm_brigade_error_screen_repository=None,  # type: ignore[arg-type]
        spo_repository=_Spo(),  # type: ignore[arg-type]
        mrp_inputs_service=_MrpInputs(),  # type: ignore[arg-type]
        lift_locations=lifts,  # type: ignore[arg-type]
    )
    query = SimpleNamespace(ngdu_id=3)
    items = asyncio.run(use_case.execute(query))  # type: ignore[arg-type]
    return {item.name: item.legend for item in items}


def test_lift_at_the_well_fills_missing_brigade() -> None:
    legend = _legends(_Lifts(_lift(6)))[WELL.name]

    assert legend.brigade.name == "Бригада №6"
    assert legend.brigade_source == "gps"
    assert legend.dangers == []


def test_brigade_from_summary_is_not_replaced_by_gps(monkeypatch) -> None:  # noqa: ANN001
    async def no_cm(_brigades: object, **_kwargs: object) -> dict[int, list[int]]:
        return {}

    monkeypatch.setattr(
        "apps.wells.use_cases.get_wells_matrix.match_cm_brigades",
        no_cm,
    )
    lifts = _Lifts(_lift(6))
    link = SimpleNamespace(repair_id=REPAIR.id, brigade_id=SUMMARY_BRIGADE.id)

    legend = _legends(lifts, links=[link])[WELL.name]

    assert legend.brigade.name == "Бригада №2"
    assert legend.brigade_source == "summary"
    assert lifts.calls == []


def test_two_brigades_at_one_well_are_not_guessed() -> None:
    legend = _legends(_Lifts(_lift(6), _lift(2)))[WELL.name]

    assert legend.brigade is None
    assert legend.brigade_source is None


def test_lift_that_is_not_at_the_well_is_ignored() -> None:
    lifts = _Lifts(
        _lift(6, state=LiftState.STALE),
        _lift(6, state=LiftState.MOVING),
        _lift(6, well_id=IDLE_WELL.id),
    )

    assert _legends(lifts)[WELL.name].brigade is None


def test_lift_of_unknown_brigade_is_ignored() -> None:
    assert _legends(_Lifts(_lift(99)))[WELL.name].brigade is None


def test_without_repairs_gps_is_not_read() -> None:
    lifts = _Lifts(_lift(6))

    assert _legends(lifts, repairs=[])[WELL.name] is None
    assert lifts.calls == []
