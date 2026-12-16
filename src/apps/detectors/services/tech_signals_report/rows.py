"""Строки отчёта «Сигналы для технолога» — чистая логика, без I/O.

ЭВН (R2): факты отчёта «Обрыв штанг» (``r2_loss_report.rows.WellFacts``) →
колонки образца. ШГН (R9): событие, итог его проверки и данные скважины
(:class:`ShgnFacts`) → те же колонки. Всё считается на конец дня отчёта.
"""

import statistics
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from apps.detectors.dto.internal.tech_signals_report import TechSignalsRowDTO
from apps.detectors.load_imbalance.verification import config as r9
from apps.detectors.load_imbalance.verification.rule import (
    Dynamogram,
    EventVerdict,
    R9Event,
    RepairRecord,
    is_counted_repair,
)
from apps.detectors.services.r2_loss_report import config as r2
from apps.detectors.services.r2_loss_report.rows import (
    AbaiStatus,
    Measure,
    WellFacts,
    num,
)
from apps.detectors.services.r2_loss_report.rows import oil_loss as r2_oil_loss
from apps.detectors.services.tech_signals_report import config
from apps.org.services.oil_field import well_name_prefix

type LiquidPoint = tuple[datetime, float]


# --- общее ---------------------------------------------------------------------


def category(well_name: str, plan_oil: float | None) -> str | None:
    """Категория по нефти техрежима и порогам месторождения."""
    if plan_oil is None:
        return None
    low, high = config.CATEGORY_BOUNDS.get(
        well_name_prefix(well_name),
        config.CATEGORY_DEFAULT_BOUNDS,
    )
    if plan_oil < low:
        return config.CATEGORY_LOW
    if plan_oil >= high:
        return config.CATEGORY_HIGH
    return config.CATEGORY_MID


def _median(values: Sequence[float]) -> float | None:
    return statistics.median(values) if values else None


def gzu_before(points: Iterable[LiquidPoint], signal_at: datetime) -> float | None:
    """Медиана жидкости за ``GZU_BEFORE_DAYS`` сут до сигнала (по суткам)."""
    start = signal_at.date()
    since = start - timedelta(days=config.GZU_BEFORE_DAYS)
    return _median([value for at, value in points if since <= at.date() < start])


def gzu_after(
    points: Iterable[LiquidPoint],
    signal_at: datetime,
    *,
    day_end: datetime,
) -> float | None:
    """Медиана жидкости за последние ``GZU_RECENT_DAYS`` сут до конца дня, только
    после сигнала. Более старые замеры — не «после»: у стоящей скважины они
    описывают время до остановки."""
    since = max(signal_at, day_end - timedelta(days=config.GZU_RECENT_DAYS))
    return _median([value for at, value in points if since <= at < day_end])


def gzu_text(before: float | None, after: float | None) -> str:
    """«12,4 → 3,1», «12,4 → нет замера», «нет замера → 98,6»."""
    left = num(before) if before is not None else "нет замера"
    right = num(after) if after is not None else "нет замера"
    return f"{left} → {right}"


def status_text(status: AbaiStatus | None) -> str:
    """«В работе» или «В простое: Нет подачи с 04.12 15:00» (начало простоя)."""
    if status is None:
        return "нет статуса"
    if status.is_work:
        return status.name
    label = f"{status.name}: {status.reason}" if status.reason else status.name
    return f"{label} с {status.since:%d.%m %H:%M}"


# --- ЭВН (R2) -------------------------------------------------------------------


def evn_group(share: float | None) -> str:
    if share is None:
        return config.EVN_GROUP_NO_DATA
    if share < r2.UNTYPICAL_MOMENT_SHARE:
        return config.EVN_GROUP_ROD_BREAK
    return config.EVN_GROUP_UNTYPICAL


def evn_signal_text(facts: WellFacts) -> str:
    """«Момент на полированном штоке (ROD TORQUE, 19-91, регистр 1991) упал до
    16 % от обычного при 120 об/мин, вхолостую 8 ч»."""
    drive = facts.drive
    share = drive.moment_share
    if share is None:
        return f"Нет данных станции за {r2.DRIVE_AFTER_MINUTES} мин после сигнала"
    text = (
        "Момент на полированном штоке (ROD TORQUE, 19-91, регистр 1991) упал до "
        f"{round(share * 100)} % от обычного"
    )
    if drive.rpm_after:
        text += f" при {num(drive.rpm_after, 0)} об/мин"
    if drive.stopped_at is not None:
        hours = (drive.stopped_at - facts.signal_at).total_seconds() / 3600
        if hours < config.EVN_IDLE_MIN_HOURS:
            text += ", сразу остановлен"
        else:
            text += f", вхолостую {round(hours)} ч"
    elif drive.running_at_end:
        text += ", привод вращается без нагрузки"
    return text


