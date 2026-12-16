"""Тесты проверки событий R9 (load_imbalance.verification.rule)."""

# ruff: noqa: DTZ001 — метки эпизодов, статусов и замеров наивные, как в БД

from datetime import date, datetime, timedelta

from apps.detectors.load_imbalance.verification import config
from apps.detectors.load_imbalance.verification.rule import (
    Dynamogram,
    EpisodeSpan,
    EventInput,
    Measure,
    R9Event,
    RepairRecord,
    StatusRecord,
    dynamogram_class,
    evaluate,
    glue_events,
    pick_dynamogram,
    repair_class,
    supply,
    work_code,
)

START = datetime(2026, 11, 1)
# last_seen_at R9 — полночь после последних суток с тревогой (04.11).
END = datetime(2026, 11, 5)
EVENT = R9Event(start=START, end=END, incident_ids=(1,))
# Окно проверки ещё открыто (конец + 45 сут = 20.12).
NOW_OPEN = datetime(2026, 12, 8, 8)
# Окно истекло.
NOW_CLOSED = datetime(2027, 1, 10, 8)


def _repair(
    start: datetime,
    *,
    end: datetime | None = None,
    type_name: str = "",
    work_list: str = "",
    abai_type_id: int | None = config.REPAIR_TYPE_PRS,
) -> RepairRecord:
    return RepairRecord(
        start=start,
        end=end,
        work_list=work_list,
        type_name=type_name,
        abai_type_id=abai_type_id,
    )


def _measures(values: dict[date, float]) -> list[Measure]:
    return [
        Measure(
            at=datetime.combine(day, datetime.min.time()) + timedelta(hours=9),
            liquid=v,
        )
        for day, v in values.items()
    ]


def _flat(first: date, last: date, value: float) -> dict[date, float]:
    days = (last - first).days
    return {first + timedelta(days=i): value for i in range(days + 1)}


# --- классы -------------------------------------------------------------------


def test_work_code_latin_and_cyrillic() -> None:
    assert work_code("TP 4-1 Ревизия и смена насоса") == "4-1"
    assert work_code("ТР 4-12 Смена клапана") == "4-12"
    assert work_code("Устранение обрыва штанг") is None


def test_repair_class_order() -> None:
    assert (
        repair_class(_repair(START, abai_type_id=config.REPAIR_TYPE_KRS))
        == config.REPAIR_CLASS_KRS
    )
    assert (
        repair_class(_repair(START, work_list="Обрыв 34-й штанги"))
        == config.REPAIR_CLASS_ROD_BREAK
    )
    assert (
        repair_class(_repair(START, type_name="TP 4-2 Устранение"))
        == config.REPAIR_CLASS_ROD_BREAK
    )
    assert (
        repair_class(_repair(START, type_name="TP 4-5 Замена полированного штока"))
        == config.REPAIR_CLASS_POLISHED_ROD
    )
    # TP 4-5, но в работах — смена насоса: насосный класс.
    assert (
        repair_class(
            _repair(START, type_name="TP 4-5 Шток", work_list="заодно смена насоса"),
        )
        == config.REPAIR_CLASS_PUMP
    )
    assert (
        repair_class(_repair(START, type_name="TP 4-1 Ревизия и смена насоса"))
        == config.REPAIR_CLASS_PUMP
    )
    assert (
        repair_class(_repair(START, work_list="Негерметичность НКТ"))
        == config.REPAIR_CLASS_PUMP
    )
    assert (
        repair_class(_repair(START, type_name="TP 6-1 Промывка"))
        == config.REPAIR_CLASS_OTHER
    )


def test_dynamogram_class_by_text() -> None:
    assert dynamogram_class("утечка обоих клапанов") == config.DYN_CLASS_LEAK
    assert dynamogram_class("Выход плунжера из цилиндра") == config.DYN_CLASS_LEAK
    assert dynamogram_class("низкий уровень") == config.DYN_CLASS_UNDERFILL
    assert dynamogram_class("Влияние газа") == config.DYN_CLASS_UNDERFILL
    assert dynamogram_class("нормальная работа") == config.DYN_CLASS_NORMAL
    assert dynamogram_class("другое") == config.DYN_CLASS_OTHER
    # Утечка важнее нормы, если в тексте оба.
    assert (
        dynamogram_class("нормальная работа, утечка нагнет.") == config.DYN_CLASS_LEAK
    )


