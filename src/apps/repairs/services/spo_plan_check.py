"""Соответствие СПО плану работ: по плану нужна замена ГНО — было ли СПО.

Заказчик: «по плану должны поменять ГНО, СПО соответствует или не соответствует
этим работам». План — ПОР и план/перечень работ ремонта из ABAI; СПО — лог
прибора. Проверяется сам факт СПО: в логе есть подъём и спуск (вес на крюке
меняется, запись идёт не минуты). Число труб и что именно подняли лог не
хранит — в нём только вес на крюке и газ.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from statistics import quantiles
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

# Работы плана, для которых нужно СПО. Текст приводится к нижнему регистру.
_PLAN_PATTERNS = (
    r"(?:смен|замен)\w*\s+(?:\w+\s+)?(?:насос|нкт|штанг)\w*",
    r"\bсм\.?\s*(?:нн|нгн|насос)\w*",
    r"перевод\s+на\s+(?:шгн|эцн|угн)\w*",
    r"спуск\w*\s+(?:подземного\s+)?оборудован\w*",
    r"глубинно-?насосн\w*",
    r"\bгно\b",
    r"[↑↓]\s*по\b",
)
_PLAN_RE = re.compile("|".join(_PLAN_PATTERNS), re.IGNORECASE)

MAX_PLAN_QUOTES = 3
# Замер СПО не длиннее этого от своей медианной точки в обе стороны.
_MAX_SPREAD = timedelta(days=2)
# Короче этого и без перепада веса записи за СПО не считаем.
MIN_LOG_HOURS = 0.5
MIN_WEIGHT_SWING_T = 1.0

DEVIATION_MATCH = 0.0
DEVIATION_MISMATCH = 100.0


@dataclass(frozen=True, slots=True)
class SpoLogActivity:
    hours: float
    max_weight_t: float
    swing_t: float

    @property
    def has_trip(self) -> bool:
        return self.hours >= MIN_LOG_HOURS and self.swing_t >= MIN_WEIGHT_SWING_T


@dataclass(frozen=True, slots=True)
class SpoPlanVerdict:
    deviation_pct: float | None
    verdict: str


def plan_spo_works(texts: Iterable[str | None]) -> list[str]:
    """Работы плана, требующие СПО (замена насоса, НКТ, штанг, ↑ПО …), без повторов."""
    found: list[str] = []
    for text in texts:
        for match in _PLAN_RE.finditer(text or ""):
            quote = " ".join(match.group(0).split())
            if quote.lower() not in {f.lower() for f in found}:
                found.append(quote)
    return found[:MAX_PLAN_QUOTES]


def spo_log_activity(chart_csv: str) -> SpoLogActivity | None:
    """Длительность записи и перепад веса на крюке по chart.csv; ``None`` — веса нет."""
    reader = csv.DictReader(io.StringIO(chart_csv))
    weights: list[float] = []
    times: list[datetime] = []
    for row in reader:
        try:
            weight = float(row.get("hook_weight_t") or "")
            moment = datetime.fromisoformat(row.get("datetime") or "")
        except ValueError:
            continue
        weights.append(weight)
        times.append(moment)
    # Разбор сырых данных оставляет единичные точки с датами 1970–2041: они
    # растягивают запись на годы. Берём точки в пределах суток от медианы.
    if times:
        middle = sorted(times)[len(times) // 2]
        kept = [
            (w, t) for w, t in zip(weights, times) if abs(t - middle) <= _MAX_SPREAD
        ]
        weights = [w for w, _ in kept]
        times = [t for _, t in kept]
    if len(weights) < 2:  # noqa: PLR2004 — нужен хотя бы один интервал
        return None
    cuts = quantiles(weights, n=20, method="inclusive")  # 5%, 10%, …, 95%
    return SpoLogActivity(
        hours=(max(times) - min(times)).total_seconds() / 3600,
        max_weight_t=max(weights),
        swing_t=cuts[-1] - cuts[0],
    )


def _hours_text(hours: float) -> str:
    return f"{round(hours * 60)} мин" if hours < 1 else f"{hours:.1f} ч"


def spo_plan_verdict(
    *,
    plan_texts: Iterable[str | None],
    spo_linked: bool,
    activity: SpoLogActivity | None,
) -> SpoPlanVerdict:
    texts = [t for t in plan_texts if t and t.strip()]
    if not texts:
        return SpoPlanVerdict(
            None,
            "План работ (ПОР, план ремонта) не найден — сверить СПО не с чем.",
        )
    works = plan_spo_works(texts)
    if not works:
        return SpoPlanVerdict(
            None,
            "В плане нет замены ГНО и подъёма/спуска — проверка СПО не требуется.",
        )
    plan = "по плану: " + "; ".join(works)
    if not spo_linked:
        return SpoPlanVerdict(
            None,
            f"Нет данных: {plan}, лог СПО к ремонту не привязан.",
        )
    if activity is None:
        return SpoPlanVerdict(
            None,
            f"Нет данных: {plan}, в логе СПО нет записи веса на крюке.",
        )
    log = (
        f"запись {_hours_text(activity.hours)}, "
        f"вес на крюке до {activity.max_weight_t:.1f} т"
    )
    if activity.has_trip:
        return SpoPlanVerdict(
            DEVIATION_MATCH,
            f"СПО соответствует плану: {plan}; в логе подъём и спуск ({log}).",
        )
    return SpoPlanVerdict(
        DEVIATION_MISMATCH,
        f"СПО не соответствует плану: {plan}, а в логе подъёма и спуска нет ({log}).",
    )