def _liquid(points: Iterable[Measure]) -> list[LiquidPoint]:
    return [(m.at, m.liquid) for m in points if m.liquid is not None]


def evn_confirmation(
    facts: WellFacts,
    *,
    before: float | None,
    after: float | None,
) -> str:
    """Остановка ABAI → замер ГЗУ после сигнала → «пока нет»."""
    status = facts.status
    if status is not None and not status.is_work:
        return f"остановлена, в ABAI «{status.reason or status.name}»"
    if after is not None:
        if before is not None:
            return f"ГЗУ после сигнала {num(after)} из {num(before)} м3/сут"
        return f"ГЗУ после сигнала {num(after)} м3/сут, до сигнала замеров нет"
    return "пока нет: ремонта и замера ГЗУ после сигнала нет"


def evn_row(
    facts: WellFacts,
    *,
    report_date: date,
    day_end: datetime,
    oil_field: str | None,
) -> TechSignalsRowDTO:
    points = _liquid([*facts.measures_before, *facts.measures_after])
    before = gzu_before(points, facts.signal_at)
    after = gzu_after(points, facts.signal_at, day_end=day_end)
    return TechSignalsRowDTO(
        kind=config.KIND_EVN,
        incident_id=facts.incident_id,
        well_id=facts.well_id,
        oil_field=oil_field,
        well_name=facts.well_name,
        group=evn_group(facts.drive.moment_share),
        category=category(facts.well_name, facts.plan_oil),
        plan_liquid=facts.plan_liquid,
        plan_oil=facts.plan_oil,
        plan_water_cut=facts.plan_water_cut,
        signal_text=evn_signal_text(facts),
        confirmation=evn_confirmation(facts, before=before, after=after),
        since=facts.signal_at,
        days_without_repair=max(0, (report_date - facts.signal_at.date()).days),
        # Скважина не добывает (отбор «Обрыв штанг») — недобор весь режим.
        oil_loss=r2_oil_loss(facts, 1.0),
        gzu=gzu_text(before, after),
        abai_status=status_text(facts.status),
    )


# --- ШГН (R9) --------------------------------------------------------------------


@dataclass(slots=True)
class ShgnFacts:
    """Событие R9 скважины, итог проверки и данные на конец дня отчёта."""

    well_id: int
    well_name: str
    event: R9Event
    verdict: EventVerdict
    liquid: list[LiquidPoint] = field(default_factory=list)
    dynamograms: list[Dynamogram] = field(default_factory=list)
    repairs: list[RepairRecord] = field(default_factory=list)
    status: AbaiStatus | None = None
    plan_oil: float | None = None
    plan_liquid: float | None = None
    plan_water_cut: float | None = None
    # Максимум обратного момента за период сигнала, % от максимального.
    reverse_moment_max: float | None = None


def shgn_signal_text(facts: ShgnFacts) -> str:
    if facts.reverse_moment_max is None:
        return "Перекос нагрузки по ходу (записей станции за период сигнала нет)"
    return (
        "Перекос нагрузки по ходу: обратный момент на редукторе "
        f"{round(facts.reverse_moment_max)} % от максимального"
    )


def _short(text: str) -> str:
    text = " ".join(text.split())
    if len(text) <= config.DYN_TEXT_MAX_CHARS:
        return text
    return text[: config.DYN_TEXT_MAX_CHARS - 1].rstrip() + "…"


def _dyn_text(dyn: Dynamogram, *, before_signal: bool = False) -> str:
    when = f"{dyn.meas_date:%d.%m}" + (" (до сигнала)" if before_signal else "")
    text = f"динамограмма {when}: {_short(dyn.conclusion)}"
    if dyn.h_din:
        text += f", Ндин {num(dyn.h_din, 0)} м"
    return text


_BY_STUDY = frozenset({r9.OUTCOME_CONFIRMED_STUDY, r9.OUTCOME_CONFIRMED_UNDERFILL})


def shgn_confirmation(facts: ShgnFacts, *, report_date: date) -> str:
    """Остановка ABAI; подтверждение динамограммой — та, что дала итог;
    иначе последняя динамограмма после начала события; иначе последняя до."""
    verdict = facts.verdict
    start = facts.event.start.date()
    if verdict.outcome == r9.OUTCOME_CONFIRMED_STOP and verdict.stop is not None:
        return (
            f"остановлена {verdict.stop.since:%d.%m}, в ABAI «{verdict.stop.label}», "
            "ремонт не оформлен"
        )
    if verdict.outcome in _BY_STUDY and verdict.dynamogram is not None:
        dyn = verdict.dynamogram
        return _dyn_text(dyn, before_signal=dyn.meas_date < start)
    dated = sorted(
        (dyn for dyn in facts.dynamograms if dyn.conclusion.strip()),
        key=lambda dyn: dyn.meas_date,
    )
    after = [dyn for dyn in dated if start <= dyn.meas_date <= report_date]
    before = [dyn for dyn in dated if dyn.meas_date < start]
    if after:
        return _dyn_text(after[-1])
    if before:
        last = before[-1]
        return (
            f"после сигнала динамограммы нет; последняя {last.meas_date:%d.%m} "
            f"(до сигнала): {_short(last.conclusion)}"
        )
    return "динамограммы нет"


