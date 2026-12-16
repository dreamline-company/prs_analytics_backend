from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import and_, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from apps.detectors.dto.internal.repositories.incident import (
    CreateDetectorCursorDTO,
    CreateDetectorDTO,
    IncidentStateDTO,
    OpenIncidentDTO,
    UpdateDetectorCursorDTO,
    UpdateDetectorDTO,
    UpdateIncidentDTO,
)
from apps.detectors.models.incident import (
    CLOSE_REASON_RECOVERED,
    INCIDENT_LEVEL_ALARM,
    INCIDENT_STATUS_ACTIVE,
    INCIDENT_STATUS_NORMALIZED,
    Detector,
    DetectorCursor,
    DetectorIncident,
)
from apps.detectors.models.verification import (
    FALSE_SIGNAL_REASONS,
    VERDICT_FALSE_ALARM,
    VERDICT_NOT_CONFIRMED,
    VERDICT_PENDING,
    DetectorVerification,
)
from apps.telemetry.models.sdmo import SdmoStation
from apps.wells.models.well import Well
from shared.repository.sqlalchemy import AsyncAlchemyRepository, QuerySpec

# Что upsert и закрытие возвращают (RETURNING): по ним раннеры строят
# уведомления, не перечитывая эпизод.
_STATE_COLUMNS = (
    DetectorIncident.id,
    DetectorIncident.detector_code,
    DetectorIncident.well_id,
    DetectorIncident.entity_id,
    DetectorIncident.level,
    DetectorIncident.status,
    DetectorIncident.opened_at,
    DetectorIncident.detected_at,
    DetectorIncident.escalated_at,
    DetectorIncident.normalized_at,
    DetectorIncident.close_reason,
    DetectorIncident.payload,
)


class DetectorRepository(
    AsyncAlchemyRepository[CreateDetectorDTO, UpdateDetectorDTO, Detector],
):
    model = Detector

    async def get_by_code(self, code: str) -> Detector | None:
        return await self.get_one(QuerySpec(filters=(Detector.code == code,)))

    async def list_enabled_by_source(self, source: str) -> Sequence[Detector]:
        return await self.get_list(
            QuerySpec(
                filters=(Detector.source == source, Detector.enabled.is_(True)),
                order_by=(Detector.code,),
            ),
        )


