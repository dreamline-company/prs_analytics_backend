"""Computes and persists the KPI ПРС metrics for one repair.

A deterministic-plus-AI counterpart to :class:`AICoordinator`: it assembles the
six KPI ПРС cards for a repair from their real sources and upserts one
``repairs_repair_kpi`` row. Metric values live in the ``metrics`` JSON blob.

Sources per card:
  * Выход на тех. режим — план из ``TechRegime``, текущий замер из
    ``Telemetry``; выводим план/текущее/отклонение.
  * КПД насоса после ПРС — вердикт AI по динамограмме ПОСЛЕ ремонта.
  * Подтверждение операций ПОР — AI-сравнение отчёта (``RepairSummary``) с
    планом из документа ПОР (``por_file_id``); отклонение % + вердикт.
  * Анализ СПО — AI-сравнение отчёта с событиями СПО (``SPOEvent``);
    отклонение % + вердикт.
  * Нарушения ТБ — число error-screens бригады за интервал ремонта.
  * KPI динамограмм — оценки ДО/ПОСЛЕ + направление (лучше/хуже) и вердикт.

AI sub-verdicts (ПОР, СПО) are fingerprinted by source id + prompt version and
reused across pipeline passes so we don't re-bill the LLM every run.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from io import BytesIO
from statistics import median
from typing import TYPE_CHECKING, Any

from markitdown import MarkItDown

from apps.compensation.constants import PLAN_GRACE_DAYS
from apps.repairs.dto.internal.repositories.kpi import (
    CreateRepairKPIDTO,
    UpdateRepairKPIDTO,
)
from apps.repairs.models.analytics import AI_STATUS_COMPLETED
from apps.repairs.services.error_screens import list_repair_error_screens
from apps.repairs.services.lift_type import RepairLiftTypes
from apps.repairs.services.spo_plan_check import (
    SpoLogActivity,
    plan_spo_works,
    spo_log_activity,
    spo_plan_verdict,
)
from core import get_logger
from core.settings import get_settings
from shared.database.s3.storage import FileNotExistError

from .por_confirmation_processor import PORConfirmationInput

if TYPE_CHECKING:
    from apps.files.repositories.file import FileRepository
    from apps.org.repositories import UniqueBrigadeRepository
    from apps.repairs.models.analytics import RepairDynamogramAIResult, RepairKPI
    from apps.repairs.models.repair import Repair
    from apps.repairs.repositories.analytics import RepairAnalyticsSPORepository
    from apps.repairs.repositories.brigade import RepairBrigadeRepository
    from apps.repairs.repositories.docs import RepairDocRepository
    from apps.repairs.repositories.kpi import RepairKPIRepository
    from apps.repairs.repositories.reports import RepairSummaryRepository
    from apps.telemetry.repositories.tech_regime import TechRegimeRepository
    from apps.telemetry.repositories.telemetry import TelemetryRepository
    from apps.wells.repositories.spo import SPORepository
    from apps.wells.repositories.spo_event import SPOEventRepository
    from apps.wells.repositories.well import WellRepository
    from shared.database.s3.storage import AiobotoFileStorage
    from shared.integrations.cm.repositories.brigade_error_screens import (
        CMBrigadeErrorScreenRepository,
    )
    from shared.integrations.cm.repositories.brigades import CMBrigadeRepository

    from .por_confirmation_processor import PORConfirmationProcessor

logger = get_logger(__name__)
settings = get_settings()

# Версия правила «СПО соответствует плану»; при смене формулировок или порогов
# поднять — готовые вердикты пересчитаются.
_SPO_PLAN_VERSION = "plan-v1"
_TECH_REGIME_UNIT = "м3/сут"
# Окно после окончания ремонта, за которое считается «выход на тех. режим»: медиана
# замеров за месяц не боится отдельных нулей (остановов), но привязана к ремонту
_TECH_REGIME_WINDOW = timedelta(days=30)


@dataclass(slots=True)
class RepairKPICalculator:
    """Builds KPI ПРС metrics for a repair and stores them."""

    kpi_repo: RepairKPIRepository
    well_repo: WellRepository
    summary_repo: RepairSummaryRepository
    doc_repo: RepairDocRepository
    analytics_spo_repo: RepairAnalyticsSPORepository
    spo_repo: SPORepository
    spo_event_repo: SPOEventRepository
    file_repo: FileRepository
    storage: AiobotoFileStorage
    tech_regime_repo: TechRegimeRepository
    telemetry_repo: TelemetryRepository
    repair_brigade_repo: RepairBrigadeRepository
    unique_brigade_repo: UniqueBrigadeRepository
    cm_brigade_repo: CMBrigadeRepository
    cm_brigade_error_screen_repo: CMBrigadeErrorScreenRepository
    por_processor: PORConfirmationProcessor

    async def compute_and_store(  # noqa: PLR0913
        self,
        *,
        analytics_id: int,
        repair: Repair,
        dynamogram_before_ai: RepairDynamogramAIResult | None,
        dynamogram_after_ai: RepairDynamogramAIResult | None,
        well_id: int | None = None,
        spo_closed: bool = True,
        spo_revision: int | None = None,
        lift_types: RepairLiftTypes | None = None,
    ) -> RepairKPI:
        """Собрать и сохранить KPI ремонта.

        ``spo_closed`` — основной замер СПО уже не пишется прибором: разбор
        событий имеет смысл только по закрытому замеру. ``spo_revision`` —
        объём замера (``repairs_spo.raw_size``): выросший замер даёт новый
        ключ переиспользования и пересчитывается.
        """
        computed_at = datetime.now(tz=settings.ZONE_INFO).replace(tzinfo=None)
        existing = await self.kpi_repo.get_by_analytics_id(analytics_id)
        prev = existing.metrics if existing and existing.metrics else {}

        report_items = await self._report_items(repair, well_id)
        doc = await self.doc_repo.get_by_repair_id(repair.id)
        por_file_id = doc.por_file_id if doc else None

        metrics = {
            "tech_regime": await self._tech_regime(repair),
            "pump_efficiency": self._pump_efficiency(dynamogram_after_ai),
            "por_confirmation": await self._por_confirmation(
                repair,
                report_items,
                prev.get("por_confirmation"),
            ),
            "spo_analysis": await self._spo_analysis(
                analytics_id,
                repair,
                prev.get("spo_analysis"),
                por_file_id=por_file_id,
                closed=spo_closed,
                revision=spo_revision,
            ),
            "safety_violations": {"count": await self._count_violations(repair)},
            "dynamogram_kpi": self._dynamogram_kpi(
                dynamogram_before_ai,
                dynamogram_after_ai,
                lift_types=lift_types,
            ),
        }
        logger.info("Repair id=%s KPI computed: %s", repair.id, metrics)

        if existing is None:
            return await self.kpi_repo.create(
                CreateRepairKPIDTO(
                    analytics_id=analytics_id,
                    status=AI_STATUS_COMPLETED,
                    metrics=metrics,
                    computed_at=computed_at,
                ),
            )
        return await self.kpi_repo.update_by_analytics_id(
            analytics_id=analytics_id,
            data=UpdateRepairKPIDTO(
                status=AI_STATUS_COMPLETED,
                metrics=metrics,
                error=None,
                computed_at=computed_at,
            ),
        )

    # --- Выход на тех. режим -------------------------------------------------

    async def _tech_regime(self, repair: Repair) -> dict[str, Any]:
        plan = await self._tech_regime_plan(repair)
        current = await self._tech_regime_current(repair)
        deviation = None
        if plan not in (None, 0) and current is not None:
            deviation = round((current - plan) / plan * 100, 2)
        return {
            "plan": plan,
            "current": current,
            "deviation_pct": deviation,
            "unit": _TECH_REGIME_UNIT,
        }

    async def _tech_regime_plan(self, repair: Repair) -> float | None:
        abai_well_id = repair.abai_well_id
        if abai_well_id is None:
            return None
        # Режим на момент окончания ремонта (у незавершённого — на сегодня), как в
        # сводках; режимы месячные, поэтому берётся с запасом на лаг ABAI.
        on_date = (repair.end_time or datetime.now(tz=repair.start_time.tzinfo)).date()
        current = await self.tech_regime_repo.get_current_by_abai_well_ids(
            [abai_well_id],
            on_date=on_date,
            grace_days=PLAN_GRACE_DAYS,
        )
        regime = current.get(abai_well_id)
        if regime is not None and regime.liquid is not None:
            return regime.liquid
        # Режим месяца бывает пустым (ABAI прислал строку без дебита жидкости) —
        # тогда план — последний заданный режим, начавшийся не позже даты ремонта.
        regimes = await self.tech_regime_repo.list_by_abai_well_id(abai_well_id)
        filled = [r for r in regimes if r.liquid is not None]
        before = [r for r in filled if r.start_date <= on_date]
        if before:
            return max(before, key=lambda r: r.start_date).liquid
        return max(filled, key=lambda r: r.start_date).liquid if filled else None

    async def _tech_regime_current(self, repair: Repair) -> float | None:
        # Незавершённый ремонт: «выхода на режим» ещё нет. Без end_time выборка
        # телеметрии шла бы за всё время, и брался бы последний замер вообще (он мог
        # быть сделан в начале ремонта), а не значение после ремонта.
        if repair.end_time is None:
            return None
        # Repair.well_id is not populated — resolve the well via abai_well_id.
        if repair.abai_well_id is None:
            return None
        well = await self.well_repo.get_by_abai_id(abai_id=repair.abai_well_id)
        if well is None:
            return None
        # «Выход на режим» — дебит жидкости в первые сутки после ремонта, а не
        # последний замер скважины вообще: иначе со временем в KPI попадает текущее
        # состояние скважины (простой через полтора месяца даёт 0 и −100%).
        # Берём медиану за месяц после окончания ремонта.
        measurements = await self.telemetry_repo.list_by_well_id_in_period(
            well.id,
            date_time_from=repair.end_time,
            date_time_to=repair.end_time + _TECH_REGIME_WINDOW,
        )
        values = [m.qv_liquid for m in measurements if m.qv_liquid is not None]
        if not values:
            return None
        return round(median(values), 2)

    # --- КПД насоса после ПРС ------------------------------------------------

    def _pump_efficiency(
        self,
        dynamogram_after_ai: RepairDynamogramAIResult | None,
    ) -> dict[str, Any]:
        parsed = self._parsed(dynamogram_after_ai)
        return {
            "value_pct": self._num(
                parsed,
                "pump_efficiency_pct",
                "pump_efficiency",
                "kpd",
            ),
            "verdict": self._text(parsed, "verdict", "condition"),
        }

    # --- Подтверждение операций ПОР -----------------------------------------

    async def _por_confirmation(
        self,
        repair: Repair,
        report_items: list[str],
        prev: dict | None,
    ) -> dict[str, Any]:
        doc = await self.doc_repo.get_by_repair_id(repair.id)
        por_file_id = doc.por_file_id if doc else None
        version = self.por_processor.prompt_version
        if por_file_id is None:
            return self._empty_block("Документ ПОР отсутствует.", version=version)
        reused = self._reuse(prev, version=version, source=por_file_id)
        if reused is not None:
            return reused

        por_text = await self._por_text(por_file_id)
        if por_text is None:
            return self._empty_block(
                "Документ ПОР не распознан.",
                version=version,
            )
        result = await self.por_processor.process(
            PORConfirmationInput(
                repair_id=repair.id,
                por_text=por_text,
                report_items=report_items,
            ),
        )
        return self._deviation_block(result, version=version, source=por_file_id)

    async def _por_text(self, por_file_id: int | None) -> str | None:
        if por_file_id is None:
            return None
        file_row = await self.file_repo.get_by_id(por_file_id)
        s3_key = file_row.file if file_row is not None else None
        if not s3_key:
            return None
        payload = await self._download_bytes(s3_key)
        if payload is None:
            return None
        return self._pdf_to_text(payload)

    # --- Анализ спуско-подъёмных операций ------------------------------------

    async def _spo_analysis(  # noqa: PLR0913
        self,
        analytics_id: int,
        repair: Repair,
        prev: dict | None,
        *,
        por_file_id: int | None,
        closed: bool = True,
        revision: int | None = None,
    ) -> dict[str, Any]:
        """Соответствие СПО плану: по плану замена ГНО — было ли СПО в логе."""
        link = await self.analytics_spo_repo.get_by_analytics_id(analytics_id)
        spo_id = link.spo_id if link else None
        if spo_id is not None and not closed:
            return self._empty_block(
                "Замер СПО ещё пишется — разбор после его закрытия.",
                version=_SPO_PLAN_VERSION,
            )
        source = f"{spo_id}:{revision}:{por_file_id}"
        reused = self._reuse(prev, version=_SPO_PLAN_VERSION, source=source)
        if reused is not None:
            return reused

        plan_texts = [repair.work_plan, repair.work_list]
        # ПОР читается, только если плана ремонта в ABAI для вывода мало.
        if not plan_spo_works(plan_texts):
            plan_texts.append(await self._por_text(por_file_id))
        activity = await self._spo_log_activity(spo_id) if spo_id is not None else None
        verdict = spo_plan_verdict(
            plan_texts=plan_texts,
            spo_linked=spo_id is not None,
            activity=activity,
        )
        return {
            "deviation_pct": verdict.deviation_pct,
            "verdict": verdict.verdict,
            "_version": _SPO_PLAN_VERSION,
            "_source": source,
        }

    async def _spo_log_activity(self, spo_id: int) -> SpoLogActivity | None:
        spo = await self.spo_repo.get_by_id(spo_id)
        if spo is None or spo.chart_file_id is None:
            return None
        file_row = await self.file_repo.get_by_id(spo.chart_file_id)
        s3_key = file_row.file if file_row is not None else None
        payload = await self._download_bytes(s3_key) if s3_key else None
        if payload is None:
            return None
        return spo_log_activity(payload.decode("utf-8", errors="replace"))

    # --- KPI динамограмм -----------------------------------------------------

    def _dynamogram_kpi(
        self,
        dynamogram_before_ai: RepairDynamogramAIResult | None,
        dynamogram_after_ai: RepairDynamogramAIResult | None,
        *,
        lift_types: RepairLiftTypes | None = None,
    ) -> dict[str, Any]:
        lifts = lift_types or RepairLiftTypes()
        before = self._parsed(dynamogram_before_ai)
        after = self._parsed(dynamogram_after_ai)
        before_pct = self._num(before, "score", "pump_efficiency_pct")
        after_pct = self._num(after, "score", "pump_efficiency_pct")
        # ЭВН, УЭЦН и фонтан: динамограммы нет, её отсутствие — не недостаток
        # ремонта. Есть оценка — сравниваем по ней, что бы ни говорил способ.
        no_before = before_pct is None and not lifts.dynamogram_before_applicable
        no_after = after_pct is None and not lifts.dynamogram_after_applicable

        if no_before and no_after:
            lift = (
                f"«{lifts.before}»"
                if lifts.before == lifts.after
                else f"«{lifts.before}» → «{lifts.after}»"
            )
            direction = None
            verdict = (
                f"Динамограмма не применима: способ добычи {lift}, "
                "динамограмма не снимается."
            )
        elif no_before or no_after:
            side, lift, other, other_pct = (
                ("до", lifts.before, "после", after_pct)
                if no_before
                else ("после", lifts.after, "до", before_pct)
            )
            direction = None
            verdict = (
                f"Сравнение ДО/ПОСЛЕ не применимо: {side} ремонта способ добычи "
                f"«{lift}», динамограмма не снималась."
            )
            if other_pct is not None:
                verdict += f" Оценка {other} ремонта — {other_pct}%."
        elif before_pct is None or after_pct is None:
            direction = None
            verdict = "Недостаточно данных для сравнения ДО/ПОСЛЕ."
        elif after_pct > before_pct:
            direction = "better"
            verdict = (
                f"Оценка выросла с {before_pct}% до {after_pct}% — "
                "состояние улучшилось."
            )
        elif after_pct < before_pct:
            direction = "worse"
            verdict = (
                f"Оценка снизилась с {before_pct}% до {after_pct}% — "
                "состояние ухудшилось."
            )
        else:
            direction = "same"
            verdict = f"Оценка без изменений ({after_pct}%)."
        return {
            "before_pct": before_pct,
            "after_pct": after_pct,
            "direction": direction,
            "applicable": not (no_before or no_after),
            "verdict": verdict,
        }

    # --- Нарушения ТБ --------------------------------------------------------

    async def _count_violations(self, repair: Repair) -> int:
        # Только обработанные экраны CM — те же, что показывает страница аналитики
        # ремонта: иначе в KPI число из всех срабатываний камеры, а в панели 0.
        screens = await list_repair_error_screens(
            repair,
            repair_brigade_repo=self.repair_brigade_repo,
            unique_brigade_repo=self.unique_brigade_repo,
            cm_brigade_repo=self.cm_brigade_repo,
            cm_brigade_error_screen_repo=self.cm_brigade_error_screen_repo,
            processed_only=True,
        )
        return len(screens)

    # --- helpers -------------------------------------------------------------

    async def _report_items(self, repair: Repair, well_id: int | None) -> list[str]:
        # Загрузка сводок ``repair_id`` не проставляет — сводки ремонта берутся
        # и по ссылке, и по скважине с датами внутри ремонта.
        summaries = list(await self.summary_repo.list_by_repair_id(repair.id))
        if well_id is not None:
            end = repair.end_time or datetime.now()  # noqa: DTZ005
            seen = {summary.id for summary in summaries}
            summaries.extend(
                summary
                for summary in await self.summary_repo.list_by_well_ids_in_dates(
                    [well_id],
                    date_from=repair.start_time.date(),
                    date_to=end.date(),
                )
                if summary.id not in seen
            )
        return [
            str(item) for summary in summaries for item in (summary.shift_details or [])
        ]

    @staticmethod
    def _empty_block(reason: str, *, version: str) -> dict[str, Any]:
        return {
            "deviation_pct": None,
            "verdict": reason,
            "_version": version,
            "_source": None,
        }

    @staticmethod
    def _deviation_block(
        result: Any,  # noqa: ANN401 — AIProcessingResult
        *,
        version: str,
        source: int | str | None,
    ) -> dict[str, Any]:
        parsed = RepairKPICalculator._parsed(result)
        return {
            "deviation_pct": RepairKPICalculator._num(parsed, "deviation_pct"),
            "verdict": RepairKPICalculator._text(parsed, "verdict"),
            "_version": version,
            "_source": source,
        }

    @staticmethod
    def _reuse(
        prev: dict | None,
        *,
        version: str,
        source: int | str | None,
    ) -> dict | None:
        """Reuse a stored AI sub-verdict if source + prompt version are unchanged."""
        if (
            source is not None
            and isinstance(prev, dict)
            and prev.get("_version") == version
            and prev.get("_source") == source
            and prev.get("deviation_pct") is not None
        ):
            return prev
        return None

    async def _download_bytes(self, s3_key: str) -> bytes | None:
        try:
            buf = await self.storage.download_file(s3_key)
        except FileNotExistError:
            logger.warning("S3 object missing for KPI ПОР input: %s", s3_key)
            return None
        return buf.getvalue()

    @staticmethod
    def _pdf_to_text(payload: bytes) -> str | None:
        try:
            result = MarkItDown().convert_stream(
                BytesIO(payload),
                file_extension=".pdf",
            )
        except Exception:
            logger.exception("Failed to convert ПОР PDF to text.")
            return None
        text = (result.text_content or "").strip()
        return text or None

    @staticmethod
    def _parsed(row: Any) -> dict | None:  # noqa: ANN401
        result = getattr(row, "result", None)
        if not isinstance(result, dict):
            return None
        parsed = result.get("parsed")
        return parsed if isinstance(parsed, dict) else None

    @staticmethod
    def _num(source: dict | None, *keys: str) -> float | None:
        if not source:
            return None
        for key in keys:
            value = source.get(key)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                return float(value)
        return None

    @staticmethod
    def _text(source: dict | None, *keys: str) -> str | None:
        if not source:
            return None
        for key in keys:
            value = source.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        return None
