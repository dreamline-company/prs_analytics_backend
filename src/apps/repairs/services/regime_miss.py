"""Невыход на техрежим после ремонта — отклонение в матрице скважин.

Заказчик (08.12.2026): красная ячейка и «Откл» ставятся по двум признакам —
нарушения ТБ и невыход на техрежим. Выход на режим известен только после конца
ремонта (медиана дебита жидкости за месяц после него против плана режима),
поэтому у скважины он держится в матрице ``REGIME_MISS_DAYS`` суток после
окончания ремонта. Невыход — факт ниже плана: ``deviation_pct`` ниже порога.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

# Сколько суток после конца ремонта невыход на режим остаётся отклонением.
REGIME_MISS_DAYS = 7
# Отклонение факта от плана, %, ниже которого скважина считается не вышедшей на режим.
REGIME_MISS_THRESHOLD_PCT = 0.0


@dataclass(frozen=True, slots=True)
class RegimeResult:
    plan: float | None
    current: float | None
    deviation_pct: float


def regime_miss_of(metrics: dict[str, Any] | None) -> RegimeResult | None:
    """Невыход на режим по метрикам KPI ремонта; ``None`` — вышла или не посчитать."""
    regime = (metrics or {}).get("tech_regime")
    if not isinstance(regime, dict):
        return None
    deviation = regime.get("deviation_pct")
    if not isinstance(deviation, (int, float)) or isinstance(deviation, bool):
        return None
    if deviation >= REGIME_MISS_THRESHOLD_PCT:
        return None
    return RegimeResult(
        plan=regime.get("plan"),
        current=regime.get("current"),
        deviation_pct=float(deviation),
    )