class DetectorIncidentRepository(
    AsyncAlchemyRepository[OpenIncidentDTO, UpdateIncidentDTO, DetectorIncident],
):
    model = DetectorIncident

    async def get_active(
        self,
        *,
        detector_code: str,
        well_id: int,
        reason_code: str,
    ) -> DetectorIncident | None:
        return await self.get_one(
            QuerySpec(
                filters=(
                    DetectorIncident.detector_code == detector_code,
                    DetectorIncident.well_id == well_id,
                    DetectorIncident.reason_code == reason_code,
                    DetectorIncident.status == INCIDENT_STATUS_ACTIVE,
                ),
            ),
        )

    async def get_by_opened(
        self,
        *,
        detector_code: str,
        well_id: int,
        reason_code: str,
        opened_at: datetime,
    ) -> DetectorIncident | None:
        """Эпизод с этим детерминированным opened_at (любой статус).

        opened_at считается из границ корзин, поэтому повторная обработка той
        же истории даёт то же значение — по нему распознаётся уже записанный
        (в т.ч. закрытый) эпизод при перечитывании истории.
        """
        return await self.get_one(
            QuerySpec(
                filters=(
                    DetectorIncident.detector_code == detector_code,
                    DetectorIncident.well_id == well_id,
                    DetectorIncident.reason_code == reason_code,
                    DetectorIncident.opened_at == opened_at,
                ),
            ),
        )

    async def upsert_active(self, data: OpenIncidentDTO) -> IncidentStateDTO:
        """Открыть эпизод или обновить существующий активный — один оператор.

        Конфликт по частичному уникальному индексу (активный эпизод уже есть)
        превращает INSERT в UPDATE:
          - last_seen_at двигается вперёд (не назад — на случай гонки);
          - level только повышается (alarm не деградирует в warning);
          - escalated_at ставится один раз (первая эскалация);
          - opened_at/detected_at исходного эпизода сохраняются.

        Возвращает эпизод после записи (id, уровень, payload) — для уведомлений.
        """
        stmt = pg_insert(DetectorIncident).values(
            detector_code=data.detector_code,
            well_id=data.well_id,
            entity_id=data.entity_id,
            reason_code=data.reason_code,
            level=data.level,
            status=INCIDENT_STATUS_ACTIVE,
            opened_at=data.opened_at,
            detected_at=data.detected_at,
            last_seen_at=data.last_seen_at,
            escalated_at=data.escalated_at,
            config_version=data.config_version,
            payload=data.payload,
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=["detector_code", "well_id", "reason_code"],
            index_where=text("status = 'active'"),
            set_={
                "last_seen_at": func.greatest(
                    DetectorIncident.last_seen_at,
                    stmt.excluded.last_seen_at,
                ),
                "level": func.coalesce(
                    func.nullif(DetectorIncident.level, "warning"),
                    stmt.excluded.level,
                ),
                "escalated_at": func.coalesce(
                    DetectorIncident.escalated_at,
                    stmt.excluded.escalated_at,
                ),
                "payload": stmt.excluded.payload,
                "updated_at": func.now(),
            },
        ).returning(*_STATE_COLUMNS)
        row = (await self.session.execute(stmt)).one()
        return IncidentStateDTO.model_validate(row, from_attributes=True)

    async def list_active_well_ids(
        self,
        *,
        detector_code: str,
        reason_code: str,
    ) -> list[int]:
        """Скважины с активным эпизодом сигнала правила."""
        result = await self.session.execute(
            select(DetectorIncident.well_id).where(
                DetectorIncident.detector_code == detector_code,
                DetectorIncident.reason_code == reason_code,
                DetectorIncident.status == INCIDENT_STATUS_ACTIVE,
            ),
        )
        return list(result.scalars().all())

    async def normalize(
        self,
        *,
        detector_code: str,
        well_id: int,
        reason_code: str,
        normalized_at: datetime,
        close_reason: str = CLOSE_REASON_RECOVERED,
    ) -> IncidentStateDTO | None:
        """Закрыть активный эпизод; вернуть его после закрытия (None — не было)."""
        result = await self.session.execute(
            update(DetectorIncident)
            .where(
                DetectorIncident.detector_code == detector_code,
                DetectorIncident.well_id == well_id,
                DetectorIncident.reason_code == reason_code,
                DetectorIncident.status == INCIDENT_STATUS_ACTIVE,
            )
            .values(
                status=INCIDENT_STATUS_NORMALIZED,
                normalized_at=normalized_at,
                close_reason=close_reason,
            )
            .returning(*_STATE_COLUMNS),
        )
        row = result.one_or_none()
        if row is None:
            return None
        return IncidentStateDTO.model_validate(row, from_attributes=True)

    async def list_by_well_id(  # noqa: PLR0913
        self,
        *,
        well_id: int,
        detector_code: str | None = None,
        reason_code: str | None = None,
        status: str | None = None,
        level: str | None = None,
        verdict: str | None = None,
        opened_from: datetime | None = None,
        opened_to: datetime | None = None,
        limit: int | None = None,
        offset: int | None = None,
    ) -> Sequence[DetectorIncident]:
        """Эпизоды скважины для выгрузки: свежие сверху, фильтры опциональны.

        Порядок обратный ``list_active_by_well_id``: там нужен таймлайн, здесь —
        лента, где актуальное читают первым. ``verdict`` — отметка проверки;
        «pending» включает и эпизоды, которые ещё не проверялись.
        """
        filters = [DetectorIncident.well_id == well_id]
        if verdict is not None:
            checked = select(DetectorVerification.incident_id).where(
                DetectorVerification.incident_id == DetectorIncident.id,
            )
            if verdict == VERDICT_PENDING:
                filters.append(
                    or_(
                        ~checked.exists(),
                        checked.where(
                            DetectorVerification.verdict == VERDICT_PENDING,
                        ).exists(),
                    ),
                )
            else:
                filters.append(
                    checked.where(DetectorVerification.verdict == verdict).exists(),
                )
        if detector_code is not None:
            filters.append(DetectorIncident.detector_code == detector_code)
        if reason_code is not None:
            filters.append(DetectorIncident.reason_code == reason_code)
        if status is not None:
            filters.append(DetectorIncident.status == status)
        if level is not None:
            filters.append(DetectorIncident.level == level)
        if opened_from is not None:
            filters.append(DetectorIncident.opened_at >= opened_from)
        if opened_to is not None:
            filters.append(DetectorIncident.opened_at <= opened_to)

        return await self.get_list(
            QuerySpec(
                filters=tuple(filters),
                # id вторым ключом: у эпизодов разных правил opened_at совпадает
                # (обе границы суточные), без него порядок между страницами плывёт.
                order_by=(
                    DetectorIncident.opened_at.desc(),
                    DetectorIncident.id.desc(),
                ),
                limit=limit,
                offset=offset,
            ),
        )

    async def count_by_detector_since(
        self,
        *,
        well_id: int,
        opened_from: datetime,
    ) -> dict[str, tuple[int, int]]:
        """Эпизоды скважины, открытые с ``opened_from``, по правилам.

        Значение — (всего эпизодов, из них проверка признала ложными). Отдельно
        от ленты ``list_by_well_id``: та режется лимитом, а счётчик должен быть
        честным.
        """
        # «Ложный сигнал» — как ``is_false_signal``: не подтверждено, потому
        # что момент/нефть вернулись (или старая отметка «ложная»).
        false_alarms = func.count(DetectorVerification.id).filter(
            or_(
                DetectorVerification.verdict == VERDICT_FALSE_ALARM,
                and_(
                    DetectorVerification.verdict == VERDICT_NOT_CONFIRMED,
                    DetectorVerification.reason.in_(FALSE_SIGNAL_REASONS),
                ),
            ),
        )
        stmt = (
            select(
                DetectorIncident.detector_code,
                func.count(DetectorIncident.id),
                false_alarms,
            )
            .outerjoin(
                DetectorVerification,
                DetectorVerification.incident_id == DetectorIncident.id,
            )
            .where(
                DetectorIncident.well_id == well_id,
                DetectorIncident.opened_at >= opened_from,
            )
            .group_by(DetectorIncident.detector_code)
        )
        result = await self.session.execute(stmt)
        return {code: (int(total), int(false)) for code, total, false in result.all()}

    async def list_active_by_well_id(
        self,
        well_id: int,
    ) -> Sequence[DetectorIncident]:
        return await self.get_list(
            QuerySpec(
                filters=(
                    DetectorIncident.well_id == well_id,
                    DetectorIncident.status == INCIDENT_STATUS_ACTIVE,
                ),
                order_by=(DetectorIncident.opened_at,),
            ),
        )

    async def list_active_by_well_ids(
        self,
        well_ids: Sequence[int],
    ) -> Sequence[DetectorIncident]:
        """Активные эпизоды сразу по списку скважин — один запрос на матрицу."""
        if not well_ids:
            return ()
        return await self.get_list(
            QuerySpec(
                filters=(
                    DetectorIncident.well_id.in_(well_ids),
                    DetectorIncident.status == INCIDENT_STATUS_ACTIVE,
                ),
                order_by=(DetectorIncident.well_id, DetectorIncident.opened_at),
            ),
        )

    async def count_active_alarms(self) -> int:
        result = await self.session.execute(
            select(func.count()).where(
                DetectorIncident.status == INCIDENT_STATUS_ACTIVE,
                DetectorIncident.level == INCIDENT_LEVEL_ALARM,
            ),
        )
        return int(result.scalar_one())

    async def list_for_ngdu_sheet(
        self,
        *,
        detector_code: str,
        abai_ngdu_id: int,
        opened_before: datetime,
        normalized_since: datetime,
        well_name_prefixes: Sequence[str] | None = None,
    ) -> Sequence[DetectorIncident]:
        """Кандидаты в суточную ведомость НГДУ.

        Принадлежность НГДУ — через станцию СДМО эпизода (``entity_id``): R2 и
        R9 считаются по её ленте, и НГДУ у неё тот, из чьей базы она пришла.
        У эпизодов без станции (R10 — по замерам ЦИТС) НГДУ лежит в payload.
        ``well_name_prefixes`` — месторождения как префиксы имени скважины
        (``BLG`` в ``BLG_0177``); код станции для этого не годится, он бывает
        другим (``MLD_2631`` у скважины ``VMB_2631``). Окно широкое — точное
        состояние «на дату» выводится на чтении.
        """
        filters = [
            DetectorIncident.detector_code == detector_code,
            or_(
                SdmoStation.abai_ngdu_id == abai_ngdu_id,
                and_(
                    DetectorIncident.entity_id.is_(None),
                    DetectorIncident.payload["abai_ngdu_id"].as_integer()
                    == abai_ngdu_id,
                ),
            ),
            DetectorIncident.opened_at < opened_before,
            or_(
                DetectorIncident.normalized_at.is_(None),
                DetectorIncident.normalized_at >= normalized_since,
            ),
        ]
        stmt = select(DetectorIncident).outerjoin(
            SdmoStation,
            SdmoStation.id == DetectorIncident.entity_id,
        )
        if well_name_prefixes is not None:
            stmt = stmt.join(Well, Well.id == DetectorIncident.well_id)
            filters.append(
                or_(
                    *(Well.name.like(f"{prefix}\\_%") for prefix in well_name_prefixes),
                ),
            )
        stmt = stmt.where(*filters).order_by(
            DetectorIncident.opened_at.desc(),
            DetectorIncident.id.desc(),
        )
        result = await self.session.execute(stmt)
        return result.scalars().all()

    async def list_history_by_well_ids(
        self,
        *,
        detector_code: str,
        well_ids: Sequence[int],
        opened_since: datetime,
        opened_before: datetime,
    ) -> Sequence[DetectorIncident]:
        """Эпизоды правила по скважинам за окно — для пометки «повторно»."""
        if not well_ids:
            return ()
        return await self.get_list(
            QuerySpec(
                filters=(
                    DetectorIncident.detector_code == detector_code,
                    DetectorIncident.well_id.in_(well_ids),
                    DetectorIncident.opened_at >= opened_since,
                    DetectorIncident.opened_at < opened_before,
                ),
                order_by=(
                    DetectorIncident.opened_at.desc(),
                    DetectorIncident.id.desc(),
                ),
            ),
        )

    async def list_well_ids_seen_since(
        self,
        *,
        detector_code: str,
        seen_since: datetime,
        opened_before: datetime,
    ) -> list[int]:
        """Скважины, у которых эпизод правила открыт до ``opened_before`` и был
        активен не раньше ``seen_since`` (по ``last_seen_at``)."""
        result = await self.session.execute(
            select(DetectorIncident.well_id)
            .where(
                DetectorIncident.detector_code == detector_code,
                DetectorIncident.opened_at < opened_before,
                DetectorIncident.last_seen_at >= seen_since,
            )
            .distinct(),
        )
        return list(result.scalars().all())

    async def list_opened_between(
        self,
        *,
        detector_code: str,
        opened_since: datetime,
        opened_before: datetime,
    ) -> Sequence[DetectorIncident]:
        """Эпизоды правила, открытые в [opened_since, opened_before)."""
        return await self.get_list(
            QuerySpec(
                filters=(
                    DetectorIncident.detector_code == detector_code,
                    DetectorIncident.opened_at >= opened_since,
                    DetectorIncident.opened_at < opened_before,
                ),
                order_by=(DetectorIncident.opened_at.asc(), DetectorIncident.id.asc()),
            ),
        )


