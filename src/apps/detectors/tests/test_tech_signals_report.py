"""Отчёт «Сигналы для технолога»: строки ЭВН и ШГН, отбор, xlsx, письмо."""

# ruff: noqa: DTZ001 — метки эпизодов, статусов и замеров наивные, как в БД

import asyncio
import re
import zipfile
from datetime import date, datetime
from types import SimpleNamespace

import pytest

from apps.detectors.dto.internal.tech_signals_report import (
    TechSignalsReportDTO,
    TechSignalsRowDTO,
)
from apps.detectors.load_imbalance.verification import config as r9
from apps.detectors.load_imbalance.verification.rule import (
    Dynamogram,
    EventVerdict,
    R9Event,
    RepairRecord,
    StatusRecord,
)
from apps.detectors.services.r2_loss_report.rows import (
    AbaiStatus,
    DriveFacts,
    Measure,
    WellFacts,
)
from apps.detectors.services.tech_signals_report import builder as module
from apps.detectors.services.tech_signals_report import config
from apps.detectors.services.tech_signals_report.errors import (
    TechSignalsReportNgduNotFoundError,
)
from apps.detectors.services.tech_signals_report.mail import (
    build_message,
    recipients_for,
    subject_for,
)
from apps.detectors.services.tech_signals_report.render import (
    attachment_name,
    file_name,
    footnotes,
    render_xlsx,
)
from apps.detectors.services.tech_signals_report.rows import (
    ShgnFacts,
    category,
    evn_row,
    gzu_after,
    include_shgn,
    shgn_row,
    sort_rows,
    status_text,
    total_oil_loss,
)
from apps.detectors.services.tech_signals_report.shgn import (
    ShgnCollector,
    reverse_moment_max,
)
from apps.detectors.tasks.tech_signals_report import (
    tech_signals_report as task_module,
)
from apps.detectors.use_cases import get_tech_signals_report as use_case_module

REPORT_DATE = date(2026, 12, 8)
DAY_END = datetime(2026, 12, 9)

WORKING = AbaiStatus(
    code="WRK",
    name="В работе",
    reason=None,
    since=datetime(2026, 9, 1),
)
NO_FEED = AbaiStatus(
    code="NINF",
    name="В простое",
    reason="Нет подачи",
    since=datetime(2026, 12, 4, 15),
)


def evn_facts(**kwargs: object) -> WellFacts:
    values = {
        "incident_id": 11,
        "well_id": 1,
        "well_name": "VMB_0613",
        "signal_at": datetime(2026, 12, 4, 7, 15),
        "plan_oil": 1.76,
        "plan_liquid": 20.0,
        "plan_water_cut": 90.0,
        "in_gzu_data": True,
        "status": NO_FEED,
        "drive": DriveFacts(
            base_moment=144.0,
            moment_after=22.0,
            rpm_after=120.0,
            stopped_at=datetime(2026, 12, 4, 15, 20),
        ),
    }
    return WellFacts(**(values | kwargs))


# --- общее -----------------------------------------------------------------------


def test_category_by_field_bounds() -> None:
    assert category("VMB_0613", 1.76) == config.CATEGORY_LOW
    # Границы как в «Обрыв штанг»: 2 — уже средне, 4 — уже высоко.
    assert category("VMB_0613", 2.0) == config.CATEGORY_MID
    assert category("VMB_0613", 4.0) == config.CATEGORY_HIGH
    assert category("VMB_0605", 7.97) == config.CATEGORY_HIGH
    # UZK: 1 и 2,5.
    assert category("UZK_0278", 2.71) == config.CATEGORY_HIGH
    assert category("UZK_0154", 1.45) == config.CATEGORY_MID
    assert category("UZK_0152", None) is None


def test_gzu_after_ignores_measures_older_than_seven_days() -> None:
    # VMB_2907: стоит с 04.09, замеры после сигнала только в начале сентября —
    # это не «после», иначе недобор выходит 0.
    signal = datetime(2026, 9, 1, 10)
    points = [(datetime(2026, 9, 2, 9), 23.1), (datetime(2026, 9, 3, 9), 23.0)]
    assert gzu_after(points, signal, day_end=DAY_END) is None
    fresh = [*points, (datetime(2026, 12, 7, 9), 4.0)]
    assert gzu_after(fresh, signal, day_end=DAY_END) == 4.0


