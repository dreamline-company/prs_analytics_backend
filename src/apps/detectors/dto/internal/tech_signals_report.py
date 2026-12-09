from datetime import date, datetime

from pydantic import BaseModel, Field


class TechSignalsRowDTO(BaseModel):
    """Строка отчёта «Сигналы для технолога»: 14 колонок образца и служебные поля."""

    kind: str = Field(description="evn — ЭВН (R2), shgn — ШГН (R9)")
    incident_id: int = Field(description="Эпизод, с которого начался сигнал")
    well_id: int
    oil_field: str | None = Field(default=None, description="Месторождение")
    well_name: str = Field(description="Скважина")
    group: str = Field(description="Группа")
    outcome: str | None = Field(
        default=None,
        description="Итог проверки события R9 (код), у ЭВН — пусто",
    )
    category: str | None = Field(default=None, description="Категория дебитности")
    plan_liquid: float | None = Field(
        default=None,
        description="Техрежим: жидкость, м³/сут",
    )
    plan_oil: float | None = Field(default=None, description="Техрежим: нефть, т/сут")
    plan_water_cut: float | None = Field(
        default=None,
        description="Техрежим: обводнённость, %",
    )
    signal_text: str = Field(description="Сигнал системы по данным СУ")
    confirmation: str = Field(description="Чем подтверждено")
    since: datetime = Field(description="С какого числа (начало сигнала)")
    days_without_repair: int = Field(description="Сут без ремонта")
    oil_loss: float | None = Field(default=None, description="Недобор нефти, т/сут")
    oil_loss_estimated: bool = Field(
        default=False,
        description="Недобор — оценка: замера ГЗУ после сигнала нет",
    )
    gzu: str = Field(description="ГЗУ до → после, м³/сут")
    abai_status: str = Field(description="Статус ABAI на конец дня")


class TechSignalsReportDTO(BaseModel):
    report_date: date
    ngdu_id: int = Field(description="НГДУ — org.id")
    abai_ngdu_id: int
    ngdu_name: str
    built_at: datetime | None = None
    config_version: str
    wells_count: int
    total_oil_loss: float = Field(description="Суммарный недобор нефти, т/сут")
    rows: list[TechSignalsRowDTO] = Field(default_factory=list)
    file_id: int | None = None
    file_name: str | None = None
    download_url: str | None = Field(default=None, description="Ссылка на xlsx")
    expires_at: datetime | None = None
    rebuilt: bool = Field(default=True, description="Собран в этом запросе")
