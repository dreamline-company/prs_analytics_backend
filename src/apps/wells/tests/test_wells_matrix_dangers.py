"""Нарушения ТБ в матрице скважин: по ремонту, не по бригаде; подтверждённые."""

from __future__ import annotations

import asyncio
from datetime import datetime
from types import SimpleNamespace

import pytest

from apps.wells.use_cases import get_wells_matrix as module
from apps.wells.use_cases.get_wells_matrix import GetWellsMatrixUseCase

BRIGADE = SimpleNamespace(id=307, name="Бригада №1")


def _day(month: int, day: int) -> datetime:
    return datetime(2026, month, day)  # noqa: DTZ001


OLD = SimpleNamespace(id=1, abai_well_id=11, start_time=_day(11, 13), end_time=None)
NEW = SimpleNamespace(id=2, abai_well_id=22, start_time=_day(11, 29), end_time=None)


def _screen(day: datetime) -> SimpleNamespace:
    return SimpleNamespace(
        brigade_id=900, timestamp=day, description="", screen="x.png",
    )


class _Screens:
    """Репозиторий экранов CM: запоминает, просили ли только подтверждённые."""

    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def list_by_brigade_ids_in_range(
        self,
        _ids: list[int],
        **kwargs: object,
    ) -> list:
        self.calls.append(kwargs)
        return [_screen(_day(11, 20)), _screen(_day(12, 3))]


def _use_case(screens: _Screens) -> GetWellsMatrixUseCase:
    return GetWellsMatrixUseCase(
        ngdu_wells_service=None,  # type: ignore[arg-type]
        repair_repository=None,  # type: ignore[arg-type]
        repair_brigade_repository=None,  # type: ignore[arg-type]
        unique_brigade_repository=None,  # type: ignore[arg-type]
        cm_brigade_repository=None,  # type: ignore[arg-type]
        cm_brigade_error_screen_repository=screens,  # type: ignore[arg-type]
        spo_repository=None,  # type: ignore[arg-type]
        mrp_inputs_service=None,  # type: ignore[arg-type]
    )


@pytest.fixture(autouse=True)
def _cm_match(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_match(_brigades: object, **_kwargs: object) -> dict[int, list[int]]:
        return {BRIGADE.id: [900]}

    monkeypatch.setattr(module, "match_cm_brigades", fake_match)


def test_screen_goes_to_the_latest_started_repair_of_the_brigade() -> None:
    screens = _Screens()
    result = asyncio.run(
        _use_case(screens)._load_dangers_by_repair_id(  # noqa: SLF001
            {OLD.id: BRIGADE, NEW.id: BRIGADE},  # type: ignore[dict-item]
            {OLD.abai_well_id: OLD, NEW.abai_well_id: NEW},  # type: ignore[dict-item]
        ),
    )

    # 20.11 — до начала нового ремонта, остаётся за старым; 03.12 — за новым.
    assert [s.timestamp.day for s in result[OLD.id]] == [20]
    assert [s.timestamp.day for s in result[NEW.id]] == [3]


def test_only_confirmed_screens_are_requested() -> None:
    screens = _Screens()
    asyncio.run(
        _use_case(screens)._load_dangers_by_repair_id(  # noqa: SLF001
            {NEW.id: BRIGADE},  # type: ignore[dict-item]
            {NEW.abai_well_id: NEW},  # type: ignore[dict-item]
        ),
    )

    assert screens.calls
    assert all(call["processed_only"] is True for call in screens.calls)


def test_repair_without_brigade_has_no_dangers() -> None:
    result = asyncio.run(
        _use_case(_Screens())._load_dangers_by_repair_id(  # noqa: SLF001
            {},
            {NEW.abai_well_id: NEW},  # type: ignore[dict-item]
        ),
    )

    assert result == {}