def test_status_text() -> None:
    assert status_text(WORKING) == "В работе"
    assert status_text(NO_FEED) == "В простое: Нет подачи с 04.12 15:00"
    assert status_text(None) == "нет статуса"


# --- ЭВН ---------------------------------------------------------------------------


def test_evn_row_texts() -> None:
    facts = evn_facts(
        measures_before=[
            Measure(at=datetime(2026, 11, 20, 9), liquid=23.3, oil=1.9),
            Measure(at=datetime(2026, 11, 25, 9), liquid=23.3, oil=1.9),
        ],
    )
    row = evn_row(facts, report_date=REPORT_DATE, day_end=DAY_END, oil_field="В.М.")
    assert row.kind == config.KIND_EVN
    assert row.group == config.EVN_GROUP_ROD_BREAK
    assert row.signal_text == (
        "Момент на полированном штоке (ROD TORQUE, 19-91, регистр 1991) упал до "
        "15 % от обычного при 120 об/мин, вхолостую 8 ч"
    )
    assert row.confirmation == "остановлена, в ABAI «Нет подачи»"
    assert row.gzu == "23,3 → нет замера"
    assert row.days_without_repair == 4
    assert row.oil_loss == 1.8
    assert row.abai_status == "В простое: Нет подачи с 04.12 15:00"
    assert row.since == datetime(2026, 12, 4, 7, 15)


def test_evn_group_untypical_and_no_data() -> None:
    untypical = evn_facts(
        drive=DriveFacts(base_moment=61.0, moment_after=30.0, rpm_after=260.0),
    )
    row = evn_row(untypical, report_date=REPORT_DATE, day_end=DAY_END, oil_field=None)
    assert row.group == config.EVN_GROUP_UNTYPICAL

    silent = evn_facts(drive=DriveFacts())
    row = evn_row(silent, report_date=REPORT_DATE, day_end=DAY_END, oil_field=None)
    assert row.group == config.EVN_GROUP_NO_DATA
    assert row.signal_text.startswith("Нет данных станции")


def test_evn_confirmation_by_gzu_and_without() -> None:
    quick_stop = DriveFacts(
        base_moment=100.0,
        moment_after=4.0,
        rpm_after=190.0,
        stopped_at=datetime(2026, 12, 4, 7, 20),
    )
    with_after = evn_facts(
        status=WORKING,
        drive=quick_stop,
        measures_after=[Measure(at=datetime(2026, 12, 7, 9), liquid=98.6, oil=8.0)],
    )
    row = evn_row(with_after, report_date=REPORT_DATE, day_end=DAY_END, oil_field=None)
    # VMB_0605 у валидатора: «замера после нет», хотя он есть.
    assert row.confirmation == "ГЗУ после сигнала 98,6 м3/сут, до сигнала замеров нет"
    assert row.signal_text.endswith(", сразу остановлен")
    assert row.gzu == "нет замера → 98,6"

    nothing = evn_facts(status=WORKING)
    row = evn_row(nothing, report_date=REPORT_DATE, day_end=DAY_END, oil_field=None)
    assert row.confirmation == "пока нет: ремонта и замера ГЗУ после сигнала нет"


# --- ШГН ---------------------------------------------------------------------------


EVENT = R9Event(
    start=datetime(2026, 11, 20),
    end=datetime(2026, 12, 7),
    incident_ids=(21, 22),
    station_id=5,
)


def shgn_facts(outcome: str, **kwargs: object) -> ShgnFacts:
    values = {
        "well_id": 2,
        "well_name": "UZK_0278",
        "event": EVENT,
        "verdict": EventVerdict(outcome=outcome),
        "liquid": [
            *[(datetime(2026, 11, d, 9), 11.8) for d in range(1, 19)],
            *[(datetime(2026, 12, d, 9), 3.7) for d in range(3, 9)],
        ],
        "status": WORKING,
        "plan_oil": 2.71,
        "plan_liquid": 4.0,
        "plan_water_cut": 17.0,
        "reverse_moment_max": 44.2,
    }
    return ShgnFacts(**(values | kwargs))