# --- события ------------------------------------------------------------------


def test_glue_events_by_gap_and_repair() -> None:
    episodes = [
        EpisodeSpan(1, datetime(2026, 10, 1), datetime(2026, 10, 3), station_id=7),
        # 10 сут после конца первого — склеивается.
        EpisodeSpan(2, datetime(2026, 10, 13), datetime(2026, 10, 15), station_id=7),
        # 20 сут — новое событие.
        EpisodeSpan(3, datetime(2026, 11, 4), datetime(2026, 11, 6), station_id=7),
    ]
    events = glue_events(episodes)
    assert [(e.start.date(), e.end.date(), e.incident_ids) for e in events] == [
        (date(2026, 10, 1), date(2026, 10, 15), (1, 2)),
        (date(2026, 11, 4), date(2026, 11, 6), (3,)),
    ]

    # Ремонт между эпизодами разрывает событие даже при малом разрыве.
    repaired = glue_events(
        episodes[:2],
        repairs=[_repair(datetime(2026, 10, 8), end=datetime(2026, 10, 10))],
    )
    assert len(repaired) == 2

    # Статус ПРС между ними — тоже.
    by_status = glue_events(
        episodes[:2],
        statuses=[
            StatusRecord(
                since=datetime(2026, 10, 7),
                until=datetime(2026, 10, 9),
                code="DWN",
                name="В простое",
                reason="ОПРС",
            ),
        ],
    )
    assert len(by_status) == 2


# --- шаги -----------------------------------------------------------------------


def test_step1_pump_repair_confirms() -> None:
    inp = EventInput(
        event=EVENT,
        repairs=[_repair(datetime(2026, 11, 20), type_name="TP 4-1 Смена насоса")],
    )
    assert evaluate(inp, now=NOW_OPEN).outcome == config.OUTCOME_CONFIRMED_REPAIR


def test_step2_rod_break_repair() -> None:
    inp = EventInput(
        event=EVENT,
        repairs=[_repair(datetime(2026, 11, 20), work_list="обрыв штанги")],
    )
    assert evaluate(inp, now=NOW_OPEN).outcome == config.OUTCOME_REPAIR_ROD_BREAK


def test_repair_after_now_or_outside_window_ignored() -> None:
    inp = EventInput(
        event=EVENT,
        repairs=[
            # Позже «сейчас» — ещё не было.
            _repair(datetime(2026, 12, 10), type_name="TP 4-1"),
            # Раньше окна (начало − 1 сут) и закрыт задолго до события.
            _repair(
                datetime(2026, 10, 1),
                end=datetime(2026, 10, 5),
                type_name="TP 4-1",
            ),
            # ТРС не считается.
            _repair(datetime(2026, 11, 10), type_name="TP 4-1", abai_type_id=2),
        ],
    )
    assert evaluate(inp, now=NOW_OPEN).outcome == config.OUTCOME_PENDING


def test_step3_stop_with_failure_reason() -> None:
    stop = StatusRecord(
        since=datetime(2026, 11, 24, 10),
        until=None,
        code="NINF",
        name="В простое",
        reason="Нет подачи",
    )
    verdict = evaluate(EventInput(event=EVENT, statuses=[stop]), now=NOW_OPEN)
    assert verdict.outcome == config.OUTCOME_CONFIRMED_STOP
    assert verdict.stop == stop


def test_step3_stop_by_exact_work_code() -> None:
    def stop(reason: str) -> StatusRecord:
        return StatusRecord(
            since=datetime(2026, 11, 24),
            until=None,
            code="DWN",
            name="В простое",
            reason=reason,
        )

    confirmed = EventInput(event=EVENT, statuses=[stop("TP 4-11 Смена клапана")])
    assert evaluate(confirmed, now=NOW_OPEN).outcome == config.OUTCOME_CONFIRMED_STOP
    # TP 4-13 в списке инструкции нет — не подтверждение.
    other = EventInput(event=EVENT, statuses=[stop("TP 4-13 Прочее")])
    assert evaluate(other, now=NOW_OPEN).outcome == config.OUTCOME_PENDING


