"""События R9 на конец дня отчёта: данные из зеркал, проверка, отбор в отчёт.

Читает записанные эпизоды R9 и наши копии ABAI (ремонты, статусы, ГДИС,
техрежим), ЦИТС (замеры ГЗУ) и СДМО (суточный момент). Правило R9 не
перезапускается. Проверка события — :mod:`load_imbalance.verification.rule`.
"""

from collections.abc import Sequence
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import AsyncSession

from apps.detectors.load_imbalance import config as r9_rule
from apps.detectors.load_imbalance.services.telemetry_source import (
    LoadImbalanceTelemetrySource,
)
from apps.detectors.load_imbalance.verification.rule import (
    Dynamogram,
    EpisodeSpan,
    EventInput,
    Measure,
    RepairRecord,
    StatusRecord,
    evaluate,
    glue_events,
)
from apps.detectors.repositories import DetectorIncidentRepository
from apps.detectors.services.r2_loss_report import config as r2
from apps.detectors.services.r2_loss_report.rows import StatusInterval, status_on
from apps.detectors.services.tech_signals_report import config
from apps.detectors.services.tech_signals_report.rows import ShgnFacts, include_shgn
from apps.repairs.repositories.repair import RepairRepository
from apps.telemetry.repositories.tech_regime import TechRegimeRepository
from apps.telemetry.repositories.telemetry import TelemetryRepository
from apps.wells.models.gdis import GdisCurrent
from apps.wells.models.well import Well
from apps.wells.repositories import WellStatusRepository
from apps.wells.repositories.gdis import (
    GdisCurrentRepository,
    GdisCurrentValueRepository,
    GdisMetricRepository,
)
from apps.wells.repositories.well import WellRepository
from apps.wells.services.gdis import DYNAMIC_LEVEL_METRIC_NAMES
from core import get_logger

if TYPE_CHECKING:
    from apps.detectors.models.incident import DetectorIncident

logger = get_logger(__name__)

R9_DETECTOR_CODE = "R9"
_INSTANT = timedelta(microseconds=1)


def reverse_moment_max(
    days: Sequence[tuple[date, int, float, float]],
    *,
    since: date,
    until: date,
) -> float | None:
    """Максимум |P5| / P95 × 100 за сутки периода с работой привода."""
    values = [
        abs(p5) / p95 * 100
        for day, samples, p5, p95 in days
        if since <= day <= until and samples >= r9_rule.DAY_MIN_SAMPLES and p95 > 0
    ]
    return max(values) if values else None


