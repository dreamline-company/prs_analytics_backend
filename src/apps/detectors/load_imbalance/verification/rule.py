"""Проверка событий R9 — чистая логика: эпизоды и данные скважины → итог.

Без I/O. Правило перенесено из валидатора r9-validation (инструкция «Суточный
отчёт по сигналам для технолога», 09.12.2026):

1. Эпизоды R9 скважины склеиваются в события (:func:`glue_events`).
2. Событие проверяется по шагам строго по порядку, срабатывает первый
   подходящий (:func:`evaluate`): ремонт насосного класса → обрыв штанг →
   остановка ABAI → сигнал в простое → утечка по динамограмме → ремонт другого
   вида → недозаполнение → пуск после ремонта → падение подачи → норма по
   динамограмме → периодическая эксплуатация → окно не истекло → нет замеров →
   слабое падение подачи → ложный.

Даты сравниваются по суткам: событие R9 — суточное.
"""

import re
import statistics
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from apps.detectors.load_imbalance.verification import config


@dataclass(frozen=True, slots=True)
class EpisodeSpan:
    """Эпизод R9: начало и последние сутки с тревогой."""

    incident_id: int
    opened_at: datetime
    last_seen_at: datetime
    station_id: int | None = None


@dataclass(frozen=True, slots=True)
class R9Event:
    """Склеенные эпизоды: начало — первый ``opened_at``, конец — последний
    ``last_seen_at``."""

    start: datetime
    end: datetime
    incident_ids: tuple[int, ...]
    station_id: int | None = None


@dataclass(frozen=True, slots=True)
class RepairRecord:
    """Ремонт ABAI (время местное; ``end=None`` — не закрыт)."""

    start: datetime
    end: datetime | None
    work_list: str = ""
    type_name: str = ""
    abai_type_id: int | None = None

    @property
    def effective_end(self) -> datetime:
        return self.end or self.start + timedelta(days=config.REPAIR_OPEN_MAX_DAYS)

    def covers(self, moment: datetime) -> bool:
        return self.start <= moment < self.effective_end

    def covers_day(self, day: date) -> bool:
        return self.start.date() <= day <= self.effective_end.date()


@dataclass(frozen=True, slots=True)
class StatusRecord:
    """Интервал статуса ABAI (время местное; ``until=None`` — открыт)."""

    since: datetime
    until: datetime | None
    code: str | None
    name: str
    reason: str | None = None

    @property
    def label(self) -> str:
        return self.reason or self.name

    @property
    def is_work(self) -> bool:
        return self.code in config.WORK_STATUS_CODES

    def covers(self, moment: datetime) -> bool:
        return self.since <= moment and (self.until is None or moment < self.until)

    def text(self) -> str:
        return f"{self.name} {self.reason or ''}".lower().replace("ё", "е")


@dataclass(frozen=True, slots=True)
class Dynamogram:
    """Исследование ГДИС с заключением: дата, текст, коды, Ндин."""

    meas_date: date
    conclusion: str
    codes: tuple[int, ...] = ()
    h_din: float | None = None

    @property
    def dyn_class(self) -> str:
        return dynamogram_class(self.conclusion, self.codes)


@dataclass(frozen=True, slots=True)
class Measure:
    """Замер ЦИТС (ГЗУ): жидкость, м³/сут."""

    at: datetime
    liquid: float | None


@dataclass(frozen=True, slots=True)
class EventInput:
    event: R9Event
    repairs: Sequence[RepairRecord] = ()
    statuses: Sequence[StatusRecord] = ()
    dynamograms: Sequence[Dynamogram] = ()
    measures: Sequence[Measure] = ()


@dataclass(frozen=True, slots=True)
class Supply:
    """Подача по ГЗУ вокруг начала события, медианы жидкости."""

    before: float | None
    after: float | None
    recent: float | None

    @property
    def drop(self) -> float | None:
        """Доля падения: 0,3 — упала на 30 %."""
        if not self.before or self.after is None:
            return None
        return 1 - self.after / self.before

    @property
    def recovered(self) -> bool:
        return (
            self.before is not None
            and self.recent is not None
            and self.recent > config.SUPPLY_RECOVERED_SHARE * self.before
        )


@dataclass(frozen=True, slots=True)
class EventVerdict:
    outcome: str
    dynamogram: Dynamogram | None = None
    stop: StatusRecord | None = None
    repair: RepairRecord | None = None
    supply: Supply | None = None

    @property
    def label_ru(self) -> str:
        return config.OUTCOME_LABELS_RU[self.outcome]


# --- Классы ---------------------------------------------------------------------


def _norm(text: str | None) -> str:
    return (text or "").lower().replace("ё", "е")