def _oil_share(facts: ShgnFacts) -> float | None:
    if facts.plan_oil is None or not facts.plan_liquid:
        return None
    return facts.plan_oil / facts.plan_liquid


def shgn_gzu(
    facts: ShgnFacts,
    *,
    day_end: datetime,
) -> tuple[float | None, float | None]:
    before = gzu_before(facts.liquid, facts.event.start)
    after = gzu_after(facts.liquid, facts.event.start, day_end=day_end)
    return before, after


def shgn_oil_loss(
    facts: ShgnFacts,
    *,
    day_end: datetime,
) -> tuple[float | None, bool]:
    """(недобор нефти, оценка ли): (жидкость до − после) × доля нефти режима;
    без замера после — жидкость до × доля нефти."""
    share = _oil_share(facts)
    before, after = shgn_gzu(facts, day_end=day_end)
    if share is None or before is None:
        return None, False
    if after is None:
        return round(before * share, 2), True
    return round(max(0.0, before - after) * share, 2), False


def _loss_share(before: float | None, after: float | None) -> float:
    if not before:
        return 0.0
    if after is None:
        return 1.0
    return max(0.0, (before - after) / before)


def include_shgn(facts: ShgnFacts, *, report_date: date, day_end: datetime) -> bool:
    """Итог из пяти групп, ремонта после события не было, сигнал не старый с
    малым недобором у работающей скважины."""
    if facts.verdict.outcome not in config.SHGN_GROUPS:
        return False
    repair_from = facts.event.start.date() - timedelta(days=r9.WINDOW_BEFORE_DAYS)
    if any(
        is_counted_repair(repair)
        and repair.start < day_end
        and repair.start.date() >= repair_from
        for repair in facts.repairs
    ):
        return False
    before, after = shgn_gzu(facts, day_end=day_end)
    stale = (report_date - facts.event.end.date()).days > config.SHGN_STALE_SIGNAL_DAYS
    small_loss = _loss_share(before, after) < config.SHGN_STALE_LOSS_SHARE
    working = facts.status is not None and facts.status.is_work
    return not (stale and small_loss and working)


def shgn_row(
    facts: ShgnFacts,
    *,
    report_date: date,
    day_end: datetime,
    oil_field: str | None,
) -> TechSignalsRowDTO:
    before, after = shgn_gzu(facts, day_end=day_end)
    loss, estimated = shgn_oil_loss(facts, day_end=day_end)
    return TechSignalsRowDTO(
        kind=config.KIND_SHGN,
        incident_id=facts.event.incident_ids[0],
        well_id=facts.well_id,
        oil_field=oil_field,
        well_name=facts.well_name,
        group=config.SHGN_GROUPS[facts.verdict.outcome],
        outcome=facts.verdict.outcome,
        category=category(facts.well_name, facts.plan_oil),
        plan_liquid=facts.plan_liquid,
        plan_oil=facts.plan_oil,
        plan_water_cut=facts.plan_water_cut,
        signal_text=shgn_signal_text(facts),
        confirmation=shgn_confirmation(facts, report_date=report_date),
        since=facts.event.start,
        days_without_repair=max(0, (report_date - facts.event.start.date()).days),
        oil_loss=loss,
        oil_loss_estimated=estimated,
        gzu=gzu_text(before, after),
        abai_status=status_text(facts.status),
    )


# --- сортировка и итоги ------------------------------------------------------------


def _group_rank(row: TechSignalsRowDTO) -> int:
    groups = (
        config.EVN_GROUPS
        if row.kind == config.KIND_EVN
        else tuple(config.SHGN_GROUPS.values())
    )
    return groups.index(row.group) if row.group in groups else len(groups)


def sort_rows(rows: Iterable[TechSignalsRowDTO]) -> list[TechSignalsRowDTO]:
    """Вид насоса → группа (в порядке правила) → недобор, крупные сверху."""
    return sorted(
        rows,
        key=lambda row: (
            config.KIND_ORDER.index(row.kind),
            _group_rank(row),
            row.oil_loss is None,
            -(row.oil_loss or 0),
            row.well_name,
        ),
    )


def total_oil_loss(rows: Iterable[TechSignalsRowDTO]) -> float:
    return round(sum(row.oil_loss or 0 for row in rows), 1)