def test_shgn_row_leak_study() -> None:
    leak = Dynamogram(date(2026, 11, 21), "утечка обоих клапанов", h_din=30.0)
    facts = shgn_facts(
        r9.OUTCOME_CONFIRMED_STUDY,
        verdict=EventVerdict(outcome=r9.OUTCOME_CONFIRMED_STUDY, dynamogram=leak),
        dynamograms=[
            Dynamogram(date(2026, 11, 10), "нормальная работа"),
            leak,
            Dynamogram(date(2026, 11, 30), "нормальная работа", h_din=40.0),
        ],
    )
    row = shgn_row(facts, report_date=REPORT_DATE, day_end=DAY_END, oil_field="ЮЗК")
    assert row.group == "Неисправность насоса по динамограмме"
    assert row.signal_text == (
        "Перекос нагрузки по ходу: обратный момент на редукторе 44 % от максимального"
    )
    # Подтверждает та динамограмма, что дала итог, а не последняя.
    assert row.confirmation == "динамограмма 21.11: утечка обоих клапанов, Ндин 30 м"
    assert row.gzu == "11,8 → 3,7"
    # (11,8 − 3,7) × 2,71 / 4.
    assert row.oil_loss == 5.49
    assert row.oil_loss_estimated is False
    assert row.days_without_repair == 18


def test_shgn_confirmation_stop_and_before_signal() -> None:
    stop = StatusRecord(
        since=datetime(2026, 11, 24, 8),
        until=None,
        code="NINF",
        name="В простое",
        reason="Нет подачи",
    )
    facts = shgn_facts(
        r9.OUTCOME_CONFIRMED_STOP,
        verdict=EventVerdict(outcome=r9.OUTCOME_CONFIRMED_STOP, stop=stop),
    )
    row = shgn_row(facts, report_date=REPORT_DATE, day_end=DAY_END, oil_field=None)
    assert row.confirmation == (
        "остановлена 24.11, в ABAI «Нет подачи», ремонт не оформлен"
    )

    before = shgn_facts(
        r9.OUTCOME_PENDING,
        dynamograms=[Dynamogram(date(2026, 11, 13), "утечка нагнет.")],
    )
    row = shgn_row(before, report_date=REPORT_DATE, day_end=DAY_END, oil_field=None)
    assert row.confirmation == (
        "после сигнала динамограммы нет; последняя 13.11 (до сигнала): утечка нагнет."
    )
    none = shgn_facts(r9.OUTCOME_PENDING)
    row = shgn_row(none, report_date=REPORT_DATE, day_end=DAY_END, oil_field=None)
    assert row.confirmation == "динамограммы нет"


def test_shgn_confirmation_by_study_before_signal() -> None:
    # Утечка до начала события, после него — норма: подтверждает утечка.
    leak = Dynamogram(date(2026, 11, 13), "утечка нагнет.")
    facts = shgn_facts(
        r9.OUTCOME_CONFIRMED_STUDY,
        verdict=EventVerdict(outcome=r9.OUTCOME_CONFIRMED_STUDY, dynamogram=leak),
        dynamograms=[leak, Dynamogram(date(2026, 12, 1), "нормальная работа")],
    )
    row = shgn_row(facts, report_date=REPORT_DATE, day_end=DAY_END, oil_field=None)
    assert row.confirmation == "динамограмма 13.11 (до сигнала): утечка нагнет."


def test_shgn_loss_estimated_without_recent_measure() -> None:
    facts = shgn_facts(
        r9.OUTCOME_PENDING,
        liquid=[(datetime(2026, 11, d, 9), 22.0) for d in range(1, 19)],
        plan_oil=9.58,
        plan_liquid=21.0,
        reverse_moment_max=None,
    )
    row = shgn_row(facts, report_date=REPORT_DATE, day_end=DAY_END, oil_field=None)
    assert row.gzu == "22 → нет замера"
    assert row.oil_loss == round(22.0 * 9.58 / 21.0, 2)
    assert row.oil_loss_estimated is True
    assert row.signal_text.endswith("(записей станции за период сигнала нет)")


