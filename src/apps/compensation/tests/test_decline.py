"""Потери при падении дебита: величина по замерам ЦИТС и гвард сбоя ГЗУ."""

from datetime import datetime, timedelta

import pytest

from apps.compensation.constants import (
    DECLINE_BASE_DAYS,
    DECLINE_BASE_MEASUREMENTS,
)
from apps.compensation.services.decline import (
    SOURCE_CITS,
    OilMeasurement,
    decline_value,
    gzu_failures,
)
from apps.compensation.services.losses import SOURCE_PLAN

SINCE = datetime(2026, 11, 22)  # noqa: DTZ001 — начало серии R10, местное


def _m(days: float, oil: float | None, liquid: float | None = 10.0) -> OilMeasurement:
    """Замер через ``days`` суток от начала серии (отрицательные — до неё)."""
    return OilMeasurement(SINCE + timedelta(days=days), oil, liquid)


def test_loss_is_median_before_minus_median_of_the_series() -> None:
    measurements = [
        _m(-9, 12.0),
        _m(-6, 10.0),
        _m(-3, 11.0),
        _m(0.5, 4.0),
        _m(1.5, 3.0),
        _m(2.5, 3.5),
    ]

    value, source = decline_value(measurements, SINCE, plan=20.0)

    assert value == pytest.approx(11.0 - 3.5)
    assert source == SOURCE_CITS


def test_base_ignores_stops_old_measurements_and_takes_the_latest_ones() -> None:
    measurements = [
        _m(-DECLINE_BASE_DAYS - 1, 100.0),  # глубже окна
        _m(-8, 0.0, liquid=0.0),  # стояла — не «в работе»
        _m(-7, None),  # нефти нет
        *(_m(-6 + i * 0.1, 10.0) for i in range(DECLINE_BASE_MEASUREMENTS)),
        _m(1, 2.0),
    ]

    value, _source = decline_value(measurements, SINCE, plan=None)

    assert value == pytest.approx(8.0)


def test_series_takes_last_measurements_and_zeros_count() -> None:
    measurements = [_m(-3, 10.0), _m(0.5, 9.0), _m(1, 0.0, 0.0), _m(2, 0.0, 0.0)]

    value, _source = decline_value(measurements, SINCE, plan=None)

    # Последние три замера серии: 9, 0, 0 → медиана 0.
    assert value == pytest.approx(10.0)


def test_duplicate_minute_is_one_measurement() -> None:
    measurements = [
        _m(-3, 10.0),
        _m(1, 2.0),
        OilMeasurement(SINCE + timedelta(days=1, seconds=20), 2.0, 10.0),
        _m(2, 8.0),
    ]

    value, _source = decline_value(measurements, SINCE, plan=None)

    assert value == pytest.approx(10.0 - 5.0)


def test_without_base_plan_is_used() -> None:
    value, source = decline_value([_m(1, 3.0)], SINCE, plan=12.38)

    assert value == pytest.approx(9.38)
    assert source == SOURCE_PLAN


def test_no_estimate_without_series_base_and_plan_or_without_drop() -> None:
    assert decline_value([_m(-2, 10.0)], SINCE, plan=12.0) == (None, None)
    assert decline_value([_m(1, 3.0)], SINCE, plan=None) == (None, None)
    assert decline_value([_m(-2, 3.0), _m(1, 3.05)], SINCE, plan=None) == (
        None,
        None,
    )


def test_three_wells_of_one_gzu_together_are_a_gzu_failure() -> None:
    episodes = {1: SINCE, 2: SINCE + timedelta(days=1), 3: SINCE + timedelta(days=2)}
    gzu = {1: 10, 2: 10, 3: 10}

    assert gzu_failures(episodes, gzu, {10: 11}) == {1, 2, 3}


def test_half_of_a_small_gzu_is_a_gzu_failure() -> None:
    episodes = {1: SINCE, 2: SINCE + timedelta(hours=12)}
    gzu = {1: 10, 2: 10, 3: 10}

    assert gzu_failures(episodes, gzu, {10: 3}) == {1, 2}
    assert gzu_failures(episodes, gzu, {10: 11}) == set()


def test_single_drop_far_apart_or_without_gzu_is_not_a_failure() -> None:
    episodes = {
        1: SINCE,
        2: SINCE + timedelta(days=5),
        3: SINCE + timedelta(days=10),
        4: SINCE,
        5: SINCE,
    }
    gzu = {1: 10, 2: 10, 3: 10, 4: None}

    assert gzu_failures(episodes, gzu, {10: 3}) == set()
