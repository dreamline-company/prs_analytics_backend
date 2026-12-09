"""Общий вердикт ремонта не расходится с карточками динамограмм."""

from __future__ import annotations

from apps.repairs.tasks.fill_analytics.ai.overall_processor import (
    OverallAIProcessor,
    OverallProcessingInput,
    dynamogram_for_prompt,
)
from apps.repairs.tasks.fill_analytics.inputs import overall_fingerprint

BASE = "abc"
OLD = ("completed", "v2", "2026-09-15T16:00:00")
NEW = ("completed", "v3", "2026-10-29T05:11:43")


def _fingerprint(**dynamogram_ai: tuple[str | None, str | None, str | None]) -> str:
    return overall_fingerprint(
        BASE,
        end_time=None,
        violations=[],
        spo_ai_outcomes={},
        dynamogram_ai=dynamogram_ai or None,
    )


def test_fingerprint_changes_when_dynamograms_are_reanalysed() -> None:
    before_rerun = _fingerprint(before=OLD, after=OLD)
    after_rerun = _fingerprint(before=NEW, after=NEW)

    assert before_rerun != after_rerun


def test_fingerprint_is_stable_for_the_same_outcomes() -> None:
    assert _fingerprint(before=NEW, after=NEW) == _fingerprint(after=NEW, before=NEW)


def test_fingerprint_without_dynamograms_is_unchanged() -> None:
    plain = overall_fingerprint(
        BASE,
        end_time=None,
        violations=[],
        spo_ai_outcomes={},
    )

    assert _fingerprint() == plain


def test_prompt_keeps_final_numbers_and_drops_raw_estimates() -> None:
    stored = {
        "parsed": {
            "state": "underfill",
            "verdict": "Недостаточный приток",
            "fill_pct": 50.0,
            "fill_pct_estimate": 60.0,
            "pump_efficiency_pct": 45.0,
            "pump_efficiency_pct_estimate": 55.0,
            "gdis": {"fill_coef": 0.6},
        },
    }

    result = dynamogram_for_prompt(stored)

    assert result == {
        "state": "underfill",
        "verdict": "Недостаточный приток",
        "fill_pct": 50.0,
        "pump_efficiency_pct": 45.0,
    }


def test_prompt_without_dynamogram_stays_empty() -> None:
    assert dynamogram_for_prompt(None) is None


def test_overall_prompt_tells_model_to_use_only_final_numbers() -> None:
    item = OverallProcessingInput.__new__(OverallProcessingInput)
    item.repair = type(
        "R",
        (),
        {
            "id": 1,
            "abai_id": 1,
            "start_time": __import__("datetime").datetime(2026, 6, 21),
            "end_time": None,
        },
    )()
    item.dynamogram_before_result = {"fill_pct": 65.0, "fill_pct_estimate": 40.0}
    item.dynamogram_after_result = None
    item.spo_results = []
    item.violations = []
    item.lift_type_before = item.lift_type_after = None
    item.dynamogram_before_applicable = item.dynamogram_after_applicable = True

    processor = object.__new__(OverallAIProcessor)
    prompt = processor._build_state(item)["messages"][0].content

    assert "ТОЛЬКО из `fill_pct`" in prompt
    assert "fill_pct_estimate" not in prompt
    assert OverallAIProcessor.prompt_version == "v3"
