"""Потери при падении дебита: скважина работает, но по замерам даёт меньше.

Решение 28.11.2026 (docs/plans/compensation_decline_losses_plan.md; методика, п. 1 —
«резкое падение дебита» как событие-потеря):

- событие — открытый эпизод R10 «снижение дебита по замерам» (``liquid_loss``)
  у скважины, которая работает (не «стоит» и не «ремонт»): тот же сигнал, что
  даёт «Отклонение» в карточке. R10 считается только по ЖМГ — у Кайнара таких
  потерь нет;
- потеря живёт, пока открыт эпизод: дебит вернулся, поставили простой, замер
  устарел или серия ушла в хронику — эпизод закрыт, потери нет;
- величина — по замерам ЦИТС, как сам R10 и профиль добычи: медиана нефти
  последних замеров в работе до начала серии минус медиана нефти последних
  замеров серии; «до» нет — план техрежима (``loss_source = plan``);
- сбой ГЗУ (эпизоды у нескольких скважин одной ГЗУ начались почти разом) —
  потерь не заводим: замерная установка врёт у всех сразу.

Время везде местное наивное: замеры ЦИТС, начало эпизода R10 (полночь первых
суток серии) и ``now``.
"""

from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from statistics import median

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.compensation.constants import (
    DECLINE_BASE_DAYS,
    DECLINE_BASE_MEASUREMENTS,
    DECLINE_CURRENT_MEASUREMENTS,
    DECLINE_GZU_MIN_WELLS,
    DECLINE_GZU_SHARE,
    DECLINE_GZU_WINDOW_DAYS,
    PLAN_GRACE_DAYS,
    STOP_DECLINE,
)
from apps.compensation.services.losses import (
    MIN_FACT,
    RUNNING_STATES,
    SOURCE_PLAN,
    LossValue,
    current_states,
)
from apps.compensation.services.pool_data import gzu_by_well
from apps.detectors.cits_events.incident_config import REASON_LIQUID_LOSS
from apps.detectors.models.incident import INCIDENT_STATUS_ACTIVE
from apps.telemetry.repositories.tech_regime import TechRegimeRepository
from apps.telemetry.repositories.telemetry import TelemetryRepository

SOURCE_CITS = "cits"
DECLINE_TEXT = "Снижение дебита по замерам"
# Код детектора R10 (``run_incidents.DETECTOR_CODE``): модуль таска тянет за
# собой Celery, поэтому код повторён здесь.
R10_DETECTOR_CODE = "R10"

SQL_R10_ACTIVE = """
    select well_id, opened_at from detectors_incident
    where detector_code = :code and reason_code = :reason and status = :status
      and well_id = any(:ids)
"""


@dataclass(frozen=True, slots=True)
class OilMeasurement:
    """Замер ЦИТС: нефть, т/сут, и жидкость, м³/сут."""

    time: datetime
    oil: float | None
    liquid: float | None


def _by_minute(measurements: Sequence[OilMeasurement]) -> list[OilMeasurement]:
    """По времени; дубль (та же минута) — один, последний."""
    unique = {item.time.replace(second=0, microsecond=0): item for item in measurements}
    return [unique[moment] for moment in sorted(unique)]


def decline_value(
    measurements: Sequence[OilMeasurement],
    since: datetime,
    plan: float | None,
) -> tuple[float | None, str | None]:
    """Величина потери и источник «до»; потерю не оценить или её нет — (None, None).

    «До» — медиана нефти последних ``DECLINE_BASE_MEASUREMENTS`` замеров в
    работе (есть жидкость и нефть) за ``DECLINE_BASE_DAYS`` суток до начала
    серии; «сейчас» — медиана нефти последних ``DECLINE_CURRENT_MEASUREMENTS``
    замеров с начала серии, нули тоже (серия нулей — это и есть падение).
    """
    ordered = _by_minute(measurements)
    base = [
        item.oil
        for item in ordered
        if since - timedelta(days=DECLINE_BASE_DAYS) <= item.time < since
        and item.liquid is not None
        and item.liquid > 0
        and item.oil is not None
    ][-DECLINE_BASE_MEASUREMENTS:]
    series = [
        item.oil for item in ordered if item.time >= since and item.oil is not None
    ][-DECLINE_CURRENT_MEASUREMENTS:]
    if not series:
        return None, None
    if base:
        before, source = median(base), SOURCE_CITS
    elif plan is not None and plan > 0:
        before, source = plan, SOURCE_PLAN
    else:
        return None, None
    loss = before - median(series)
    if loss < MIN_FACT:
        return None, None
    return loss, source


