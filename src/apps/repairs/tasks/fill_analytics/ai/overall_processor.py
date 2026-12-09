# ruff: noqa: RUF001
"""LangGraph processor for the whole-repair analysis.

Consumes the per-item results (dynamogram-before, dynamogram-after, SPOs) and
brigade violation records for the repair interval, and produces one
aggregated verdict for the repair with a strict JSON schema.
"""

import json
from dataclasses import dataclass, field
from typing import Any

from langchain.messages import HumanMessage

from apps.repairs.models.repair import Repair

from .base import BaseAIProcessor


@dataclass(slots=True)
class OverallViolationDTO:
    timestamp: str
    description: str


@dataclass(slots=True)
class OverallProcessingInput:
    repair: Repair
    dynamogram_before_result: dict | None = None
    dynamogram_after_result: dict | None = None
    spo_results: list[dict] = field(default_factory=list)
    violations: list[OverallViolationDTO] = field(default_factory=list)
    # Способ добычи до и после ремонта (ШГН / ЭВН / УЭЦН / …); None — неизвестен
    lift_type_before: str | None = None
    lift_type_after: str | None = None
    # False — у такого способа добычи динамограмма не снимается (ЭВН и т.п.)
    dynamogram_before_applicable: bool = True
    dynamogram_after_applicable: bool = True


_OUTPUT_SCHEMA_HINT = {
    "score": "integer 0..100 — общая оценка ремонта",
    "good_points": ["строки — что сработало хорошо"],
    "risks_and_issues": ["строки — риски и замечания"],
    "attention_points": ["строки — на что обратить внимание"],
    "recommendations": ["строки — рекомендации"],
}


# Поля разбора динамограммы, которые видит общий вердикт. Сырые оценки модели
# (``*_estimate``) и параметры ГДИС в вердикт не идут: итоговые ``fill_pct`` и
# ``pump_efficiency_pct`` уже выбраны из них, а лишние числа модель подхватывала
# и называла в заключении цифры, которых нет на карточке динамограммы.
_DYNAMOGRAM_PROMPT_KEYS = (
    "state",
    "condition",
    "severity",
    "score",
    "verdict",
    "fill_pct",
    "pump_efficiency_pct",
    "observations",
    "issues",
    "recommendations",
)


def dynamogram_for_prompt(result: dict | None) -> dict | None:
    """Разбор динамограммы без сырых оценок и ГДИС — только то, что видит оператор."""
    if not isinstance(result, dict):
        return result
    parsed = result.get("parsed")
    source = parsed if isinstance(parsed, dict) else result
    return {key: source[key] for key in _DYNAMOGRAM_PROMPT_KEYS if key in source}


class OverallAIProcessor(BaseAIProcessor[OverallProcessingInput]):
    # v3: числа заполнения и КПД — только из fill_pct / pump_efficiency_pct.
    prompt_version: str = "v3"

    def _build_state(self, item: OverallProcessingInput) -> dict[str, Any]:
        summary = {
            "repair_id": item.repair.id,
            "repair_abai_id": item.repair.abai_id,
            "start_time": item.repair.start_time.isoformat(),
            "end_time": (
                item.repair.end_time.isoformat()
                if item.repair.end_time is not None
                else None
            ),
            "well": {
                "lift_type_before": item.lift_type_before,
                "lift_type_after": item.lift_type_after,
                "dynamogram_before_applicable": item.dynamogram_before_applicable,
                "dynamogram_after_applicable": item.dynamogram_after_applicable,
            },
            "dynamogram_before_result": dynamogram_for_prompt(
                item.dynamogram_before_result,
            ),
            "dynamogram_after_result": dynamogram_for_prompt(
                item.dynamogram_after_result,
            ),
            "spo_results": item.spo_results,
            "brigade_violations": {
                "count": len(item.violations),
                "items": [
                    {"timestamp": v.timestamp, "description": v.description}
                    for v in item.violations
                ],
            },
        }
        prompt = (
            "Ты — аналитик по ремонту скважин. На основании входных данных "
            "оцени ремонт и верни СТРОГО валидный JSON — без пояснений, без "
            "текста вокруг, без markdown-обёртки.\n\n"
            "Обязательные поля (все обязательны, списки могут быть пустыми):\n"
            "- score: целое число 0..100 (100 = идеальный ремонт).\n"
            "- good_points: список строк — что сработало хорошо "
            "(например: 'рост добычи после ремонта', 'ремонт завершён быстро').\n"
            "- risks_and_issues: список строк — риски и замечания "
            "(например: 'Динамограмма до ремонта — неполное заполнение насоса', "
            "'1 нарушение ТБ во время ремонта').\n"
            "- attention_points: список строк — на что обратить внимание "
            "(сомнительные моменты, требующие проверки инженером).\n"
            "- recommendations: список строк — что порекомендовать бригаде / "
            "инженеру.\n\n"
            "Правила:\n"
            "- Если из данных нельзя сделать вывод по какому-то пункту — не "
            "выдумывай, оставь список пустым.\n"
            "- Если во входе `brigade_violations.count > 0`, обязательно упомяни "
            "это в risks_and_issues с точным числом.\n"
            "- Если `well.dynamogram_before_applicable = false` (способ добычи до "
            "ремонта — ЭВН, УЭЦН, фонтан, насоса нет и т.п.), динамограмма до "
            "ремонта не снималась: НЕ указывай её отсутствие в risks_and_issues "
            "и attention_points и не рекомендуй её предоставлять. То же для "
            "`well.dynamogram_after_applicable` и динамограммы после ремонта.\n"
            "- Числа заполнения и КПД насоса бери ТОЛЬКО из `fill_pct` и "
            "`pump_efficiency_pct` в `dynamogram_before_result` / "
            "`dynamogram_after_result`, дословно. Других чисел заполнения и КПД "
            "не называй и не выдумывай; нет значения — не пиши число. Показатель "
            "называй «КПД», не сокращай иначе.\n"
            "- Пиши по-русски, коротко и по делу. Без вводных фраз.\n\n"
            "Схема ответа (пример):\n"
            f"{json.dumps(_OUTPUT_SCHEMA_HINT, ensure_ascii=False)}\n\n"
            "Входные данные:\n"
            f"{json.dumps(summary, ensure_ascii=False, default=str)}\n"
        )
        return {"messages": [HumanMessage(content=prompt)]}
