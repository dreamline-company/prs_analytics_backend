"""xlsx отчёта «Сигналы для технолога» в раскладке образца — без сторонних библиотек.

Лист «Сводка»: строка 1 — заголовок, 2 — итог, 3–4 — итог по виду насоса,
6–7 — шапка в две строки (над колонками техрежима общая ячейка «Техрежим»),
с 8-й — скважины. Автофильтр по шапке, закреплены шапка и две первые колонки.
Под таблицей — сноска с параметрами СУ и порогами.
"""

import io
import math
import re
import zipfile
from collections.abc import Sequence
from datetime import date, datetime
from xml.sax.saxutils import escape

from apps.detectors.dto.internal.tech_signals_report import (
    TechSignalsReportDTO,
    TechSignalsRowDTO,
)
from apps.detectors.load_imbalance.verification import config as r9
from apps.detectors.services.r2_loss_report import config as r2
from apps.detectors.services.r2_loss_report.render import column_letter
from apps.detectors.services.r2_loss_report.rows import num
from apps.detectors.services.tech_signals_report import config

_MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
_EXCEL_EPOCH = datetime(1899, 12, 30)  # noqa: DTZ001 — серийные даты Excel наивные
_SECONDS_PER_DAY = 86400

# Управляющие символы недопустимы в XML 1.0 (бывают в текстах ABAI).
_XML_ILLEGAL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")

_LINE_HEIGHT = 15.0
_FOOT_LINE_CHARS = 180
_NUMBER_COLUMNS = 14

# Индексы cellXfs из _STYLES.
(
    _S_TITLE,
    _S_BOLD,
    _S_TEXT,
    _S_HEADER,
    _S_CELL,
    _S_NUM1,
    _S_NUM0,
    _S_DATETIME,
    _S_DATE,
    _S_FOOT,
) = range(1, 11)

_CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">\
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>\
<Default Extension="xml" ContentType="application/xml"/>\
<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>\
<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>\
<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>\
</Types>"""  # noqa: E501

_ROOT_RELS = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="{_PKG_REL_NS}">\
<Relationship Id="rId1" Type="{_REL_NS}/officeDocument" Target="xl/workbook.xml"/>\
</Relationships>"""

_WORKBOOK_RELS = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="{_PKG_REL_NS}">\
<Relationship Id="rId1" Type="{_REL_NS}/worksheet" Target="worksheets/sheet1.xml"/>\
<Relationship Id="rId2" Type="{_REL_NS}/styles" Target="styles.xml"/>\
</Relationships>"""