def gzu_failures(
    episodes: Mapping[int, datetime],
    gzu: Mapping[int, int | None],
    running_by_gzu: Mapping[int, int],
) -> set[int]:
    """Скважины, чьё падение — скорее сбой ГЗУ, чем их собственное.

    ``episodes`` — начало открытого эпизода R10 по скважине (все скважины
    области, в том числе стоящие: нули у них — тоже показание установки);
    ``gzu`` — ГЗУ скважины; ``running_by_gzu`` — сколько скважин ГЗУ работает.
    Скважина без ГЗУ сбоем установки не помечается.
    """
    window = timedelta(days=DECLINE_GZU_WINDOW_DAYS)
    by_gzu: dict[int, list[tuple[int, datetime]]] = defaultdict(list)
    for well_id, since in episodes.items():
        group = gzu.get(well_id)
        if group is not None:
            by_gzu[group].append((well_id, since))
    result = set()
    for group, items in by_gzu.items():
        running = running_by_gzu.get(group, 0)
        for well_id, since in items:
            together = sum(1 for _other, at in items if abs(at - since) <= window)
            if together >= DECLINE_GZU_MIN_WELLS or (
                together >= 2  # noqa: PLR2004 — одна скважина не «все сразу»
                and together >= DECLINE_GZU_SHARE * running
            ):
                result.add(well_id)
    return result


async def compute_decline_losses(
    app: AsyncSession,
    wells: list,
    *,
    now: datetime,
) -> list[LossValue]:
    """``wells`` — скважины контура (``Well``); ``now`` — местное наивное время.

    Стоящие скважины сюда не попадают: их потеря — ``compute_losses``.
    """
    by_id = {well.id: well for well in wells}
    if not by_id:
        return []
    rows = await app.execute(
        text(SQL_R10_ACTIVE),
        {
            "code": R10_DETECTOR_CODE,
            "reason": REASON_LIQUID_LOSS,
            "status": INCIDENT_STATUS_ACTIVE,
            "ids": list(by_id),
        },
    )
    episodes: dict[int, datetime] = dict(rows.tuples().all())
    if not episodes:
        return []
    states = await current_states(app, list(by_id))
    running = {
        well_id
        for well_id, (state, _since) in states.items()
        if state in RUNNING_STATES
    }
    candidates = sorted(set(episodes) & running)
    if not candidates:
        return []

    gzu = {
        well_id: item.abai_id
        for well_id, item in (await gzu_by_well(app, list(by_id))).items()
    }
    running_by_gzu = Counter(
        gzu[well_id] for well_id in running if gzu.get(well_id) is not None
    )
    failed = gzu_failures(episodes, gzu, running_by_gzu)
    candidates = [well_id for well_id in candidates if well_id not in failed]
    if not candidates:
        return []

    history = await TelemetryRepository(app).list_by_well_ids_in_period(
        candidates,
        date_time_from=min(episodes[w] for w in candidates)
        - timedelta(days=DECLINE_BASE_DAYS),
        date_time_to=now,
    )
    regimes = await TechRegimeRepository(app).get_current_by_abai_well_ids(
        [by_id[well_id].abai_id for well_id in candidates],
        on_date=now.date(),
        grace_days=PLAN_GRACE_DAYS,
    )
    result = []
    for well_id in candidates:
        well = by_id[well_id]
        regime = regimes.get(well.abai_id)
        value, source = decline_value(
            [
                OilMeasurement(row.date_time, row.qm_oil, row.qv_liquid)
                for row in history.get(well_id, [])
            ],
            episodes[well_id],
            regime.oil if regime is not None else None,
        )
        if value is None:
            continue
        result.append(
            LossValue(
                well_id=well_id,
                stop_kind=STOP_DECLINE,
                stop_text=DECLINE_TEXT,
                stop_since=episodes[well_id],
                loss=round(value, 3),
                source=source,
                gzu_abai_id=gzu.get(well_id),
            ),
        )
    return result
