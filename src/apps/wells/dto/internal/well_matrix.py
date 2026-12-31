from datetime import datetime

from pydantic import BaseModel

from apps.org.dto.internal.brigade import BrigadeDangerDTO, BrigadeShortDTO
from apps.repairs.dto.internal.repair import RepairDTO

# Текущий статус скважины в матрице при незавершённом ремонте ABAI: код
# последней работы из событий КБРС за этот ремонт, а пока кодов нет — «ПРС».
# Без ремонта статуса нет.
WELL_STATUS_WORK = "Работа [{code}]"
WELL_STATUS_PRS = "ПРС"


class WellLegendDTO(BaseModel):
    repair: RepairDTO
    brigade: BrigadeShortDTO | None = None
    # Откуда бригада: «summary» — сводка ПРС, «gps» — подъёмник у скважины.
    brigade_source: str | None = None
    dangers: list[BrigadeDangerDTO] = []


class RegimeMissDTO(BaseModel):
    """Скважина после ремонта не вышла на техрежим: факт ниже плана."""

    repair_id: int
    ended_at: datetime
    plan: float | None = None
    current: float | None = None
    deviation_pct: float


class WellMatrixItemDTO(BaseModel):
    id: int
    name: str
    is_on_repair: bool
    repair_id: int | None = None
    is_frequent_repair: bool = False
    status: str | None = None
    legend: WellLegendDTO | None = None
    # Не вышла на техрежим после недавно завершённого ремонта — второй признак «Откл»
    regime_miss: RegimeMissDTO | None = None