_WORK_CODE_RE = re.compile(r"^\s*(?:tp|тр)\s*(\d+)\s*-\s*(\d+)")


def work_code(type_name: str | None) -> str | None:
    """Код вида работ: «TP 4-1 Ревизия и смена насоса» → «4-1»."""
    match = _WORK_CODE_RE.match(_norm(type_name))
    return f"{match.group(1)}-{match.group(2)}" if match else None


def is_counted_repair(repair: RepairRecord) -> bool:
    """ПРС или КРС; ремонт без типа тоже (тип в ABAI проставлен не у всех)."""
    return (
        repair.abai_type_id is None
        or repair.abai_type_id in config.COUNTED_REPAIR_TYPES
    )


def repair_class(repair: RepairRecord) -> str:
    """КРС; обрыв штанг; полированный шток; насосный класс; прочее."""
    if repair.abai_type_id == config.REPAIR_TYPE_KRS:
        return config.REPAIR_CLASS_KRS
    text = f"{_norm(repair.type_name)} {_norm(repair.work_list)}"
    code = work_code(repair.type_name)
    if config.ROD_BREAK_WORD in text or code == config.ROD_BREAK_CODE:
        return config.REPAIR_CLASS_ROD_BREAK
    about_pump = any(word in text for word in config.PUMP_WORDS)
    if code == config.POLISHED_ROD_CODE and not about_pump:
        return config.REPAIR_CLASS_POLISHED_ROD
    if code in config.PUMP_CODES or about_pump:
        return config.REPAIR_CLASS_PUMP
    return config.REPAIR_CLASS_OTHER


def dynamogram_class(conclusion: str | None, codes: Sequence[int] = ()) -> str:
    """Утечка, недозаполнение, норма или другое — по коду, иначе по тексту."""
    for code in codes:
        if code in config.DYN_CLASS_BY_CODE:
            return config.DYN_CLASS_BY_CODE[code]
    text = _norm(conclusion)
    for patterns, dyn_class in (
        (config.DYN_LEAK_PATTERNS, config.DYN_CLASS_LEAK),
        (config.DYN_UNDERFILL_PATTERNS, config.DYN_CLASS_UNDERFILL),
        (config.DYN_NORMAL_PATTERNS, config.DYN_CLASS_NORMAL),
    ):
        if any(pattern in text for pattern in patterns):
            return dyn_class
    return config.DYN_CLASS_OTHER


# --- События ---------------------------------------------------------------------


def _breaks_event(
    since: datetime,
    until: datetime,
    repairs: Sequence[RepairRecord],
    statuses: Sequence[StatusRecord],
) -> bool:
    """Между эпизодами был ремонт или статус ПРС/КРС."""
    for repair in repairs:
        if (
            is_counted_repair(repair)
            and repair.start < until
            and (repair.effective_end > since)
        ):
            return True
    for status in statuses:
        if status.is_work:
            continue
        ends = status.until or until
        if status.since < until and ends > since:
            text = status.text()
            if any(word in text for word in config.EVENT_BREAK_STATUS_PATTERNS):
                return True
    return False


def glue_events(
    episodes: Sequence[EpisodeSpan],
    *,
    repairs: Sequence[RepairRecord] = (),
    statuses: Sequence[StatusRecord] = (),
) -> list[R9Event]:
    """Эпизоды одной скважины → события по времени."""
    gap = timedelta(days=config.EVENT_GAP_DAYS)
    events: list[R9Event] = []
    for episode in sorted(episodes, key=lambda item: item.opened_at):
        if events:
            current = events[-1]
            if episode.opened_at - current.end <= gap and not _breaks_event(
                current.end,
                episode.opened_at,
                repairs,
                statuses,
            ):
                events[-1] = R9Event(
                    start=current.start,
                    end=max(current.end, episode.last_seen_at),
                    incident_ids=(*current.incident_ids, episode.incident_id),
                    station_id=episode.station_id or current.station_id,
                )
                continue
        events.append(
            R9Event(
                start=episode.opened_at,
                end=episode.last_seen_at,
                incident_ids=(episode.incident_id,),
                station_id=episode.station_id,
            ),
        )
    return events


# --- Шаги проверки ----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Days:
    start: date
    end: date
    window_from: date
    window_to: date


def _days(event: R9Event) -> _Days:
    start, end = event.start.date(), event.end.date()
    return _Days(
        start=start,
        end=end,
        window_from=start - timedelta(days=config.WINDOW_BEFORE_DAYS),
        window_to=end + timedelta(days=config.WINDOW_AFTER_DAYS),
    )


