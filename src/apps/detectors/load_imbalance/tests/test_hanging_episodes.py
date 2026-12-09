"""R9: эпизод не висит вечно — ни при молчащей станции, ни без станции ШГН.

09.12.2026 на проде VMB_0629 (ЭВН) с августа показывала «перекос нагрузки на
ходе ШГН»: станцию, по которой открылся эпизод, привязали к другой скважине, и
эпизод больше никто не пересчитывал. Ещё 40 эпизодов висели у замолчавших
станций: раннер выходил раньше проверки давности.
"""

import asyncio
from datetime import UTC, date, datetime, tzinfo
from types import SimpleNamespace

import pytest

from apps.detectors.load_imbalance.tasks.run_incidents import run_incidents
from apps.detectors.models.incident import (
    CLOSE_REASON_NOT_APPLICABLE,
    CLOSE_REASON_STALE,
)

# Утренний запуск 09.12.2026 04:10 Атырау.
RUN_AT_UTC = datetime(2026, 12, 8, 23, 10, tzinfo=UTC)
AS_OF = date(2026, 12, 9)


class _FixedDatetime(datetime):
    @classmethod
    def now(cls, tz: tzinfo | None = None) -> datetime:  # type: ignore[override]
        return RUN_AT_UTC.astimezone(tz) if tz else RUN_AT_UTC.replace(tzinfo=None)


class _Source:
    def __init__(self, data_front: date | None) -> None:
        self.data_front = data_front
        self.loaded = False

    async def get_data_front(self, _station_id: int) -> date | None:
        return self.data_front

    async def load_daily(self, *_args: object) -> list:
        self.loaded = True
        return []


class _Incidents:
    def __init__(self, *, last_seen: date | None, active_wells: list[int] = ()) -> None:
        self.last_seen = last_seen
        self.active_wells = list(active_wells)
        self.closed: list[tuple[int, str, datetime]] = []

    async def get_active(self, **_kwargs: object) -> SimpleNamespace | None:
        if self.last_seen is None:
            return None
        return SimpleNamespace(
            level="alarm",
            last_seen_at=datetime.combine(self.last_seen, datetime.min.time()),
        )

    async def list_active_well_ids(self, **_kwargs: object) -> list[int]:
        return self.active_wells

    async def normalize(
        self,
        *,
        well_id: int,
        close_reason: str,
        normalized_at: datetime,
        **_kwargs: object,
    ) -> SimpleNamespace:
        self.closed.append((well_id, close_reason, normalized_at))
        return SimpleNamespace(id=well_id, close_reason=close_reason)


class _Cursors:
    def __init__(self) -> None:
        self.moved = False

    async def upsert(self, **_kwargs: object) -> None:
        self.moved = True


class _Session:
    def __init__(self) -> None:
        self.commits = 0

    async def commit(self) -> None:
        self.commits += 1

    async def rollback(self) -> None: ...


def _runner(
    source: _Source,
    incidents: _Incidents,
) -> run_incidents.LoadImbalanceIncidentRunner:
    runner = run_incidents.LoadImbalanceIncidentRunner.__new__(
        run_incidents.LoadImbalanceIncidentRunner,
    )
    runner.session = _Session()  # type: ignore[assignment]
    runner.notify = False
    runner.source = source  # type: ignore[assignment]
    runner.incident_repo = incidents  # type: ignore[assignment]
    runner.cursor_repo = _Cursors()  # type: ignore[assignment]
    return runner


def _run_station(runner: run_incidents.LoadImbalanceIncidentRunner) -> tuple:
    return asyncio.run(
        runner._run_station(  # noqa: SLF001
            SimpleNamespace(id=1003, well_id=7756),  # type: ignore[arg-type]
            cursor_ts=datetime(2026, 11, 2),  # noqa: DTZ001 — оценено по 01.11
        ),
    )


def test_silent_station_closes_episode_by_age(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(run_incidents, "datetime", _FixedDatetime)
    # Данные кончились 01.11, перекос последний раз 30.10 — больше 14 суток.
    incidents = _Incidents(last_seen=date(2026, 10, 30))
    runner = _runner(_Source(date(2026, 11, 1)), incidents)

    assert _run_station(runner) == (0, 0, 1)
    assert [(well, reason) for well, reason, _ in incidents.closed] == [
        (7756, CLOSE_REASON_STALE),
    ]
    # Закрыт концом последних суток, где данные ещё могли быть пригодны.
    assert incidents.closed[0][2] == datetime(2026, 11, 2)  # noqa: DTZ001
    assert runner.cursor_repo.moved is False


def test_station_without_any_data_closes_episode_by_age(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(run_incidents, "datetime", _FixedDatetime)
    incidents = _Incidents(last_seen=date(2026, 8, 26))
    runner = _runner(_Source(None), incidents)

    assert _run_station(runner) == (0, 0, 1)
    assert incidents.closed[0][1] == CLOSE_REASON_STALE


def test_recently_silent_station_keeps_episode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(run_incidents, "datetime", _FixedDatetime)
    # Данные были ещё 01.12 — до 14 суток не дотягивает.
    incidents = _Incidents(last_seen=date(2026, 11, 20))
    runner = _runner(_Source(date(2026, 12, 1)), incidents)
    runner_station = SimpleNamespace(id=1003, well_id=7756)
    result = asyncio.run(
        runner._run_station(  # noqa: SLF001
            runner_station,  # type: ignore[arg-type]
            cursor_ts=datetime(2026, 12, 2),  # noqa: DTZ001
        ),
    )

    assert result == (0, 0, 0)
    assert incidents.closed == []


def test_wells_without_shgn_station_lose_their_episodes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(run_incidents, "datetime", _FixedDatetime)
    # 7756 (VMB_0629) — станцию перепривязали, 7679 (ZHT_0198) — станция стала
    # ЭВН; 459 — обычная скважина ШГН.
    incidents = _Incidents(last_seen=None, active_wells=[459, 7756, 7679])
    runner = _runner(_Source(None), incidents)

    closed = asyncio.run(
        runner._close_not_applicable({459, 5769}),  # noqa: SLF001
    )

    assert closed == 2
    assert sorted((well, reason) for well, reason, _ in incidents.closed) == [
        (7679, CLOSE_REASON_NOT_APPLICABLE),
        (7756, CLOSE_REASON_NOT_APPLICABLE),
    ]
    assert runner.session.commits == 1