def test_step3_other_reason_does_not_confirm() -> None:
    stop = StatusRecord(
        since=datetime(2026, 11, 24),
        until=None,
        code="DWN",
        name="Бездействие",
        reason="Высокая обводненность",
    )
    verdict = evaluate(EventInput(event=EVENT, statuses=[stop]), now=NOW_OPEN)
    assert verdict.outcome == config.OUTCOME_PENDING


def test_step4_signal_during_long_idle() -> None:
    idle = StatusRecord(
        since=datetime(2026, 10, 20),
        until=datetime(2026, 11, 3),
        code="DWN",
        name="В простое",
        reason="ГТМ",
    )
    verdict = evaluate(EventInput(event=EVENT, statuses=[idle]), now=NOW_OPEN)
    assert verdict.outcome == config.OUTCOME_UNASSESSABLE_IDLE


def test_step4_open_short_idle_is_not_long() -> None:
    # Открытый интервал хранится с концом в будущем; простой начался за сутки
    # до «сейчас» — это не длительный простой.
    now = datetime(2026, 11, 2, 12)
    idle = StatusRecord(
        since=datetime(2026, 10, 31, 12),
        until=datetime(2100, 1, 1),
        code="DWN",
        name="В простое",
        reason="ОПРС",
    )
    verdict = evaluate(EventInput(event=EVENT, statuses=[idle]), now=now)
    assert verdict.outcome != config.OUTCOME_UNASSESSABLE_IDLE


def test_step5_leak_before_other_repair() -> None:
    inp = EventInput(
        event=EVENT,
        dynamograms=[Dynamogram(date(2026, 11, 2), "утечка нагнет.", h_din=120)],
        repairs=[_repair(datetime(2026, 11, 20), type_name="TP 6-1 Промывка")],
    )
    verdict = evaluate(inp, now=NOW_OPEN)
    assert verdict.outcome == config.OUTCOME_CONFIRMED_STUDY
    assert verdict.dynamogram is not None
    assert verdict.dynamogram.h_din == 120


def test_step6_other_repair_before_underfill() -> None:
    inp = EventInput(
        event=EVENT,
        dynamograms=[Dynamogram(date(2026, 11, 2), "низкий уровень")],
        repairs=[_repair(datetime(2026, 11, 20), type_name="TP 6-1 Промывка")],
    )
    assert evaluate(inp, now=NOW_OPEN).outcome == config.OUTCOME_REPAIR_OTHER


def test_step7_underfill() -> None:
    inp = EventInput(
        event=EVENT,
        dynamograms=[Dynamogram(date(2026, 11, 2), "недозаполнение")],
    )
    assert evaluate(inp, now=NOW_OPEN).outcome == config.OUTCOME_CONFIRMED_UNDERFILL


def test_step8_start_after_repair() -> None:
    inp = EventInput(
        event=EVENT,
        repairs=[
            _repair(
                datetime(2026, 10, 25),
                end=datetime(2026, 10, 29),
                type_name="TP 6-1 Промывка",
            ),
        ],
    )
    assert (
        evaluate(inp, now=NOW_OPEN).outcome == config.OUTCOME_UNASSESSABLE_AFTER_REPAIR
    )


def test_step9_supply_drop_not_recovered() -> None:
    values = _flat(date(2026, 10, 2), date(2026, 10, 31), 20.0)
    values |= _flat(date(2026, 11, 1), date(2026, 12, 8), 10.0)
    inp = EventInput(event=EVENT, measures=_measures(values))
    verdict = evaluate(inp, now=NOW_OPEN)
    assert verdict.outcome == config.OUTCOME_CONFIRMED_SUPPLY
    assert verdict.supply is not None
    assert verdict.supply.drop == 0.5


def test_step9_supply_recovered_is_not_confirmation() -> None:
    values = _flat(date(2026, 10, 2), date(2026, 10, 31), 20.0)
    values |= _flat(date(2026, 11, 1), date(2026, 11, 15), 10.0)
    values |= _flat(date(2026, 12, 2), date(2026, 12, 8), 19.0)
    inp = EventInput(event=EVENT, measures=_measures(values))
    assert evaluate(inp, now=NOW_OPEN).outcome == config.OUTCOME_PENDING


