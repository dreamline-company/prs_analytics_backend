"""Контур скважины: падение дебита — потеря со своим состоянием."""

import asyncio
from datetime import date, datetime
from types import SimpleNamespace

import pytest

from apps.compensation.constants import (
    CONTOUR_DECLINE,
    CONTOUR_STOPPED,
    CONTOUR_WORKING,
    STOP_DECLINE,
    STOP_IDLE,
)
from apps.compensation.dto.internal.compensation import CompensationContourDTO
from apps.compensation.dto.queries.compensation import GetCompensationContourQuery
from apps.compensation.services.state import Stop, WellsState
from apps.compensation.use_cases import get_contour
from apps.compensation.use_cases.get_contour import GetCompensationContourUseCase

NOW = datetime(2026, 11, 28, 12, 0)  # noqa: DTZ001 — наивный UTC
SINCE = datetime(2026, 11, 22)  # noqa: DTZ001
LOSS_WELL = SimpleNamespace(id=1, name="GRN_0082")
DONOR_WELL = SimpleNamespace(id=2, name="GRN_0074")


class _Wells:
    async def get_by_id(self, _well_id: int) -> SimpleNamespace:
        return LOSS_WELL

    async def list_by_ids(self, _ids: list[int]) -> list[SimpleNamespace]:
        return [DONOR_WELL]


class _State:
    def __init__(self, state: WellsState) -> None:
        self.state = state

    async def is_excluded_kmg_well(self, _well: SimpleNamespace) -> bool:
        return False

    async def load(self, _wells: list, *, now: datetime) -> WellsState:  # noqa: ARG002
        return self.state


class _Pairs:
    def __init__(self, _session: object) -> None: ...

    async def list_open_by_loss_well_ids(self, _ids: list[int]) -> list:
        return [
            SimpleNamespace(
                id=11,
                donor_id=7,
                gain=1.5,
                distance_m=300,
                status="pending",
            ),
        ]


class _Donors:
    def __init__(self, _session: object) -> None: ...

    async def list_by_ids(self, _ids: list[int]) -> list:
        return [SimpleNamespace(id=7, well_id=DONOR_WELL.id, risk="low")]


def _contour(
    state: WellsState,
    monkeypatch: pytest.MonkeyPatch,
) -> CompensationContourDTO:
    monkeypatch.setattr(get_contour, "CompensationRecommendationRepository", _Pairs)
    monkeypatch.setattr(get_contour, "CompensationDonorRepository", _Donors)
    use_case = GetCompensationContourUseCase.__new__(GetCompensationContourUseCase)
    use_case.session = None
    use_case.well_repository = _Wells()
    use_case.state_service = _State(state)
    return asyncio.run(
        use_case.execute(GetCompensationContourQuery(well_id=LOSS_WELL.id), now=NOW),
    )


def _state(kind: str, loss: float | None) -> WellsState:
    state = WellsState()
    state.stops[LOSS_WELL.id] = Stop(kind, "Снижение дебита по замерам", SINCE)
    if loss is not None:
        state.losses[LOSS_WELL.id] = (loss, date(2026, 11, 28))
        state.loss_sources[LOSS_WELL.id] = "cits"
    return state


def test_decline_is_a_loss_with_its_own_state(monkeypatch: pytest.MonkeyPatch) -> None:
    contour = _contour(_state(STOP_DECLINE, 6.0), monkeypatch)

    assert contour.state == CONTOUR_DECLINE
    assert contour.reason is not None
    assert contour.reason.kind == STOP_DECLINE
    assert contour.losses is not None
    assert contour.losses.value == 6.0
    assert contour.losses.source == "cits"
    assert contour.compensated.value == 1.5
    assert contour.efficiency_percent == 25.0
    assert [donor.well.well_name for donor in contour.main_donors] == ["GRN_0074"]


def test_stop_stays_stopped(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _contour(_state(STOP_IDLE, 6.0), monkeypatch).state == CONTOUR_STOPPED


def test_decline_without_estimate_is_working_not_no_plan(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    contour = _contour(_state(STOP_DECLINE, None), monkeypatch)

    assert contour.state == CONTOUR_WORKING
    assert contour.reason is None
    assert contour.losses is None
