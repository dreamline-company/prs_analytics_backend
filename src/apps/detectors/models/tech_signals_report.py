"""Суточный отчёт «Сигналы для технолога»: скважины с сигналом R2 (ЭВН) или R9
(ШГН) без ремонта, чем сигнал подтверждён и недобор нефти.

Сохраняемый артефакт, как «Обрыв штанг»: строки собираются один раз, xlsx
лежит в S3, повторный запрос отдаёт готовое. Отчёт — на дату и НГДУ (свой
файл на НГДУ); письмо с ним тоже одно на дату и НГДУ — его судьба хранится
здесь же, чтобы утренний таск не слал отчёт повторно.
"""

from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from shared.database.sql.models import AppBaseModel, IntPkMixin, TimedMixinModel

TECH_SIGNALS_STATUS_COMPLETED = "completed"
TECH_SIGNALS_STATUS_FAILED = "failed"

TECH_SIGNALS_MAIL_STATUS_SENT = "sent"
TECH_SIGNALS_MAIL_STATUS_FAILED = "failed"


class DetectorTechSignalsReport(AppBaseModel, IntPkMixin, TimedMixinModel):
    __tablename__ = "detectors_tech_signals_report"
    __table_args__ = (
        UniqueConstraint(
            "report_date",
            "ngdu_id",
            name="uq_detectors_tech_signals_report_date_ngdu",
        ),
    )

    report_date: Mapped[date] = mapped_column(Date, nullable=False)
    # НГДУ — локальный org.id (как в /org/v1/ngdu); abai id — для имени файла
    # и списков рассылки по НГДУ.
    ngdu_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("org.id"),
        nullable=False,
    )
    abai_ngdu_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    ngdu_name: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    # Готовый xlsx в едином бакете приложения; NULL у неудачной сборки.
    file_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("files_file.id"),
        nullable=True,
    )
    wells_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_oil_loss: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    # Строки отчёта (TechSignalsRowDTO) — для API и разбора без S3.
    content: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    built_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    config_version: Mapped[str] = mapped_column(String(20), nullable=False)

    # Рассылка: одно письмо на дату и НГДУ.
    mail_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    mail_recipients: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    mail_sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    mail_error: Mapped[str | None] = mapped_column(Text, nullable=True)
