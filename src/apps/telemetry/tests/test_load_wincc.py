"""Тесты загрузчика WinCC: имя скважины по коду ЦИТС и защита от дублей."""

import asyncio
from collections.abc import AsyncGenerator
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Self

import pytest

from apps.telemetry.tasks.load_telemetry import load_wincc
from apps.telemetry.tasks.load_telemetry.load_wincc import (
    WinccLoadTelemetry,
    wincc_well_name,
)

T0 = datetime(2026, 9, 18, 5, 5, 0, 183000)  # noqa: DTZ001


def test_well_name_from_cits_codes() -> None:
    # ЦИТС ЖМГ пишет месторождение ZHT как ZNT, с хвостовыми пробелами.
    assert wincc_well_name("ZNT       ", "112") == "ZHT_0112"
    assert wincc_well_name("UZK", " 377 ") == "UZK_0377"
    # Длинный код — последние три буквы, как раньше.
    assert wincc_well_name("SUAZ", "12") == "UAZ_0012"
    # Буквенный номер — как есть.
    assert wincc_well_name("uvn ", "12G") == "UVN_12G"


def test_well_name_rejects_bad_field_code() -> None:
    with pytest.raises(ValueError, match="3 letters"):
        wincc_well_name("Z1", "12")


class _Repo:
    def __init__(self) -> None:
        self.rows = []

    async def bulk_create(self, data: list) -> None:
        self.rows.extend(data)


def _tm(field: str, well: str, when: datetime, qv: float | None = 10.0) -> object:
    return SimpleNamespace(
        Oil_field=field,
        Well=well,
        Meas_date=when,
        Qv_liq=qv,
        Qm_oil=None,
        Qv_water=None,
        Qm_water=None,
    )


def test_save_skips_loaded_and_repeated_rows_and_unknown_wells() -> None:
    repo = _Repo()
    wells = {"ZHT_0112": 1, "UZK_0377": 2}
    existing = {(2, T0)}  # уже загружен на прошлом прогоне
    batch = [
        _tm("ZNT       ", "112", T0),
        _tm("ZNT       ", "112", T0),  # повтор на границе батчей
        _tm("UZK", "377", T0),
        _tm("BLG", "80", T0),  # скважины нет у нас
    ]

    saved = asyncio.run(
        WinccLoadTelemetry._save_tm(batch, wells, 11, repo, existing),  # noqa: SLF001
    )

    assert saved == 1
    assert [(row.well_id, row.date_time) for row in repo.rows] == [(1, T0)]
    assert existing == {(1, T0), (2, T0)}
    # NULL остаётся NULL — событию 4 R10 нужен именно пустой замер.
    pending = [_tm("UZK", "377", datetime(2026, 9, 19), qv=None)]  # noqa: DTZ001
    asyncio.run(WinccLoadTelemetry._save_tm(pending, wells, 11, repo, existing))  # noqa: SLF001
    assert repo.rows[-1].qv_liquid is None


# --- Ночная сверка: замеры, дописанные задним числом ---

# DMB молчало 03–26.09.2026, остальные месторождения Жылыоя передавали; 27.09
# ЦИТС дописала его замеры со старыми датами.
SILENT = datetime(2026, 9, 5, 9, 20)  # noqa: DTZ001
LAST = datetime(2026, 9, 27, 12, 0)  # noqa: DTZ001


class _Session:
    """Сессия приложения: коммиты и закрытие пишутся в общий журнал."""

    def __init__(self, log: list[str]) -> None:
        self.log = log

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        self.log.append("close")

    async def commit(self) -> None:
        self.log.append("commit")

    async def rollback(self) -> None:
        self.log.append("rollback")


def _load(
    monkeypatch: pytest.MonkeyPatch,
    *,
    since: datetime | None,
) -> tuple[list[tuple[int, datetime]], list[str]]:
    """Прогон ``_load_ngdu`` на подставных источнике и базе: записи и журнал."""
    log: list[str] = []
    saved: list[tuple[int, datetime]] = []

    class _Telemetry:
        def __init__(self, _session: _Session) -> None: ...

        async def lock_wincc_load(self, _ngdu_id: int) -> None:
            log.append("lock")

        async def get_last_by_ngdu_id(self, **_kwargs: object) -> SimpleNamespace:
            return SimpleNamespace(date_time=LAST)

        async def list_keys_since(
            self,
            _ngdu_id: int,
            since: datetime,
        ) -> set[tuple[int, datetime]]:
            log.append("keys")
            return {(2, LAST)} if since <= LAST else set()

        async def bulk_create(self, data: list) -> None:
            saved.extend((row.well_id, row.date_time) for row in data)

    async def iter_tm(
        _self: WinccLoadTelemetry,
        _repo: object,
        since: datetime,
    ) -> AsyncGenerator[list]:
        rows = [_tm("DMB", "84", SILENT), _tm("NRG", "1", LAST)]
        yield [row for row in rows if row.Meas_date >= since]

    monkeypatch.setattr(load_wincc, "TelemetryRepository", _Telemetry)
    monkeypatch.setitem(load_wincc.session_makers, "app", lambda: _Session(log))
    monkeypatch.setattr(WinccLoadTelemetry, "_iter_tm", iter_tm)
    asyncio.run(
        WinccLoadTelemetry(since=since)._load_ngdu(  # noqa: SLF001
            ngdu_id=10,
            ngdu_tm_repo=SimpleNamespace(),  # type: ignore[arg-type]
            app_wells_ids={"DMB_0084": 1, "NRG_0001": 2},
        ),
    )
    return saved, log


def test_hourly_run_misses_field_silent_longer_than_overlap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert LAST - SILENT > WinccLoadTelemetry.OVERLAP

    saved, _log = _load(monkeypatch, since=None)

    assert saved == []


def test_reconcile_picks_up_backdated_rows_without_duplicates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    saved, _log = _load(
        monkeypatch,
        since=LAST - WinccLoadTelemetry.RECONCILE_WINDOW,
    )

    # Замер DMB дописан, уже загруженный NRG — не повторён.
    assert saved == [(1, SILENT)]


def test_load_holds_lock_before_reading_keys_until_the_end(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _saved, log = _load(
        monkeypatch,
        since=LAST - WinccLoadTelemetry.RECONCILE_WINDOW,
    )

    # Замок раньше чтения ключей; его сессия закрывается последней, коммит
    # батча его не снимает.
    assert log == ["lock", "keys", "commit", "close", "close"]


def test_reconcile_task_covers_window_silently(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict] = []

    async def main(**kwargs: object) -> None:
        calls.append(kwargs)

    monkeypatch.setattr(load_wincc, "main", main)
    monkeypatch.setattr(load_wincc, "run_async", asyncio.run)
    monkeypatch.setattr(load_wincc, "local_now", lambda: LAST)

    load_wincc.reconcile_wincc.run()

    # Без notify: свежесть ЦИТС проверяет часовая загрузка.
    assert calls == [{"since": LAST - timedelta(days=90)}]
    assert WinccLoadTelemetry(since=calls[0]["since"], notify=True).notify is False