def test_step10_normal_study_refutes() -> None:
    inp = EventInput(
        event=EVENT,
        dynamograms=[Dynamogram(date(2026, 11, 8), "нормальная работа")],
    )
    verdict = evaluate(inp, now=NOW_OPEN)
    assert verdict.outcome == config.OUTCOME_REFUTED_STUDY


def test_step11_periodic() -> None:
    periodic = StatusRecord(
        since=datetime(2026, 9, 1),
        until=None,
        code="PEXP",
        name="Периодическая эксплуатация",
    )
    verdict = evaluate(EventInput(event=EVENT, statuses=[periodic]), now=NOW_OPEN)
    assert verdict.outcome == config.OUTCOME_UNASSESSABLE_PERIODIC


def test_steps_13_to_15_after_window() -> None:
    assert (
        evaluate(EventInput(event=EVENT), now=NOW_CLOSED).outcome
        == config.OUTCOME_UNASSESSABLE_NO_GZU
    )
    weak = _flat(date(2026, 10, 2), date(2026, 10, 31), 20.0)
    weak |= _flat(date(2026, 11, 1), date(2026, 11, 15), 17.0)
    weak_inp = EventInput(event=EVENT, measures=_measures(weak))
    assert evaluate(weak_inp, now=NOW_CLOSED).outcome == config.OUTCOME_FALSE_WEAK_DROP
    flat = _flat(date(2026, 10, 2), date(2026, 11, 15), 20.0)
    flat_inp = EventInput(event=EVENT, measures=_measures(flat))
    assert evaluate(flat_inp, now=NOW_CLOSED).outcome == config.OUTCOME_FALSE


# --- выбор динамограммы -----------------------------------------------------------


def test_pick_earliest_in_early_window() -> None:
    inp = EventInput(
        event=EVENT,
        dynamograms=[
            Dynamogram(date(2026, 10, 28), "утечка нагнет."),
            Dynamogram(date(2026, 11, 3), "нормальная работа"),
            Dynamogram(date(2026, 11, 9), "утечка обоих клапанов"),
        ],
    )
    picked = pick_dynamogram(inp, NOW_OPEN)
    assert picked is not None
    assert picked.meas_date == date(2026, 11, 3)


def test_pick_last_before_if_not_normal() -> None:
    inp = EventInput(
        event=EVENT,
        dynamograms=[
            Dynamogram(date(2026, 10, 28), "утечка нагнет."),
            Dynamogram(date(2026, 11, 30), "нормальная работа"),
        ],
    )
    picked = pick_dynamogram(inp, NOW_OPEN)
    assert picked is not None
    assert picked.meas_date == date(2026, 10, 28)


def test_pick_first_after_when_before_is_normal() -> None:
    inp = EventInput(
        event=EVENT,
        dynamograms=[
            Dynamogram(date(2026, 10, 28), "нормальная работа"),
            Dynamogram(date(2026, 11, 30), "недозаполнение"),
        ],
    )
    picked = pick_dynamogram(inp, NOW_OPEN)
    assert picked is not None
    assert picked.meas_date == date(2026, 11, 30)


def test_pick_skips_dynamogram_taken_in_repair_and_future() -> None:
    inp = EventInput(
        event=EVENT,
        dynamograms=[
            Dynamogram(date(2026, 11, 3), "утечка нагнет."),
            Dynamogram(date(2026, 12, 9), "утечка нагнет."),
        ],
        repairs=[
            _repair(
                datetime(2026, 11, 2),
                end=datetime(2026, 11, 4),
                type_name="TP 6-1",
            ),
        ],
    )
    assert pick_dynamogram(inp, NOW_OPEN) is None


def test_supply_recent_window_is_last_seven_days() -> None:
    values = _flat(date(2026, 10, 2), date(2026, 10, 31), 20.0)
    values |= _flat(date(2026, 11, 1), date(2026, 11, 14), 10.0)
    flow = supply(EventInput(event=EVENT, measures=_measures(values)), NOW_OPEN)
    assert flow.before == 20.0
    assert flow.after == 10.0
    # Последний замер 14.11, а «сейчас» 08.12 — свежих нет.
    assert flow.recent is None