def repairs_in_window(inp: EventInput, now: datetime) -> list[RepairRecord]:
    """ПРС/КРС, начатые в окне проверки и не позже ``now``, по времени."""
    days = _days(inp.event)
    return sorted(
        (
            repair
            for repair in inp.repairs
            if is_counted_repair(repair)
            and repair.start <= now
            and days.window_from <= repair.start.date() <= days.window_to
        ),
        key=lambda repair: repair.start,
    )


def _stop_in_window(inp: EventInput, now: datetime) -> StatusRecord | None:
    days = _days(inp.event)
    for status in sorted(inp.statuses, key=lambda item: item.since):
        if status.is_work or status.since > now:
            continue
        if not days.window_from <= status.since.date() <= days.window_to:
            continue
        label = _norm(status.label).strip()
        if (
            label.startswith(config.STOP_REASON_PREFIXES)
            or work_code(label) in config.STOP_REASON_CODES
        ):
            return status
    return None


def _signal_in_long_idle(inp: EventInput, now: datetime) -> bool:
    start = inp.event.start
    if any(
        is_counted_repair(repair) and repair.covers(start) for repair in inp.repairs
    ):
        return True
    long_idle = timedelta(days=config.LONG_IDLE_DAYS)
    for status in inp.statuses:
        if status.is_work or not status.covers(start):
            continue
        # Открытый интервал в зеркале заканчивается в будущем — длительность
        # считается до «сейчас».
        ends = min(status.until, now) if status.until is not None else now
        if ends - status.since <= long_idle:
            continue
        if any(word in status.text() for word in config.LONG_IDLE_PATTERNS):
            return True
    return False


def _dynamogram_in_repair(dyn: Dynamogram, repairs: Sequence[RepairRecord]) -> bool:
    return any(
        is_counted_repair(repair) and repair.covers_day(dyn.meas_date)
        for repair in repairs
    )


def dynamogram_candidates(inp: EventInput, now: datetime) -> list[Dynamogram]:
    """Динамограммы с заключением в [начало − 7; конец + 45], не в ремонте."""
    days = _days(inp.event)
    lo = days.start - timedelta(days=config.DYN_BEFORE_DAYS)
    hi = days.end + timedelta(days=config.DYN_AFTER_DAYS)
    return sorted(
        (
            dyn
            for dyn in inp.dynamograms
            if dyn.conclusion.strip()
            and lo <= dyn.meas_date <= min(hi, now.date())
            and not _dynamogram_in_repair(dyn, inp.repairs)
        ),
        key=lambda dyn: dyn.meas_date,
    )


def pick_dynamogram(inp: EventInput, now: datetime) -> Dynamogram | None:
    """Самая ранняя в [начало; конец + 7]; нет — последняя до начала, если она
    не «норма»; иначе первая после начала; иначе последняя до начала."""
    days = _days(inp.event)
    candidates = dynamogram_candidates(inp, now)
    early_to = days.end + timedelta(days=config.DYN_EARLY_AFTER_END_DAYS)
    early = [dyn for dyn in candidates if days.start <= dyn.meas_date <= early_to]
    if early:
        return early[0]
    before = [dyn for dyn in candidates if dyn.meas_date < days.start]
    if before and before[-1].dyn_class != config.DYN_CLASS_NORMAL:
        return before[-1]
    after = [dyn for dyn in candidates if dyn.meas_date >= days.start]
    if after:
        return after[0]
    return before[-1] if before else None


def _median(values: Sequence[float]) -> float | None:
    return statistics.median(values) if values else None


def supply(inp: EventInput, now: datetime) -> Supply:
    """Медианы жидкости: 30 сут до начала, 14 сут после, последние 7 сут."""
    start = inp.event.start.date()
    liquid = [(m.at, m.liquid) for m in inp.measures if m.liquid is not None]
    before_from = start - timedelta(days=config.SUPPLY_BEFORE_DAYS)
    after_to = start + timedelta(days=config.SUPPLY_AFTER_DAYS)
    recent_from = now - timedelta(days=config.SUPPLY_RECENT_DAYS)
    return Supply(
        before=_median([v for at, v in liquid if before_from <= at.date() < start]),
        after=_median(
            [v for at, v in liquid if start <= at.date() <= after_to and at <= now],
        ),
        recent=_median([v for at, v in liquid if recent_from < at <= now]),
    )


def _after_repair(inp: EventInput, now: datetime) -> bool:
    start = inp.event.start.date()
    lo = start - timedelta(days=config.AFTER_REPAIR_BEFORE_DAYS)
    hi = start + timedelta(days=config.AFTER_REPAIR_AFTER_DAYS)
    return any(
        is_counted_repair(repair)
        and repair.end is not None
        and repair.end <= now
        and lo <= repair.end.date() <= hi
        for repair in inp.repairs
    )