def test_include_shgn_rules() -> None:
    assert include_shgn(
        shgn_facts(r9.OUTCOME_PENDING),
        report_date=REPORT_DATE,
        day_end=DAY_END,
    )
    # Итог не из групп отчёта.
    assert not include_shgn(
        shgn_facts(r9.OUTCOME_FALSE),
        report_date=REPORT_DATE,
        day_end=DAY_END,
    )
    # Ремонт после начала события.
    repaired = shgn_facts(
        r9.OUTCOME_CONFIRMED_STUDY,
        repairs=[RepairRecord(start=datetime(2026, 12, 1), end=None, abai_type_id=3)],
    )
    assert not include_shgn(repaired, report_date=REPORT_DATE, day_end=DAY_END)
    # Старый сигнал, подача держится, скважина в работе — не в отчёт.
    old_event = R9Event(
        start=datetime(2026, 9, 1),
        end=datetime(2026, 9, 20),
        incident_ids=(1,),
    )
    steady = [
        (datetime(2026, 8, 20, 9), 10.0),
        (datetime(2026, 12, 7, 9), 9.5),
    ]
    stale = shgn_facts(
        r9.OUTCOME_CONFIRMED_UNDERFILL,
        event=old_event,
        liquid=steady,
    )
    assert not include_shgn(stale, report_date=REPORT_DATE, day_end=DAY_END)
    # Тот же старый сигнал, но подача упала — в отчёт.
    dropped = shgn_facts(
        r9.OUTCOME_CONFIRMED_UNDERFILL,
        event=old_event,
        liquid=[(datetime(2026, 8, 20, 9), 10.0), (datetime(2026, 12, 7, 9), 5.0)],
    )
    assert include_shgn(dropped, report_date=REPORT_DATE, day_end=DAY_END)


def test_reverse_moment_max_skips_thin_days() -> None:
    days = [
        (date(2026, 11, 20), 150, -40.0, 100.0),
        (date(2026, 11, 21), 50, -90.0, 100.0),  # мало отсчётов
        (date(2026, 11, 22), 150, -10.0, 0.0),  # P95 не положителен
        (date(2026, 12, 9), 150, -80.0, 100.0),  # вне периода
    ]
    assert (
        reverse_moment_max(
            days,
            since=date(2026, 11, 20),
            until=date(2026, 12, 7),
        )
        == 40.0
    )
    assert (
        reverse_moment_max([], since=date(2026, 11, 20), until=date(2026, 12, 7))
        is None
    )


# --- сортировка, xlsx, письмо -----------------------------------------------------


def _row(kind: str, group: str, loss: float | None, name: str) -> TechSignalsRowDTO:
    return TechSignalsRowDTO(
        kind=kind,
        incident_id=1,
        well_id=1,
        well_name=name,
        group=group,
        signal_text="s",
        confirmation="c",
        since=datetime(2026, 12, 1, 10, 30),
        days_without_repair=7,
        oil_loss=loss,
        gzu="1 → 2",
        abai_status="В работе",
    )


ROWS = [
    _row(config.KIND_SHGN, "Ожидает динамограммы", 9.0, "ZHT_0273"),
    _row(config.KIND_EVN, config.EVN_GROUP_UNTYPICAL, 5.0, "VMB_2013"),
    _row(config.KIND_SHGN, "Неисправность насоса по динамограмме", 0.5, "UZK_0057"),
    _row(config.KIND_EVN, config.EVN_GROUP_ROD_BREAK, 1.0, "VMB_0622"),
    _row(config.KIND_EVN, config.EVN_GROUP_ROD_BREAK, 6.3, "VMB_0613"),
]


def test_sort_rows_by_kind_group_and_loss() -> None:
    assert [row.well_name for row in sort_rows(ROWS)] == [
        "VMB_0613",
        "VMB_0622",
        "VMB_2013",
        "UZK_0057",
        "ZHT_0273",
    ]
    assert total_oil_loss(ROWS) == 21.8


def _report(rows: list[TechSignalsRowDTO]) -> TechSignalsReportDTO:
    return TechSignalsReportDTO(
        report_date=REPORT_DATE,
        ngdu_id=4,
        abai_ngdu_id=11,
        ngdu_name="НГДУ-Жайкмунайгаз",
        config_version=config.CONFIG_VERSION,
        wells_count=len(rows),
        total_oil_loss=total_oil_loss(rows),
        rows=sort_rows(rows),
    )