_WRAP_TOP = '<alignment vertical="top" wrapText="1"/>'
_CENTER = '<alignment horizontal="center" vertical="center" wrapText="1"/>'
_CELL = 'borderId="1" xfId="0" applyFont="1" applyBorder="1" applyAlignment="1"'
_STYLES = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="{_MAIN_NS}">\
<numFmts count="3"><numFmt numFmtId="164" formatCode="0.0"/>\
<numFmt numFmtId="165" formatCode="dd\\.mm\\.yyyy\\ hh:mm"/>\
<numFmt numFmtId="166" formatCode="dd\\.mm\\.yyyy"/></numFmts>\
<fonts count="5">\
<font><sz val="10"/><name val="Arial"/><family val="2"/></font>\
<font><b/><sz val="14"/><name val="Arial"/><family val="2"/></font>\
<font><b/><sz val="10"/><name val="Arial"/><family val="2"/></font>\
<font><b/><sz val="10"/><color rgb="FFFFFFFF"/>\
<name val="Arial"/><family val="2"/></font>\
<font><sz val="8"/><color rgb="FF808080"/><name val="Arial"/><family val="2"/></font>\
</fonts>\
<fills count="3"><fill><patternFill patternType="none"/></fill>\
<fill><patternFill patternType="gray125"/></fill>\
<fill><patternFill patternType="solid"><fgColor rgb="FF1F4E79"/>\
<bgColor indexed="64"/></patternFill></fill></fills>\
<borders count="2"><border><left/><right/><top/><bottom/><diagonal/></border>\
<border><left/><right/><top/><bottom style="thin"><color rgb="FFBFBFBF"/></bottom>\
<diagonal/></border></borders>\
<cellStyleXfs count="1">\
<xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>\
<cellXfs count="11">\
<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>\
<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/>\
<xf numFmtId="0" fontId="2" fillId="0" borderId="0" xfId="0" applyFont="1"/>\
<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>\
<xf numFmtId="0" fontId="3" fillId="2" borderId="0" xfId="0" applyFont="1" \
applyFill="1" applyAlignment="1">{_CENTER}</xf>\
<xf numFmtId="0" fontId="0" fillId="0" {_CELL}>{_WRAP_TOP}</xf>\
<xf numFmtId="164" fontId="0" fillId="0" {_CELL} applyNumberFormat="1">{_WRAP_TOP}</xf>\
<xf numFmtId="1" fontId="0" fillId="0" {_CELL} applyNumberFormat="1">{_WRAP_TOP}</xf>\
<xf numFmtId="165" fontId="0" fillId="0" {_CELL} applyNumberFormat="1">{_WRAP_TOP}</xf>\
<xf numFmtId="166" fontId="0" fillId="0" {_CELL} applyNumberFormat="1">{_WRAP_TOP}</xf>\
<xf numFmtId="0" fontId="4" fillId="0" borderId="0" xfId="0" applyFont="1" \
applyAlignment="1">{_WRAP_TOP}</xf>\
</cellXfs>\
<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>\
</styleSheet>"""

type CellValue = str | float | int | date | datetime | None


def ngdu_short(abai_ngdu_id: int, name: str) -> str:
    return config.NGDU_SHORT.get(abai_ngdu_id, name)


def file_name(report: TechSignalsReportDTO) -> str:
    """Латиницей — ключ в S3."""
    code = config.NGDU_LATIN.get(report.abai_ngdu_id, str(report.abai_ngdu_id))
    return f"Signaly_dlya_tehnologa_{code}_{report.report_date:%Y-%m-%d}.xlsx"


def attachment_name(report: TechSignalsReportDTO) -> str:
    """Как у образца — для письма и скачивания."""
    code = ngdu_short(report.abai_ngdu_id, report.ngdu_name)
    return f"Сигналы_для_технолога_{code}_{report.report_date:%Y-%m-%d}.xlsx"


def title(report: TechSignalsReportDTO) -> str:
    return f"Сигналы по скважинам {report.ngdu_name} на {report.report_date:%d.%m.%Y}"


def summary_line(report: TechSignalsReportDTO) -> str:
    return (
        f"Скважин в списке: {report.wells_count}. "
        f"Суммарный недобор нефти: {num(report.total_oil_loss)} т/сут."
    )


def kind_lines(rows: Sequence[TechSignalsRowDTO]) -> list[str]:
    """«Электровинтовые насосы: обрыв штанг: 9 скв., недобор 13,8 т/сут»."""
    lines = []
    for kind in config.KIND_ORDER:
        part = [row for row in rows if row.kind == kind]
        if not part:
            continue
        loss = round(sum(row.oil_loss or 0 for row in part), 1)
        lines.append(
            f"{config.KIND_TITLES[kind]}: {len(part)} скв., недобор {num(loss)} т/сут",
        )
    return lines


def footnotes(rows: Sequence[TechSignalsRowDTO]) -> list[str]:
    """Параметры СУ и пороги по видам насосов, которые есть в файле."""
    values = {
        "after_minutes": r2.DRIVE_AFTER_MINUTES,
        "untypical": round(r2.UNTYPICAL_MOMENT_SHARE * 100),
        "end_hours": r2.END_WINDOW_HOURS,
        "producing": round(r2.PRODUCING_MOMENT_SHARE * 100),
        "after_repair": r2.AFTER_REPAIR_HOURS,
        "window": r9.WINDOW_AFTER_DAYS,
        "drop": round(r9.SUPPLY_DROP_CONFIRM * 100),
        "after": r9.SUPPLY_AFTER_DAYS,
        "before": r9.SUPPLY_BEFORE_DAYS,
        "gzu_before": config.GZU_BEFORE_DAYS,
        "gzu_recent": config.GZU_RECENT_DAYS,
    }
    kinds = [kind for kind in config.KIND_ORDER if any(r.kind == kind for r in rows)]
    lines = [config.FOOTNOTES[kind].format(**values) for kind in kinds]
    lines.append(config.COMMON_FOOTNOTE.format(**values))
    return lines


def row_values(row: TechSignalsRowDTO) -> list[tuple[CellValue, int]]:
    since_style = _S_DATETIME if row.kind == config.KIND_EVN else _S_DATE
    since: CellValue = row.since if row.kind == config.KIND_EVN else row.since.date()
    return [
        (row.oil_field, _S_CELL),
        (row.well_name, _S_CELL),
        (row.group, _S_CELL),
        (row.category, _S_CELL),
        (row.plan_liquid, _S_NUM1),
        (row.plan_oil, _S_NUM1),
        (row.plan_water_cut, _S_NUM0),
        (row.signal_text, _S_CELL),
        (row.confirmation, _S_CELL),
        (since, since_style),
        (row.days_without_repair, _S_NUM0),
        (row.oil_loss, _S_NUM1),
        (row.gzu, _S_CELL),
        (row.abai_status, _S_CELL),
    ]


def render_xlsx(report: TechSignalsReportDTO) -> io.BytesIO:
    last_col = column_letter(_NUMBER_COLUMNS - 1)
    sheet_rows = [
        _row_xml(1, [(title(report), _S_TITLE)], height=20.0),
        _row_xml(2, [(summary_line(report), _S_BOLD)]),
    ]
    for offset, line in enumerate(kind_lines(report.rows)):
        sheet_rows.append(_row_xml(3 + offset, [(line, _S_BOLD)]))

    top, sub = config.HEADER_ROW, config.HEADER_ROW + 1
    first_regime, last_regime = config.REGIME_COLUMNS
    top_cells: list[tuple[CellValue, int]] = []
    sub_cells: list[tuple[CellValue, int]] = []
    merges = []
    for number, header in enumerate(config.HEADERS, start=1):
        letter = column_letter(number - 1)
        if first_regime <= number <= last_regime:
            top_cells.append(
                (config.REGIME_HEADER if number == first_regime else None, _S_HEADER),
            )
            sub_cells.append((header, _S_HEADER))
        else:
            top_cells.append((header, _S_HEADER))
            sub_cells.append((None, _S_HEADER))
            merges.append(f"{letter}{top}:{letter}{sub}")
    merges.append(
        f"{column_letter(first_regime - 1)}{top}:{column_letter(last_regime - 1)}{top}",
    )
    sheet_rows.append(_row_xml(top, top_cells, height=_LINE_HEIGHT * 2))
    sheet_rows.append(_row_xml(sub, sub_cells, height=_LINE_HEIGHT * 2))

    number = config.FIRST_DATA_ROW
    for row in report.rows:
        cells = row_values(row)
        sheet_rows.append(_row_xml(number, cells, height=_estimate_height(cells)))
        number += 1
    last_data = max(number - 1, sub)

    number += 1
    for line in footnotes(report.rows):
        lines = max(1, math.ceil(len(line) / _FOOT_LINE_CHARS))
        sheet_rows.append(
            _row_xml(number, [(line, _S_FOOT)], height=lines * 11.0 + 4),
        )
        merges.append(f"A{number}:{last_col}{number}")
        number += 1

    filter_ref = f"A{sub}:{last_col}{last_data}"
    freeze = f"C{config.FIRST_DATA_ROW}"
    sheet = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        f'<worksheet xmlns="{_MAIN_NS}" xmlns:r="{_REL_NS}">'
        '<sheetPr><pageSetUpPr fitToPage="1"/></sheetPr>'
        '<sheetViews><sheetView workbookViewId="0">'
        f'<pane xSplit="2" ySplit="{sub}" topLeftCell="{freeze}" '
        'activePane="bottomRight" state="frozen"/>'
        f'<selection pane="bottomRight" activeCell="{freeze}" sqref="{freeze}"/>'
        "</sheetView></sheetViews>"
        f'<sheetFormatPr defaultRowHeight="{_LINE_HEIGHT}"/>'
        f"<cols>{_cols_xml()}</cols>"
        f"<sheetData>{''.join(sheet_rows)}</sheetData>"
        f'<autoFilter ref="{filter_ref}"/>'
        f'<mergeCells count="{len(merges)}">'
        + "".join(f'<mergeCell ref="{ref}"/>' for ref in merges)
        + "</mergeCells>"
        '<pageMargins left="0.5" right="0.5" top="0.6" bottom="0.6" '
        'header="0.3" footer="0.3"/>'
        '<pageSetup orientation="landscape" fitToWidth="1" fitToHeight="0"/>'
        "</worksheet>"
    )
    workbook = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        f'<workbook xmlns="{_MAIN_NS}" xmlns:r="{_REL_NS}">'
        f'<sheets><sheet name="{config.SHEET_NAME}" sheetId="1" r:id="rId1"/></sheets>'
        '<definedNames><definedName name="_xlnm._FilterDatabase" localSheetId="0" '
        f'hidden="1">{_absolute(filter_ref)}</definedName></definedNames>'
        "</workbook>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", _CONTENT_TYPES)
        archive.writestr("_rels/.rels", _ROOT_RELS)
        archive.writestr("xl/workbook.xml", workbook)
        archive.writestr("xl/_rels/workbook.xml.rels", _WORKBOOK_RELS)
        archive.writestr("xl/styles.xml", _STYLES)
        archive.writestr("xl/worksheets/sheet1.xml", sheet)
    buffer.seek(0)
    return buffer


def _absolute(ref: str) -> str:
    """«A7:N20» → «'Сводка'!$A$7:$N$20»."""
    start, end = ref.split(":")

    def cell(value: str) -> str:
        letters = value.rstrip("0123456789")
        return f"${letters}${value[len(letters) :]}"

    return f"'{config.SHEET_NAME}'!{cell(start)}:{cell(end)}"


def _cols_xml() -> str:
    return "".join(
        f'<col min="{i}" max="{i}" width="{width}" customWidth="1"/>'
        for i, width in enumerate(config.COLUMN_WIDTHS, start=1)
    )


def _row_xml(
    number: int,
    cells: Sequence[tuple[CellValue, int]],
    *,
    height: float = _LINE_HEIGHT,
) -> str:
    body = "".join(
        _cell_xml(f"{column_letter(i)}{number}", value, style)
        for i, (value, style) in enumerate(cells)
    )
    return f'<row r="{number}" ht="{height:.1f}" customHeight="1">{body}</row>'


def _cell_xml(ref: str, value: CellValue, style: int) -> str:
    if value is None:
        return f'<c r="{ref}" s="{style}"/>'
    if isinstance(value, datetime):
        serial = (value - _EXCEL_EPOCH).total_seconds() / _SECONDS_PER_DAY
        return f'<c r="{ref}" s="{style}"><v>{serial!r}</v></c>'
    if isinstance(value, date):
        days = (value - _EXCEL_EPOCH.date()).days
        return f'<c r="{ref}" s="{style}"><v>{days}</v></c>'
    if isinstance(value, bool):
        value = int(value)
    if isinstance(value, int | float):
        return f'<c r="{ref}" s="{style}"><v>{value!r}</v></c>'
    text = escape(_XML_ILLEGAL.sub("", str(value)))
    return (
        f'<c r="{ref}" s="{style}" t="inlineStr">'
        f'<is><t xml:space="preserve">{text}</t></is></c>'
    )


def _estimate_height(cells: Sequence[tuple[CellValue, int]]) -> float:
    """Высота строки под самый длинный перенос: Excel по открытию её не считает."""
    lines = 1
    for (value, _), width in zip(cells, config.COLUMN_WIDTHS, strict=False):
        if isinstance(value, str):
            lines = max(lines, math.ceil(len(value) / max(1, int(width))))
    return max(_LINE_HEIGHT, lines * 12.8 + 4)
