"""Где сейчас подъёмник бригады: ближайшая скважина по последней GPS-точке.

Подъёмник на скважине = бригада на скважине (``docs/integrations/argus_api.md``).
Сводки ПРС приходят с суточной задержкой, а точка подъёмника — в пределах
минут, поэтому по GPS бригаду видно на скважине раньше сводки.

Скважины одного куста стоят в 100–200 м друг от друга, а GPS подъёмника на
такой дистанции их не различает — поэтому при выборе скважины предпочтение у
тех, где по ABAI уже идёт ремонт.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable

EARTH_RADIUS_M = 6_371_000

# Подъёмник считается «у скважины», если стоит не дальше этого от её устья.
# Часть координат скважин в ABAI сбита примерно на 250 м (KLR_0172), поэтому
# радиус взят с запасом.
WELL_RADIUS_M = 300.0
# Быстрее — едет мимо или переезжает, а не работает.
STATIONARY_SPEED_KMH = 5
# Точка старше — позиции не верим: ночью и без связи трекеры молчат.
STALE_AFTER = timedelta(hours=6)


class LiftState(StrEnum):
    ON_WELL = "on_well"  # стоит у скважины
    MOVING = "moving"  # в пути
    AWAY = "away"  # стоит, но не у скважины (база, стоянка)
    STALE = "stale"  # давно не выходил на связь


@dataclass(frozen=True, slots=True)
class WellPoint:
    id: int
    name: str
    lat: float
    lon: float


@dataclass(frozen=True, slots=True)
class LiftFix:
    time: datetime
    lat: float
    lon: float
    speed: int | None
    ignition: bool | None


@dataclass(frozen=True, slots=True)
class NearbyWell:
    well: WellPoint
    distance_m: float


def distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Расстояние по дуге большого круга, метры (хаверсинус)."""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = phi2 - phi1
    d_lambda = math.radians(lon2 - lon1)
    a = (
        math.sin(d_phi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    )
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(a))


def nearest_well(
    fix: LiftFix,
    wells: Iterable[WellPoint],
    *,
    preferred_ids: Collection[int] = (),
    radius_m: float = WELL_RADIUS_M,
) -> NearbyWell | None:
    """Скважина у точки: ближайшая из тех, где идёт ремонт, иначе ближайшая из всех.

    Дальше ``radius_m`` скважины нет — ``None``.
    """
    in_radius = [
        NearbyWell(well, dist)
        for well in wells
        if (dist := distance_m(fix.lat, fix.lon, well.lat, well.lon)) <= radius_m
    ]
    if not in_radius:
        return None
    preferred = [item for item in in_radius if item.well.id in preferred_ids]
    return min(preferred or in_radius, key=lambda item: item.distance_m)


def lift_state(
    fix: LiftFix,
    *,
    now: datetime,
    near: NearbyWell | None,
) -> LiftState:
    if now - fix.time > STALE_AFTER:
        return LiftState.STALE
    if fix.speed is not None and fix.speed > STATIONARY_SPEED_KMH:
        return LiftState.MOVING
    return LiftState.ON_WELL if near is not None else LiftState.AWAY