def test_render_xlsx_layout() -> None:
    report = _report(ROWS)
    with zipfile.ZipFile(render_xlsx(report)) as archive:
        sheet = archive.read("xl/worksheets/sheet1.xml").decode()
        workbook = archive.read("xl/workbook.xml").decode()
    assert 'sheet name="Сводка"' in workbook
    assert "_xlnm._FilterDatabase" in workbook
    assert "Сигналы по скважинам НГДУ-Жайкмунайгаз на 08.12.2026" in sheet
    assert "Скважин в списке: 5. Суммарный недобор нефти: 21,8 т/сут." in sheet
    assert "Электровинтовые насосы: обрыв штанг: 3 скв., недобор 12,3 т/сут" in sheet
    assert "Штанговые насосы: перекос нагрузки по ходу: 2 скв." in sheet
    # Шапка в две строки: «Техрежим» над E:G, остальные объединены по вертикали.
    assert '<mergeCell ref="E6:G6"/>' in sheet
    assert '<mergeCell ref="A6:A7"/>' in sheet
    assert '<mergeCell ref="N6:N7"/>' in sheet
    assert '<autoFilter ref="A7:N12"/>' in sheet
    assert 'topLeftCell="C8"' in sheet
    # Первая строка данных — VMB_0613, в строке 8.
    assert re.search(r'<c r="B8"[^>]*><is><t[^>]*>VMB_0613<', sheet)
    # Сноска под таблицей — с параметрами обоих видов.
    assert "регистр 1991" in sheet
    assert "обратный момент" in sheet.lower()


def test_render_strips_xml_control_characters() -> None:
    dirty = _row(config.KIND_SHGN, "Ожидает динамограммы", 1.0, "UZK_0001")
    dirty.confirmation = "динамограмма 01.12: утечка\x02 нагнет."
    with zipfile.ZipFile(render_xlsx(_report([dirty]))) as archive:
        sheet = archive.read("xl/worksheets/sheet1.xml").decode()
    assert "\x02" not in sheet
    assert "утечка нагнет." in sheet


def test_render_empty_report() -> None:
    with zipfile.ZipFile(render_xlsx(_report([]))) as archive:
        sheet = archive.read("xl/worksheets/sheet1.xml").decode()
    assert "Скважин в списке: 0." in sheet
    assert '<autoFilter ref="A7:N7"/>' in sheet


def test_footnotes_only_for_present_kinds() -> None:
    evn_only = footnotes([ROWS[1]])
    assert len(evn_only) == 2
    assert "Электровинтовые" in evn_only[0]
    assert all("Штанговые" not in line for line in evn_only)


def test_names_and_mail() -> None:
    report = _report(ROWS)
    assert file_name(report) == "Signaly_dlya_tehnologa_ZHMG_2026-12-08.xlsx"
    assert attachment_name(report) == "Сигналы_для_технолога_ЖМГ_2026-12-08.xlsx"
    assert subject_for(report) == (
        "Сигналы для технолога ЖМГ на 08.12.2026: 5 скв., недобор 21,8 т/сут"
    )
    assert recipients_for(
        11,
        default=["a@x", "b@x"],
        by_ngdu={11: ["b@x", "c@x"], 12: ["d@x"]},
    ) == ["a@x", "b@x", "c@x"]
    message = build_message(report, payload=b"xlsx", recipients=["a@x"])
    attachments = list(message.iter_attachments())
    assert attachments[0].get_filename() == attachment_name(report)


# --- сбор данных ШГН и сборка по НГДУ (репозитории подменены) -------------------


class _Repo:
    """Подставной репозиторий: имя метода → готовый ответ."""

    def __init__(self, **answers: object) -> None:
        self._answers = answers

    def __getattr__(self, name: str) -> object:
        answer = self._answers[name]

        async def call(*_args: object, **_kwargs: object) -> object:
            return answer

        return call


def _ns(**kwargs: object) -> SimpleNamespace:
    return SimpleNamespace(**kwargs)


