"""Соответствие СПО плану работ: нужна ли замена ГНО и было ли СПО."""

from __future__ import annotations

import pytest

from apps.repairs.services.spo_plan_check import (
    DEVIATION_MATCH,
    DEVIATION_MISMATCH,
    SpoLogActivity,
    plan_spo_works,
    spo_log_activity,
    spo_plan_verdict,
)

TRIP = SpoLogActivity(hours=6.0, max_weight_t=4.2, swing_t=3.0)
IDLE = SpoLogActivity(hours=0.1, max_weight_t=0.5, swing_t=0.1)


@pytest.mark.parametrize(
    "text",
    [
        "Смена насоса",
        "см НН-57(нов)",
        "Срыв пакера и замена НКТ",
        "↑ПО; Обрыв 34-штанги, замена 2 штанг, ↓ПО",
        "Перевод на ШГН",
        "Спуск подземного оборудования ШГН",
        "РПРС  смена насоса",
    ],
)
def test_plan_works_that_need_spo(text: str) -> None:
    assert plan_spo_works([text])


@pytest.mark.parametrize(
    "text",
    ["Изоляция водопритока цементажом", "Проведение ГИС. дополнительный прострел", ""],
)
def test_plan_works_without_spo(text: str) -> None:
    assert plan_spo_works([text]) == []


def test_plan_quotes_are_unique_and_limited() -> None:
    quotes = plan_spo_works(
        ["Смена насоса", "смена насоса", "замена НКТ", "↑ПО", "ГНО"],
    )

    assert len(quotes) == 3
    assert quotes[0] == "Смена насоса"


def _csv(rows: list[tuple[str, float]]) -> str:
    return "timestamp,datetime,hook_weight_t,h2s_mg_m3,ch4_percent\n" + "".join(
        f"0,{moment},{weight},,\n" for moment, weight in rows
    )


def test_activity_of_a_real_trip() -> None:
    rows = [(f"2026-11-02T{h:02d}:00:00", 0.5 + (h % 2) * 4) for h in range(8)]

    activity = spo_log_activity(_csv(rows))

    assert activity is not None
    assert activity.hours == pytest.approx(7)
    assert activity.max_weight_t == pytest.approx(4.5)
    assert activity.has_trip


def test_stray_points_with_wrong_dates_are_ignored() -> None:
    rows = [(f"2026-11-02T{h:02d}:00:00", 0.5 + (h % 2) * 4) for h in range(8)]
    rows += [("1970-01-01T00:00:00", 0.0), ("2041-01-01T00:00:00", 0.0)]

    activity = spo_log_activity(_csv(rows))

    assert activity is not None
    assert activity.hours == pytest.approx(7)


def test_short_flat_log_is_not_a_trip() -> None:
    rows = [("2026-11-02T10:00:00", 0.5), ("2026-11-02T10:05:00", 0.6)]

    activity = spo_log_activity(_csv(rows))

    assert activity is not None
    assert not activity.has_trip


def test_log_without_weight_has_no_activity() -> None:
    assert spo_log_activity("timestamp,datetime,hook_weight_t\n") is None


def test_no_plan_means_nothing_to_compare() -> None:
    result = spo_plan_verdict(plan_texts=[None, " "], spo_linked=True, activity=TRIP)

    assert result.deviation_pct is None
    assert "не найден" in result.verdict


def test_plan_without_gno_change_needs_no_check() -> None:
    result = spo_plan_verdict(
        plan_texts=["Изоляция водопритока цементажом"],
        spo_linked=True,
        activity=IDLE,
    )

    assert result.deviation_pct is None
    assert "не требуется" in result.verdict


def test_plan_with_gno_change_and_trip_matches() -> None:
    result = spo_plan_verdict(
        plan_texts=["Смена насоса"],
        spo_linked=True,
        activity=TRIP,
    )

    assert result.deviation_pct == DEVIATION_MATCH
    assert "соответствует плану" in result.verdict
    assert "Смена насоса" in result.verdict


def test_plan_with_gno_change_but_no_trip_mismatches() -> None:
    result = spo_plan_verdict(
        plan_texts=["Смена насоса"],
        spo_linked=True,
        activity=IDLE,
    )

    assert result.deviation_pct == DEVIATION_MISMATCH
    assert "не соответствует" in result.verdict


def test_missing_log_is_no_data_not_mismatch() -> None:
    plan = ["Смена насоса"]
    unlinked = spo_plan_verdict(plan_texts=plan, spo_linked=False, activity=None)
    no_weight = spo_plan_verdict(plan_texts=plan, spo_linked=True, activity=None)

    assert unlinked.deviation_pct is None
    assert no_weight.deviation_pct is None
