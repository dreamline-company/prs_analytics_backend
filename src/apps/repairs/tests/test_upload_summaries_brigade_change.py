"""Бригада ремонта — из его последней сводки: сменилась бригада — связь меняется."""

from __future__ import annotations

import asyncio
from datetime import date, datetime
from types import SimpleNamespace

from sqlalchemy.dialects import postgresql

from apps.repairs.dto.requests.summaries import UploadParsedSummaryDTO
from apps.repairs.repositories.reports import RepairSummaryRepository
from apps.repairs.use_cases.upload_parsed_summaries import UploadParsedSummariesUseCase

WELLS = {"NRG_0241": SimpleNamespace(id=1, name="NRG_0241", abai_id=101)}
REPAIRS = {
    1: [
        SimpleNamespace(
            id=501,
            start_time=datetime(2026, 12, 20),  # noqa: DTZ001
            end_time=None,
        ),
    ],
}
# Бригады 1 и 9 в НГДУ скважины (3) и одноимённая девятая чужого НГДУ (5).
BRIGADES = [
    SimpleNamespace(id=301, name="Бригада №1", ngdu_id=3),
    SimpleNamespace(id=309, name="Бригада №9", ngdu_id=3),
    SimpleNamespace(id=509, name="Бригада №9", ngdu_id=5),
]


def _summary(day: int, brigade: int) -> UploadParsedSummaryDTO:
    return UploadParsedSummaryDTO(
        start_date=date(2026, 12, day),
        brigade_number=brigade,
        well_name="NRG_0241",
        second_well_name=None,
        pump_type="ШГН",
        shift_type_number=1,
        car="237AZ06",
        device_number="15680",
        shift_details=["08:00-08:30ч. Прибытие на скважину."],
    )


class _Links:
    def __init__(self, brigade_id: int | None) -> None:
        self.link = (
            SimpleNamespace(id=7, repair_id=501, brigade_id=brigade_id)
            if brigade_id is not None
            else None
        )
        self.created: list[int] = []
        self.updated: list[tuple[int, int]] = []

    async def list_by_repair_ids(self, _ids: list[int]) -> list:
        return [self.link] if self.link is not None else []

    async def create(self, dto: SimpleNamespace) -> None:
        self.created.append(dto.brigade_id)

    async def update_by_id(self, link_id: int, dto: SimpleNamespace) -> None:
        self.updated.append((link_id, dto.brigade_id))


class _Latest:
    """Последняя бригада ремонта по всем сводкам в БД."""

    def __init__(self, number: int | None) -> None:
        self.number = number

    async def latest_brigade_numbers(self, ids: list[int]) -> dict[int, int]:
        return dict.fromkeys(ids, self.number) if self.number else {}


class _Brigades:
    async def list_by_names(self, names: list[str]) -> list:
        return [b for b in BRIGADES if b.name in names]


class _Ngdu:
    def __init__(self) -> None:
        self.calls = 0

    async def execute(self, _abai_well_id: int) -> SimpleNamespace:
        self.calls += 1
        return SimpleNamespace(id=3)


def _link(
    links: _Links,
    *,
    latest: int | None,
    batch: list[UploadParsedSummaryDTO],
    ngdu: _Ngdu | None = None,
) -> int:
    use_case = UploadParsedSummariesUseCase(
        session=None,  # type: ignore[arg-type]
        well_repository=None,  # type: ignore[arg-type]
        repair_summary_repository=_Latest(latest),  # type: ignore[arg-type]
        repair_repository=None,  # type: ignore[arg-type]
        repair_brigade_repository=links,  # type: ignore[arg-type]
        unique_brigade_repository=_Brigades(),  # type: ignore[arg-type]
        get_ngdu_for_well=ngdu or _Ngdu(),  # type: ignore[arg-type]
    )
    return asyncio.run(use_case._link_brigades(batch, WELLS, REPAIRS))  # type: ignore[arg-type]  # noqa: SLF001


def test_newer_summary_replaces_the_brigade() -> None:
    links = _Links(brigade_id=301)

    assert _link(links, latest=9, batch=[_summary(22, 9)]) == 1
    assert links.updated == [(7, 309)]
    assert links.created == []


def test_reloading_an_old_file_does_not_return_the_old_brigade() -> None:
    links = _Links(brigade_id=309)

    assert _link(links, latest=9, batch=[_summary(20, 1)]) == 0
    assert links.updated == []


def test_same_brigade_is_left_alone_without_ngdu_lookup() -> None:
    links, ngdu = _Links(brigade_id=309), _Ngdu()

    assert _link(links, latest=9, batch=[_summary(23, 9)], ngdu=ngdu) == 0
    assert links.updated == []
    assert ngdu.calls == 0


def test_first_summary_creates_the_link() -> None:
    links = _Links(brigade_id=None)

    assert _link(links, latest=1, batch=[_summary(20, 1)]) == 1
    assert links.created == [301]


def test_unknown_brigade_keeps_the_link() -> None:
    links = _Links(brigade_id=301)

    assert _link(links, latest=77, batch=[_summary(22, 77)]) == 0
    assert links.updated == []


def test_summary_without_brigade_number_changes_nothing() -> None:
    links = _Links(brigade_id=301)

    assert _link(links, latest=1, batch=[_summary(22, 0)]) == 0
    assert links.updated == []


def test_latest_number_query_orders_by_day_then_shift() -> None:
    class _Session:
        sql = ""

        async def execute(self, query: object) -> SimpleNamespace:
            self.sql = str(query.compile(dialect=postgresql.dialect()))
            return SimpleNamespace(all=lambda: [(501, 9)])

    session = _Session()
    repository = RepairSummaryRepository(session)  # type: ignore[arg-type]

    assert asyncio.run(repository.latest_brigade_numbers([501])) == {501: 9}
    assert "DISTINCT ON (repairs_repair_reports.repair_id)" in session.sql
    order = session.sql.split("ORDER BY")[1]
    assert order.index("date DESC") < order.index("shift_type_number DESC")