def test_shgn_collector_wires_sources() -> None:
    well = _ns(id=2, abai_id=902, name="UZK_0278")
    incidents = [
        _ns(
            id=21,
            well_id=2,
            entity_id=5,
            opened_at=datetime(2026, 11, 20),
            last_seen_at=datetime(2026, 11, 25),
        ),
        _ns(
            id=22,
            well_id=2,
            entity_id=5,
            opened_at=datetime(2026, 12, 1),
            last_seen_at=datetime(2026, 12, 7),
        ),
    ]
    study = _ns(
        abai_id=700,
        abai_well_id=902,
        meas_date=date(2026, 11, 21),
        conclusion_text="утечка обоих клапанов",
        conclusion_arr=None,
        conclusion=None,
    )
    collector = ShgnCollector(session=None)  # type: ignore[arg-type]
    collector.incident_repo = _Repo(
        list_well_ids_seen_since=[2],
        list_history_by_well_ids=incidents,
    )
    collector.well_repo = _Repo(list_by_ids=[well])
    collector.repair_repo = _Repo(list_with_type_by_well_abai_ids=[])
    collector.status_repo = _Repo(
        list_intervals_by_abai_well_ids=[
            (902, datetime(2026, 9, 1), datetime(2100, 1, 1), "WRK", "В работе", None),
        ],
    )
    collector.gdis_repo = _Repo(list_by_abai_well_ids_between=[study])
    collector.gdis_metric_repo = _Repo(list_abai_ids_by_names={323})
    collector.gdis_value_repo = _Repo(
        list_by_gdis_abai_ids=[
            _ns(gdis_current_abai_id=700, metric_abai_id=323, value_double=30.0),
        ],
    )
    collector.telemetry_repo = _Repo(
        list_by_well_ids_in_period={
            2: [
                _ns(date_time=datetime(2026, 11, d, 9), qv_liquid=11.8)
                for d in range(1, 19)
            ]
            + [
                _ns(date_time=datetime(2026, 12, d, 9), qv_liquid=3.7)
                for d in range(3, 9)
            ],
        },
    )
    collector.regime_repo = _Repo(
        get_current_by_abai_well_ids={
            902: _ns(oil=2.71, liquid=4.0, water_cut=17.0),
        },
    )
    collector.telemetry_source = _Repo(
        load_daily=[
            _ns(day=date(2026, 11, 22), n_samples=300, p5=-44.0, p95=100.0),
        ],
    )

    facts = asyncio.run(
        collector.collect(REPORT_DATE, day_end=DAY_END, as_of=DAY_END),
    )

    assert len(facts) == 1
    item = facts[0]
    # Два эпизода с разрывом 6 сут — одно событие.
    assert item.event.incident_ids == (21, 22)
    assert item.verdict.outcome == r9.OUTCOME_CONFIRMED_STUDY
    assert item.dynamograms[0].h_din == 30.0
    assert item.reverse_moment_max == 44.0
    assert item.plan_oil == 2.71
    assert item.status is not None
    assert item.status.is_work


def test_builder_splits_rows_by_ngdu(monkeypatch: pytest.MonkeyPatch) -> None:
    async def evn_collect(_self: object, _date: date) -> list[WellFacts]:
        return [evn_facts(well_name="VMB_0613"), evn_facts(well_name="ZHT_0154")]

    async def shgn_collect(_self: object, *_args: object, **_kwargs: object) -> list:
        return [shgn_facts(r9.OUTCOME_PENDING, well_name="UZK_0152")]

    monkeypatch.setattr(module.R2LossReportBuilder, "collect", evn_collect)
    monkeypatch.setattr(module.ShgnCollector, "collect", shgn_collect)
    built = module.TechSignalsReportBuilder(
        session=None,  # type: ignore[arg-type]
        storage=None,  # type: ignore[arg-type]
        now=datetime(2026, 12, 9, 7, 40),
    )
    built.oil_field_repo = _Repo(
        list_oil_fields=[
            _ns(prefix="VMB", ngdu_id=5, name="Восточный Молдабек"),
            _ns(prefix="ZHT", ngdu_id=4, name="Жанаталап"),
            _ns(prefix="UZK", ngdu_id=4, name="Ю-З Камышитовое"),
        ],
    )

    rows = asyncio.run(built.collect_rows(REPORT_DATE))

    assert {key: [row.well_name for row in items] for key, items in rows.items()} == {
        5: ["VMB_0613"],
        4: ["ZHT_0154", "UZK_0152"],
    }
    assert rows[4][0].kind == config.KIND_EVN
    assert rows[4][0].oil_field == "Жанаталап"
    assert rows[4][1].kind == config.KIND_SHGN


# --- use case и рассылка ---------------------------------------------------------


def _stored(**kwargs: object) -> SimpleNamespace:
    values = {
        "report_date": REPORT_DATE,
        "ngdu_id": 4,
        "abai_ngdu_id": 11,
        "ngdu_name": "НГДУ-Жайкмунайгаз",
        "status": "completed",
        "file_id": 10,
        "config_version": config.CONFIG_VERSION,
        "built_at": datetime(2026, 12, 9, 7, 40),
        "wells_count": 0,
        "total_oil_loss": 0.0,
        "content": [],
        "mail_status": None,
    }
    return SimpleNamespace(**(values | kwargs))


