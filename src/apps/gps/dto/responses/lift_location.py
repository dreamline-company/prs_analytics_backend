from datetime import datetime

from pydantic import BaseModel

from apps.gps.services.locator import LiftState
from shared.dto.api import AppResponse


class LiftWellDTO(BaseModel):
    id: int
    name: str
    distance_m: int


class LiftLocationDTO(BaseModel):
    """Подъёмник бригады: где он по последней GPS-точке."""

    brigade_number: int
    plate: str
    unit_name: str
    state: LiftState
    last_at: datetime
    lat: float
    lon: float
    speed: int | None
    ignition: bool | None
    # Скважина в радиусе от подъёмника; ``None`` — рядом скважин нет.
    well: LiftWellDTO | None


LiftLocationsResponseDTO = AppResponse[list[LiftLocationDTO]]
