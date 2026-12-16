"""Отчёт «Сигналы для технолога» (R2, R9)

Revision ID: 8b1f4e2c7a90
Revises: c311ccdd9f75
Create Date: 2026-12-09 18:00:00.000000

detectors_tech_signals_report — суточный отчёт по НГДУ: скважины с сигналом
R2 (ЭВН) или R9 (ШГН) без ремонта, чем сигнал подтверждён и недобор нефти;
xlsx в S3, судьба письма в mail_*. Ключ — (report_date, ngdu_id).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "8b1f4e2c7a90"
down_revision: str | None = "c311ccdd9f75"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "detectors_tech_signals_report",
        sa.Column("report_date", sa.Date(), nullable=False),
        sa.Column("ngdu_id", sa.BigInteger(), nullable=False),
        sa.Column("abai_ngdu_id", sa.BigInteger(), nullable=False),
        sa.Column("ngdu_name", sa.String(length=255), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("file_id", sa.BigInteger(), nullable=True),
        sa.Column("wells_count", sa.Integer(), nullable=False),
        sa.Column("total_oil_loss", sa.Float(), nullable=False),
        sa.Column("content", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("built_at", sa.DateTime(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("config_version", sa.String(length=20), nullable=False),
        sa.Column("mail_status", sa.String(length=20), nullable=True),
        sa.Column(
            "mail_recipients",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column("mail_sent_at", sa.DateTime(), nullable=True),
        sa.Column("mail_error", sa.Text(), nullable=True),
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["file_id"],
            ["files_file.id"],
            name=op.f("fk_detectors_tech_signals_report_file_id_files_file"),
        ),
        sa.ForeignKeyConstraint(
            ["ngdu_id"],
            ["org.id"],
            name=op.f("fk_detectors_tech_signals_report_ngdu_id_org"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_detectors_tech_signals_report")),
        sa.UniqueConstraint(
            "report_date",
            "ngdu_id",
            name="uq_detectors_tech_signals_report_date_ngdu",
        ),
    )
    op.create_index(
        op.f("ix_detectors_tech_signals_report_id"),
        "detectors_tech_signals_report",
        ["id"],
        unique=False,
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(
        op.f("ix_detectors_tech_signals_report_id"),
        table_name="detectors_tech_signals_report",
    )
    op.drop_table("detectors_tech_signals_report")