def test_is_reusable_final_or_recent() -> None:
    now = datetime(2026, 12, 9, 12, 0)
    reusable = use_case_module.GetTechSignalsReportUseCase.is_reusable
    assert reusable(_stored(), now=now)
    # Собран вечером того же дня — не окончательный, и не свежий.
    evening = _stored(built_at=datetime(2026, 12, 8, 22, 0))
    assert not reusable(evening, now=now)
    # Отчёт за сегодня, собранный 5 минут назад, — из кэша.
    today = _stored(
        report_date=date(2026, 12, 9), built_at=datetime(2026, 12, 9, 11, 55),
    )
    assert reusable(today, now=now)
    assert not reusable(_stored(config_version="old"), now=now)
    assert not reusable(_stored(status="failed"), now=now)


def _patch_use_case(
    monkeypatch: pytest.MonkeyPatch,
    *,
    stored: list[SimpleNamespace],
    builds: list[int],
) -> None:
    ngdus = [
        _ns(id=4, abai_id=11, name_ru="НГДУ-Жайкмунайгаз"),
        _ns(id=5, abai_id=12, name_ru="НГДУ-Кайнармунайгаз"),
        _ns(id=77, abai_id=999, name_ru="ЦДНГ-3"),
    ]

    async def targets(_session: object, *, ngdu_id: int | None = None) -> list:
        return [n for n in ngdus if ngdu_id is None or n.id == ngdu_id]

    async def build(_self: object, report_date: date) -> list:
        builds.append(1)
        return [
            TechSignalsReportDTO(
                report_date=report_date,
                ngdu_id=n.id,
                abai_ngdu_id=n.abai_id,
                ngdu_name=n.name_ru,
                config_version=config.CONFIG_VERSION,
                wells_count=0,
                total_oil_loss=0,
            )
            for n in ngdus[:2]
        ]

    class FakeRepo:
        def __init__(self, _session: object) -> None: ...

        async def list_by_date(self, _date: date) -> list:
            return stored

    monkeypatch.setattr(use_case_module, "list_target_ngdus", targets)
    monkeypatch.setattr(
        use_case_module, "DetectorTechSignalsReportRepository", FakeRepo,
    )
    monkeypatch.setattr(use_case_module.TechSignalsReportBuilder, "build", build)
    monkeypatch.setattr(
        use_case_module,
        "local_now",
        lambda: datetime(2026, 12, 9, 12, 0),
    )


def test_use_case_rejects_not_listed_ngdu(monkeypatch: pytest.MonkeyPatch) -> None:
    builds: list[int] = []
    _patch_use_case(monkeypatch, stored=[], builds=builds)
    use_case = use_case_module.GetTechSignalsReportUseCase(
        session=None,  # type: ignore[arg-type]
        storage=None,  # type: ignore[arg-type]
    )
    with pytest.raises(TechSignalsReportNgduNotFoundError):
        asyncio.run(use_case.execute(REPORT_DATE, ngdu_id=77))
    assert builds == []


def test_use_case_reuses_or_rebuilds_all(monkeypatch: pytest.MonkeyPatch) -> None:
    builds: list[int] = []
    stored = [
        _stored(file_id=None),
        _stored(
            ngdu_id=5, abai_ngdu_id=12, ngdu_name="НГДУ-Кайнармунайгаз", file_id=None,
        ),
    ]
    _patch_use_case(monkeypatch, stored=stored, builds=builds)
    use_case = use_case_module.GetTechSignalsReportUseCase(
        session=None,  # type: ignore[arg-type]
        storage=None,  # type: ignore[arg-type]
    )
    # Без файла отчёт не годен — пересборка всех НГДУ, в ответе один.
    reports = asyncio.run(use_case.execute(REPORT_DATE, ngdu_id=5))
    assert builds == [1]
    assert [report.ngdu_id for report in reports] == [5]


def test_mail_job_skips_already_sent(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeRepo:
        def __init__(self, _session: object) -> None: ...

        async def get(self, _date: date, _ngdu_id: int) -> SimpleNamespace:
            return _stored(mail_status="sent")

    def fail(*_args: object, **_kwargs: object) -> None:
        msg = "must not mail"
        raise AssertionError(msg)

    monkeypatch.setattr(task_module, "DetectorTechSignalsReportRepository", FakeRepo)
    monkeypatch.setattr(task_module, "recipients_for", fail)
    job = task_module.TechSignalsReportJob(report_date=REPORT_DATE)
    asyncio.run(job._send(None, _report([])))  # type: ignore[arg-type]  # noqa: SLF001
