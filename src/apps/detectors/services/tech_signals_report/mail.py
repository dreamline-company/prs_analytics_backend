"""Письмо с отчётом «Сигналы для технолога» — чистая логика.

Письмо на НГДУ: получают общий список ведомостей и список этого НГДУ.
"""

from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from apps.detectors.dto.internal.tech_signals_report import TechSignalsReportDTO
from apps.detectors.services.r2_loss_report.rows import num
from apps.detectors.services.tech_signals_report.render import (
    attachment_name,
    kind_lines,
    ngdu_short,
)

_XLSX_MIME = ("application", "vnd.openxmlformats-officedocument.spreadsheetml.sheet")
_TOP_IN_BODY = 5


def recipients_for(
    abai_ngdu_id: int,
    *,
    default: list[str],
    by_ngdu: dict[int, list[str]],
) -> list[str]:
    """Общий список и список НГДУ, без дублей, порядок сохранён."""
    seen: dict[str, None] = {}
    for address in [*default, *by_ngdu.get(abai_ngdu_id, [])]:
        seen.setdefault(address, None)
    return list(seen)


def subject_for(report: TechSignalsReportDTO) -> str:
    code = ngdu_short(report.abai_ngdu_id, report.ngdu_name)
    return (
        f"Сигналы для технолога {code} на {report.report_date:%d.%m.%Y}: "
        f"{report.wells_count} скв., недобор {num(report.total_oil_loss)} т/сут"
    )


def body_for(report: TechSignalsReportDTO) -> str:
    lines = [
        f"Сигналы по скважинам {report.ngdu_name} на {report.report_date:%d.%m.%Y}.",
        "",
    ]
    if not report.rows:
        lines.append("Скважин с сигналом станции без ремонта на конец суток нет.")
    else:
        lines.append(
            f"Скважин в списке: {report.wells_count}, суммарный недобор нефти "
            f"{num(report.total_oil_loss)} т/сут.",
        )
        lines.extend(kind_lines(report.rows))
        lines.append("Наибольший недобор:")
        top = sorted(report.rows, key=lambda row: -(row.oil_loss or 0))
        lines.extend(
            f"  {row.well_name} — {num(row.oil_loss or 0)} т/сут, {row.group}"
            for row in top[:_TOP_IN_BODY]
        )
        lines.append("")
        lines.append("Подробности — во вложении.")
    lines.append("")
    lines.append(
        "Письмо сформировано автоматизированной системой диагностики по данным "
        "СДМО, ТМ, ABAI.",
    )
    return "\n".join(lines)


def build_message(
    report: TechSignalsReportDTO,
    *,
    payload: bytes,
    recipients: list[str],
    sender: str | None = None,
) -> EmailMessage:
    message = EmailMessage()
    message["Subject"] = subject_for(report)
    message["To"] = ", ".join(recipients)
    if sender:
        message["From"] = sender
    message["Date"] = formatdate(localtime=True)
    message["Message-ID"] = make_msgid(domain="prs-analytics")
    message.set_content(body_for(report), charset="utf-8")
    maintype, subtype = _XLSX_MIME
    message.add_attachment(
        payload,
        maintype=maintype,
        subtype=subtype,
        filename=attachment_name(report),
    )
    return message
