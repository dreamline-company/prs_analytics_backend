"""KPI «СПО»: план ремонта + лог СПО → соответствует или нет."""

from __future__ import annotations

import asyncio
from io import BytesIO
from types import SimpleNamespace

from apps.repairs.tasks.fill_analytics.kpi.repair_kpi_calculator import (
    RepairKPICalculator,
)

HEADER = "timestamp,datetime,hook_weight_t,h2s_mg_m3,ch4_percent\n"
TRIP_CSV = HEADER + "".join(
    f"0,2026-11-02T{h:02d}:00:00,{0.5 + (h % 2) * 4},,\n" for h in range(8)
)
FLAT_CSV = HEADER + "0,2026-11-02T10:00:00,0.5,,\n0,2026-11-02T10:05:00,0.5,,\n"


class _Repo:
    """Репозиторий-заглушка: любой запрос возвращает одну и ту же строку."""

    def __init__(self, row: object) -> None:
        self.row = row

    async def get_by_analytics_id(self, _id: int) -> object:
        return self.row

    async def get_by_id(self, _id: int) -> object:
        return self.row


class _Storage:
    def __init__(self, csv: str) -> None:
        self.csv = csv

    async def download_file(self, _key: str) -> BytesIO:
        return BytesIO(self.csv.encode())


def _calculator(csv: str, *, linked: bool = True) -> RepairKPICalculator:
    calc = object.__new__(RepairKPICalculator)
    link = SimpleNamespace(spo_id=7) if linked else None
    calc.analytics_spo_repo = _Repo(link)
    calc.spo_repo = _Repo(SimpleNamespace(chart_file_id=9))
    calc.file_repo = _Repo(SimpleNamespace(file="spo/1/2/chart.csv"))
    calc.storage = _Storage(csv)
    return calc


def _run(calc: RepairKPICalculator, work_plan: str) -> dict:
    repair = SimpleNamespace(work_plan=work_plan, work_list=None)
    return asyncio.run(
        calc._spo_analysis(  # noqa: SLF001
            1,
            repair,  # type: ignore[arg-type]
            None,
            por_file_id=None,
        ),
    )


def test_gno_change_with_trip_in_log_matches() -> None:
    block = _run(_calculator(TRIP_CSV), "Смена насоса")

    assert block["deviation_pct"] == 0
    assert "соответствует плану" in block["verdict"]


def test_gno_change_without_trip_in_log_mismatches() -> None:
    block = _run(_calculator(FLAT_CSV), "Смена насоса")

    assert block["deviation_pct"] == 100
    assert "не соответствует" in block["verdict"]


def test_gno_change_without_linked_spo_is_no_data() -> None:
    block = _run(_calculator(TRIP_CSV, linked=False), "Смена насоса")

    assert block["deviation_pct"] is None
    assert "не привязан" in block["verdict"]


def test_empty_plan_has_nothing_to_compare() -> None:
    block = _run(_calculator(TRIP_CSV), "")

    assert block["deviation_pct"] is None
    assert "не найден" in block["verdict"]
