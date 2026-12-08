"""Где подъёмник по GPS: ближайшая скважина и состояние."""

from __future__ import annotations

from datetime import datetime, timedelta

from apps.gps.services.locator import (
    LiftFix,
    LiftState,
    WellPoint,
    distance_m,
    lift_state,
    nearest_well,
)

NOW = datetime(2026, 12, 8, 16, 0)  # noqa: DTZ001
# Градус широты ≈ 111,2 км: 0,001° ≈ 111 м.
WELL_A = WellPoint(1, "DMB_0001", 47.7000, 54.1500)
WELL_B = WellPoint(2, "DMB_0002", 47.7010, 54.1500)  # ≈ 111 м севернее A


def _fix(lat: float, lon: float, *, speed: int | None = 0, age_min: int = 5) -> LiftFix:
    return LiftFix(
        time=NOW - timedelta(minutes=age_min),
        lat=lat,
        lon=lon,
        speed=speed,
        ignition=False,
    )


def test_distance_of_one_millidegree_of_latitude() -> None:
    assert round(distance_m(47.700, 54.15, 47.701, 54.15)) == 111


def test_nearest_well_inside_radius() -> None:
    near = nearest_well(_fix(47.7001, 54.1500), [WELL_A, WELL_B])

    assert near is not None
    assert near.well.id == 1
    assert round(near.distance_m) == 11


def test_no_well_farther_than_radius() -> None:
    assert nearest_well(_fix(47.7100, 54.1500), [WELL_A, WELL_B]) is None


def test_well_with_active_repair_wins_in_a_pad() -> None:
    # Подъёмник ближе к A, но ремонт идёт на B — кусты не различить по GPS.
    fix = _fix(47.70045, 54.1500)

    assert nearest_well(fix, [WELL_A, WELL_B]).well.id == 1  # type: ignore[union-attr]
    chosen = nearest_well(fix, [WELL_A, WELL_B], preferred_ids={2})
    assert chosen is not None
    assert chosen.well.id == 2


def test_preferred_well_outside_radius_is_ignored() -> None:
    far = WellPoint(3, "DMB_0003", 47.7500, 54.1500)

    chosen = nearest_well(_fix(47.7001, 54.15), [WELL_A, far], preferred_ids={3})

    assert chosen is not None
    assert chosen.well.id == 1


def test_states() -> None:
    near = nearest_well(_fix(47.7001, 54.15), [WELL_A])

    assert lift_state(_fix(47.7001, 54.15), now=NOW, near=near) is LiftState.ON_WELL
    assert lift_state(_fix(47.7001, 54.15), now=NOW, near=None) is LiftState.AWAY
    moving = _fix(47.7001, 54.15, speed=40)
    assert lift_state(moving, now=NOW, near=near) is LiftState.MOVING
    stale = _fix(47.7001, 54.15, age_min=7 * 60)
    assert lift_state(stale, now=NOW, near=near) is LiftState.STALE


def test_unknown_speed_counts_as_standing() -> None:
    near = nearest_well(_fix(47.7001, 54.15), [WELL_A])

    assert (
        lift_state(_fix(47.7001, 54.15, speed=None), now=NOW, near=near)
        is LiftState.ON_WELL
    )
