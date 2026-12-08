"""Матрица скважин: невыход на техрежим после недавнего ремонта — отклонение."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace

from apps.wells.use_cases.get_wells_matrix import GetWellsMatrixUseCase

END = datetime(2026, 12, 5, 12, 0)  # noqa: DTZ001
WELLS = [
    SimpleNamespace(id=1, abai_id=101, name="ATB_0046"),  # не вышла на режим
    SimpleNamespace(id=2, abai_id=102, name="ATB_0047"),  # вышла
    SimpleNamespace(id=3, abai_id=103, name="ATB_0048"),  # KPI ещё нет
]


class _Repairs:
    def __init__(self) -> None:
        self.asked: list[int] = []

    async def list_finished_since(self, abai_ids: list[int], **_kw: datetime) -> list:
        self.asked = list(abai_ids)
        return [
            SimpleNamespace(id=11, abai_well_id=101, end_time=END),
            SimpleNamespace(id=12, abai_well_id=102, end_time=END),
            SimpleNamespace(id=13, abai_well_id=103, end_time=END),
            # более ранний ремонт той же скважины не должен перебивать последний
            SimpleNamespace(id=10, abai_well_id=101, end_time=END - timedelta(days=3)),
        ]


class _Analytics:
    async def list_by_repair_ids(self, ids: list[int]) -> list:
        return [SimpleNamespace(id=rid * 10, repair_id=rid) for rid in ids]


class _Kpi:
    async def list_by_analytics_ids(self, _ids: list[int]) -> list:
        def kpi(analytics_id: int, deviation: float) -> SimpleNamespace:
            return SimpleNamespace(
                analytics_id=analytics_id,
                metrics={
                    "tech_regime": {
                        "plan": 11.0,
                        "current": 5.0,
                        "deviation_pct": deviation,
                    },
                },
            )

        return [kpi(110, -54.5), kpi(120, 241.2)]


def _use_case(repairs: _Repairs) -> GetWellsMatrixUseCase:
    return GetWellsMatrixUseCase(
        ngdu_wells_service=None,  # type: ignore[arg-type]
        repair_repository=repairs,  # type: ignore[arg-type]
        repair_brigade_repository=None,  # type: ignore[arg-type]
        unique_brigade_repository=None,  # type: ignore[arg-type]
        cm_brigade_repository=None,  # type: ignore[arg-type]
        cm_brigade_error_screen_repository=None,  # type: ignore[arg-type]
        spo_repository=None,  # type: ignore[arg-type]
        mrp_inputs_service=None,  # type: ignore[arg-type]
        analytics_repository=_Analytics(),  # type: ignore[arg-type]
        kpi_repository=_Kpi(),  # type: ignore[arg-type]
    )


def test_only_the_well_below_plan_gets_the_deviation() -> None:
    repairs = _Repairs()

    result = asyncio.run(_use_case(repairs)._regime_miss_by_abai_well(WELLS))  # noqa: SLF001

    assert list(result) == [101]
    assert result[101].repair_id == 11
    assert result[101].deviation_pct == -54.5
    assert result[101].plan == 11.0
    assert result[101].current == 5.0


def test_no_wells_no_queries() -> None:
    repairs = _Repairs()

    assert asyncio.run(_use_case(repairs)._regime_miss_by_abai_well([])) == {}  # noqa: SLF001
    assert repairs.asked == []