def _normal_study(inp: EventInput, now: datetime) -> Dynamogram | None:
    days = _days(inp.event)
    hi = days.end + timedelta(days=config.DYN_EARLY_AFTER_END_DAYS)
    return next(
        (
            dyn
            for dyn in dynamogram_candidates(inp, now)
            if days.start <= dyn.meas_date <= hi
            and dyn.dyn_class == config.DYN_CLASS_NORMAL
        ),
        None,
    )


def _periodic(inp: EventInput) -> bool:
    return any(
        status.code in config.PERIODIC_STATUS_CODES and status.covers(inp.event.start)
        for status in inp.statuses
    )


def evaluate(  # noqa: C901, PLR0911, PLR0912 — шаги правила по порядку
    inp: EventInput,
    *,
    now: datetime,
) -> EventVerdict:
    """Итог события на момент ``now`` (местное время, наивное)."""
    window_repairs = repairs_in_window(inp, now)
    classes = [(repair, repair_class(repair)) for repair in window_repairs]

    # 1–2. Ремонт насосного класса или обрыв штанг в окне.
    for wanted, outcome in (
        (config.REPAIR_CLASS_PUMP, config.OUTCOME_CONFIRMED_REPAIR),
        (config.REPAIR_CLASS_ROD_BREAK, config.OUTCOME_REPAIR_ROD_BREAK),
    ):
        repair = next((r for r, cls in classes if cls == wanted), None)
        if repair is not None:
            return EventVerdict(outcome=outcome, repair=repair)

    # 3. Остановка ABAI с причиной отказа насоса.
    stop = _stop_in_window(inp, now)
    if stop is not None:
        return EventVerdict(outcome=config.OUTCOME_CONFIRMED_STOP, stop=stop)

    # 4. Сигнал во время длительного простоя или ремонта.
    if _signal_in_long_idle(inp, now):
        return EventVerdict(outcome=config.OUTCOME_UNASSESSABLE_IDLE)

    dynamogram = pick_dynamogram(inp, now)
    dyn_class = dynamogram.dyn_class if dynamogram is not None else None

    # 5. Утечка по выбранной динамограмме.
    if dyn_class == config.DYN_CLASS_LEAK:
        return EventVerdict(
            outcome=config.OUTCOME_CONFIRMED_STUDY,
            dynamogram=dynamogram,
        )

    # 6. Ремонт другого вида в окне.
    if classes:
        return EventVerdict(
            outcome=config.OUTCOME_REPAIR_OTHER,
            repair=classes[0][0],
        )

    # 7. Недозаполнение по выбранной динамограмме.
    if dyn_class == config.DYN_CLASS_UNDERFILL:
        return EventVerdict(
            outcome=config.OUTCOME_CONFIRMED_UNDERFILL,
            dynamogram=dynamogram,
        )

    # 8. Пуск после ремонта.
    if _after_repair(inp, now):
        return EventVerdict(outcome=config.OUTCOME_UNASSESSABLE_AFTER_REPAIR)

    # 9. Подача упала и не вернулась.
    flow = supply(inp, now)
    drop = flow.drop
    if drop is not None and drop >= config.SUPPLY_DROP_CONFIRM and not flow.recovered:
        return EventVerdict(
            outcome=config.OUTCOME_CONFIRMED_SUPPLY,
            dynamogram=dynamogram,
            supply=flow,
        )

    # 10. Норма по динамограмме в [начало; конец + 7].
    normal = _normal_study(inp, now)
    if normal is not None:
        return EventVerdict(outcome=config.OUTCOME_REFUTED_STUDY, dynamogram=normal)

    # 11. Периодическая эксплуатация.
    if _periodic(inp):
        return EventVerdict(outcome=config.OUTCOME_UNASSESSABLE_PERIODIC)

    # 12. Окно проверки ещё открыто.
    if now.date() <= _days(inp.event).window_to:
        return EventVerdict(
            outcome=config.OUTCOME_PENDING,
            dynamogram=dynamogram,
            supply=flow,
        )

    # 13–15. Окно истекло.
    if flow.before is None or flow.before < config.SUPPLY_MIN_BEFORE:
        return EventVerdict(outcome=config.OUTCOME_UNASSESSABLE_NO_GZU, supply=flow)
    if drop is not None and drop >= config.SUPPLY_DROP_WEAK:
        return EventVerdict(outcome=config.OUTCOME_FALSE_WEAK_DROP, supply=flow)
    return EventVerdict(outcome=config.OUTCOME_FALSE, supply=flow)
