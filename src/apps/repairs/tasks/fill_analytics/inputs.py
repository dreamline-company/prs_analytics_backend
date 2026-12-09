"""Входы аналитики ремонта и их отпечаток.

Данные приходят асинхронно из разных добытчиков, поэтому общий вердикт и KPI
пересчитываются не «один раз», а при каждом изменении набора входов:
динамограмм до/после, закрытых замеров СПО (с их объёмом) и файлов ПОР/акта.
Отпечаток хранится рядом с вердиктом; совпал — LLM не дёргаем.
"""

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from apps.repairs.models.docs import RepairDoc
from apps.wells.models.dynamogram import Dynamogram
from apps.wells.models.spo import SPO


def inputs_fingerprint(
    *,
    before_id: int | None,
    after_id: int | None,
    spo_revisions: Mapping[int, int | None],
    por_file_id: int | None,
    act_file_id: int | None,
) -> str:
    payload = {
        "before": before_id,
        "after": after_id,
        "spo": sorted((int(spo_id), size) for spo_id, size in spo_revisions.items()),
        "por": por_file_id,
        "act": act_file_id,
    }
    encoded = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def overall_fingerprint(
    base: str,
    *,
    end_time: datetime | None,
    violations: Sequence[tuple[str, str]],
    spo_ai_outcomes: Mapping[int, tuple[str, str | None]],
    dynamogram_ai: Mapping[str, tuple[str | None, str | None, str | None]]
    | None = None,
) -> str:
    """Отпечаток входов общего вердикта: базовый + то, что тоже идёт в промпт.

    Помимо динамограмм/СПО/документов вердикт зависит от:
      * закрытия ремонта — ``end_time`` есть в промпте, вердикт по открытому
        ремонту после закрытия должен пересчитаться;
      * нарушений бригады из CM — модель обязана назвать их число;
      * исхода AI-разбора каждого СПО — упавший разбор исключается из входов,
        и когда он позже удаётся, вердикт должен обновиться;
      * AI-разбора динамограмм до/после (статус, версия промпта, время): цифры
        заполнения и КПД идут в вердикт, и после пересчёта динамограмм вердикт
        со старыми цифрами расходился с карточками (было 45→85, стало 60→90).
    """
    payload = {
        "base": base,
        "end": end_time.isoformat() if end_time is not None else None,
        "violations": sorted(violations),
        "spo_ai": sorted(
            (int(spo_id), list(outcome)) for spo_id, outcome in spo_ai_outcomes.items()
        ),
    }
    # Ключ добавляется только когда он есть: отпечатки прежних вердиктов без
    # динамограмм (ЭВН и т.п.) не меняются.
    if dynamogram_ai:
        payload["dynamogram_ai"] = {
            side: list(outcome) for side, outcome in sorted(dynamogram_ai.items())
        }
    encoded = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


@dataclass(slots=True)
class RepairInputs:
    before: Dynamogram | None
    after: Dynamogram | None
    doc: RepairDoc | None
    # СПО скважины в окне ремонта по возрастанию времени снимка.
    spos: list[SPO]
    # Замеры, которые прибор уже не пишет: только их отдаём LLM.
    closed_spo_ids: frozenset[int]

    @property
    def primary_spo(self) -> SPO | None:
        return self.spos[0] if self.spos else None

    @property
    def closed_spos(self) -> list[SPO]:
        return [spo for spo in self.spos if spo.id in self.closed_spo_ids]

    @property
    def primary_spo_closed(self) -> bool:
        primary = self.primary_spo
        return primary is not None and primary.id in self.closed_spo_ids

    def fingerprint(self) -> str:
        return inputs_fingerprint(
            before_id=self.before.id if self.before else None,
            after_id=self.after.id if self.after else None,
            spo_revisions={spo.id: spo.raw_size for spo in self.closed_spos},
            por_file_id=self.doc.por_file_id if self.doc else None,
            act_file_id=self.doc.act_file_id if self.doc else None,
        )