class DetectorCursorRepository(
    AsyncAlchemyRepository[
        CreateDetectorCursorDTO,
        UpdateDetectorCursorDTO,
        DetectorCursor,
    ],
):
    model = DetectorCursor

    async def get_map(
        self,
        detector_code: str,
        entity_ids: Sequence[int] | None = None,
    ) -> dict[int, DetectorCursor]:
        filters = [DetectorCursor.detector_code == detector_code]
        if entity_ids is not None:
            filters.append(DetectorCursor.entity_id.in_(entity_ids))
        rows = await self.get_list(QuerySpec(filters=tuple(filters)))
        return {row.entity_id: row for row in rows}

    async def upsert(
        self,
        *,
        detector_code: str,
        entity_id: int,
        last_event_at: datetime,
        last_run_at: datetime,
    ) -> None:
        stmt = pg_insert(DetectorCursor).values(
            detector_code=detector_code,
            entity_id=entity_id,
            last_event_at=last_event_at,
            last_run_at=last_run_at,
        )
        stmt = stmt.on_conflict_do_update(
            constraint="uq_detectors_cursor_detector_code_entity_id",
            set_={
                "last_event_at": func.greatest(
                    DetectorCursor.last_event_at,
                    stmt.excluded.last_event_at,
                ),
                "last_run_at": stmt.excluded.last_run_at,
                "updated_at": func.now(),
            },
        )
        await self.session.execute(stmt)