class ShgnCollector:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.incident_repo = DetectorIncidentRepository(session)
        self.well_repo = WellRepository(session)
        self.repair_repo = RepairRepository(session)
        self.status_repo = WellStatusRepository(session)
        self.gdis_repo = GdisCurrentRepository(session)
        self.gdis_value_repo = GdisCurrentValueRepository(session)
        self.gdis_metric_repo = GdisMetricRepository(session)
        self.telemetry_repo = TelemetryRepository(session)
        self.regime_repo = TechRegimeRepository(session)
        self.telemetry_source = LoadImbalanceTelemetrySource(session)

    async def collect(
        self,
        report_date: date,
        *,
        day_end: datetime,
        as_of: datetime,
    ) -> list[ShgnFacts]:
        """Скважины ШГН для отчёта: последнее событие, итог из групп отчёта."""
        well_ids = await self.incident_repo.list_well_ids_seen_since(
            detector_code=R9_DETECTOR_CODE,
            seen_since=day_end - timedelta(days=config.R9_LOOKBACK_DAYS),
            opened_before=day_end,
        )
        if not well_ids:
            return []
        # Вся история этих скважин — чтобы склеить событие целиком.
        incidents = await self.incident_repo.list_history_by_well_ids(
            detector_code=R9_DETECTOR_CODE,
            well_ids=well_ids,
            opened_since=day_end - timedelta(days=config.R9_HISTORY_MAX_DAYS),
            opened_before=day_end,
        )
        if not incidents:
            return []
        by_well: dict[int, list[DetectorIncident]] = {}
        for incident in incidents:
            by_well.setdefault(incident.well_id, []).append(incident)
        wells = {
            well.id: well for well in await self.well_repo.list_by_ids(list(by_well))
        }
        since = min(item.opened_at for item in incidents) - timedelta(
            days=config.R9_HISTORY_DAYS,
        )
        abai_ids = [well.abai_id for well in wells.values()]
        repairs = await self._repairs(abai_ids, since=since)
        statuses = await self._statuses(abai_ids, since=since, until=day_end)
        dynamograms = await self._dynamograms(
            abai_ids,
            date_from=since.date(),
            date_to=report_date,
        )
        measures = await self.telemetry_repo.list_by_well_ids_in_period(
            list(wells),
            date_time_from=since,
            date_time_to=day_end,
        )

        result: list[ShgnFacts] = []
        outcomes: dict[str, int] = {}
        for well_id, items in by_well.items():
            well = wells.get(well_id)
            if well is None:
                continue
            well_repairs = repairs.get(well.abai_id, [])
            intervals = statuses.get(well.abai_id, [])
            well_statuses = [
                StatusRecord(
                    since=dbeg,
                    until=dend,
                    code=code,
                    name=name,
                    reason=reason,
                )
                for dbeg, dend, code, name, reason in intervals
            ]
            events = glue_events(
                [
                    EpisodeSpan(
                        incident_id=item.id,
                        opened_at=item.opened_at,
                        # Отчёт за прошлую дату не видит, что было после неё.
                        last_seen_at=min(item.last_seen_at, day_end),
                        station_id=item.entity_id,
                    )
                    for item in items
                ],
                repairs=well_repairs,
                statuses=well_statuses,
            )
            event = events[-1]
            liquid = [
                Measure(at=row.date_time, liquid=row.qv_liquid)
                for row in measures.get(well_id, [])
                if row.qv_liquid is not None
            ]
            well_dyns = dynamograms.get(well.abai_id, [])
            verdict = evaluate(
                EventInput(
                    event=event,
                    repairs=well_repairs,
                    statuses=well_statuses,
                    dynamograms=well_dyns,
                    measures=liquid,
                ),
                now=as_of,
            )
            outcomes[verdict.outcome] = outcomes.get(verdict.outcome, 0) + 1
            facts = ShgnFacts(
                well_id=well_id,
                well_name=well.name,
                event=event,
                verdict=verdict,
                liquid=[(m.at, m.liquid) for m in liquid if m.liquid is not None],
                dynamograms=well_dyns,
                repairs=well_repairs,
                status=status_on(intervals, moment=day_end - _INSTANT),
            )
            if include_shgn(facts, report_date=report_date, day_end=day_end):
                result.append(facts)
        logger.info(
            "Tech signals R9 %s: wells=%s outcomes=%s in report=%s",
            report_date,
            len(by_well),
            outcomes,
            len(result),
        )
        await self._enrich(result, wells, report_date)
        return result

    async def _repairs(
        self,
        abai_ids: Sequence[int],
        *,
        since: datetime,
    ) -> dict[int, list[RepairRecord]]:
        spans: dict[int, list[RepairRecord]] = {}
        for repair, type_name in await self.repair_repo.list_with_type_by_well_abai_ids(
            abai_ids,
            since=since,
        ):
            spans.setdefault(repair.abai_well_id, []).append(
                RepairRecord(
                    start=repair.start_time,
                    end=repair.end_time,
                    work_list=repair.work_list or "",
                    type_name=type_name or "",
                    abai_type_id=repair.abai_repair_type_id,
                ),
            )
        return spans

    async def _statuses(
        self,
        abai_ids: Sequence[int],
        *,
        since: datetime,
        until: datetime,
    ) -> dict[int, list[StatusInterval]]:
        intervals: dict[int, list[StatusInterval]] = {}
        for (
            abai_id,
            dbeg,
            dend,
            code,
            name,
            reason,
        ) in await self.status_repo.list_intervals_by_abai_well_ids(
            abai_ids,
            since=since,
            until=until,
        ):
            intervals.setdefault(abai_id, []).append((dbeg, dend, code, name, reason))
        return intervals

    async def _dynamograms(
        self,
        abai_ids: Sequence[int],
        *,
        date_from: date,
        date_to: date,
    ) -> dict[int, list[Dynamogram]]:
        studies = [
            study
            for study in await self.gdis_repo.list_by_abai_well_ids_between(
                abai_ids,
                date_from=date_from,
                date_to=date_to,
            )
            if _conclusion(study)
        ]
        levels: dict[int, float] = {}
        metric_ids = await self.gdis_metric_repo.list_abai_ids_by_names(
            DYNAMIC_LEVEL_METRIC_NAMES,
        )
        if metric_ids and studies:
            for value in await self.gdis_value_repo.list_by_gdis_abai_ids(
                [study.abai_id for study in studies],
                metric_abai_ids=sorted(metric_ids),
            ):
                if value.value_double:
                    levels.setdefault(value.gdis_current_abai_id, value.value_double)
        result: dict[int, list[Dynamogram]] = {}
        for study in studies:
            result.setdefault(study.abai_well_id, []).append(
                Dynamogram(
                    meas_date=study.meas_date,
                    conclusion=_conclusion(study),
                    codes=tuple(study.conclusion_arr or ())
                    or ((study.conclusion,) if study.conclusion is not None else ()),
                    h_din=levels.get(study.abai_id),
                ),
            )
        return result

    async def _enrich(
        self,
        facts: Sequence[ShgnFacts],
        wells: dict[int, Well],
        report_date: date,
    ) -> None:
        """Техрежим и обратный момент — только по попавшим в отчёт."""
        if not facts:
            return
        regimes = await self.regime_repo.get_current_by_abai_well_ids(
            [wells[item.well_id].abai_id for item in facts],
            on_date=report_date,
            # Режимы месячные и приезжают с лагом — как в «Обрыв штанг».
            grace_days=r2.PLAN_GRACE_DAYS,
        )
        for item in facts:
            regime = regimes.get(wells[item.well_id].abai_id)
            if regime is not None:
                item.plan_oil = regime.oil
                item.plan_liquid = regime.liquid
                item.plan_water_cut = regime.water_cut
            station_id = item.event.station_id
            if station_id is None:
                continue
            # last_seen_at у R9 — полночь после последних суток с тревогой.
            start = item.event.start.date()
            end = (item.event.end - _INSTANT).date()
            days = await self.telemetry_source.load_daily(station_id, start, end)
            item.reverse_moment_max = reverse_moment_max(
                [(day.day, day.n_samples, day.p5, day.p95) for day in days],
                since=start,
                until=end,
            )


def _conclusion(study: GdisCurrent) -> str:
    return (study.conclusion_text or "").strip()
