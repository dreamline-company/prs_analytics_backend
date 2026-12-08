from collections.abc import Sequence
from datetime import date, datetime, time

from sqlalchemy import func, or_, select, update

from apps.repairs.dto.internal.repair import CurrentRepairDTO, StartedRepairDTO
from apps.repairs.dto.internal.repositories.repair import (
    CreateRepairDTO,
    CreateRepairTypeDTO,
    UpdateRepairDTO,
    UpdateRepairTypeDTO,
)
from apps.repairs.models.repair import Repair, RepairType
from apps.wells.models.well import Well
from shared.repository.sqlalchemy import AsyncAlchemyRepository, QuerySpec


class RepairTypeRepository(
    AsyncAlchemyRepository[CreateRepairTypeDTO, UpdateRepairTypeDTO, RepairType],
):
    model = RepairType

    async def get_by_id(self, repair_type_id: int) -> RepairType | None:
        return await self.get_one(
            QuerySpec(
                filters=(RepairType.id == repair_type_id,),
            ),
        )

    async def get_by_abai_id(self, abai_id: int) -> RepairType | None:
        return await self.get_one(
            QuerySpec(
                filters=(RepairType.abai_id == abai_id,),
            ),
        )

    async def update_by_abai_id(
        self,
        abai_id: int,
        data: UpdateRepairTypeDTO,
    ) -> RepairType:
        return await self.update(
            data=data,
            filters=(RepairType.abai_id == abai_id,),
        )

    async def delete_by_id(self, repair_type_id: int) -> None:
        await self.delete(filters=(RepairType.id == repair_type_id,))

    async def list_by_ids(self, ids: Sequence[int]) -> Sequence[RepairType]:
        if not ids:
            return ()
        return await self.get_list(
            QuerySpec(filters=(RepairType.id.in_(ids),), order_by=(RepairType.id,)),
        )


class RepairRepository(
    AsyncAlchemyRepository[CreateRepairDTO, UpdateRepairDTO, Repair],
):
    model = Repair

    async def get_by_id(self, repair_id: int) -> Repair | None:
        return await self.get_one(
            QuerySpec(
                filters=(Repair.id == repair_id,),
            ),
        )

    async def get_by_abai_id(self, abai_id: int) -> Repair | None:
        return await self.get_one(
            QuerySpec(
                filters=(Repair.abai_id == abai_id,),
            ),
        )

    async def list_by_well_abai_id(self, well_id: int) -> Sequence[Repair]:
        return await self.get_list(
            QuerySpec(
                filters=(Repair.abai_well_id == well_id,),
                order_by=(Repair.start_time.desc(),),
            ),
        )

    async def list_current_by_abai_well_ids(
        self,
        abai_well_ids: Sequence[int],
        *,
        now: datetime,
    ) -> dict[int, CurrentRepairDTO]:
        """Идущий ремонт каждой скважины: начался и не закрыт.

        Связь идёт по ``abai_well_id``: ``Repair.well_id`` загрузчиком не
        заполняется. Если незакрытых ремонтов у скважины несколько, берётся
        начатый позже — старые почти всегда означают незакрытую запись, а не
        второй параллельный ремонт; DISTINCT ON оставляет от каждой скважины
        ровно одну строку. Название типа тянется тем же запросом, чтобы на
        матрицу НГДУ не приходилось по запросу на скважину.
        """
        if not abai_well_ids:
            return {}

        stmt = (
            select(Repair, RepairType.name_ru)
            .join(RepairType, RepairType.abai_id == Repair.repair_type_id, isouter=True)
            .where(
                Repair.abai_well_id.in_(abai_well_ids),
                Repair.is_open,
                Repair.start_time <= now,
            )
            .distinct(Repair.abai_well_id)
            .order_by(
                Repair.abai_well_id,
                Repair.start_time.desc(),
                Repair.abai_id.desc(),
            )
        )
        result = await self.session.execute(stmt)

        current: dict[int, CurrentRepairDTO] = {}
        for repair, type_name in result.all():
            dto = CurrentRepairDTO.model_validate(repair)
            dto.repair_type_name_ru = type_name
            current[repair.abai_well_id] = dto
        return current

    async def list_by_ids(self, repair_ids: Sequence[int]) -> Sequence[Repair]:
        if not repair_ids:
            return ()
        return await self.get_list(
            QuerySpec(filters=(Repair.id.in_(repair_ids),)),
        )

    async def find_covering_date(
        self,
        well_id: int,
        target_date: date,
    ) -> Repair | None:
        day_start = datetime.combine(target_date, time.min)
        day_end = datetime.combine(target_date, time.max)
        rs = await self.get_list(
            QuerySpec(
                filters=(
                    Repair.well_id == well_id,
                    Repair.abai_deleted_at.is_(None),
                    Repair.start_time <= day_end,
                    or_(Repair.end_time.is_(None), Repair.end_time >= day_start),
                ),
                order_by=(Repair.start_time.desc(),),
                limit=1,
            ),
        )
        return rs[0] if rs else None

    async def list_covering_range(
        self,
        well_ids: Sequence[int],
        abai_well_ids: Sequence[int],
        *,
        date_from: date,
        date_to: date,
    ) -> Sequence[Repair]:
        """Ремонты этих скважин, пересекающие интервал [date_from, date_to].

        Батчевый аналог ``find_covering_date`` — один запрос вместо запроса на
        каждую сводку. Скважина ищется по обоим ключам: ``Repair.well_id``
        загрузчиком не заполняется, реальная связь живёт в ``abai_well_id``.
        """
        if not well_ids and not abai_well_ids:
            return ()

        range_start = datetime.combine(date_from, time.min)
        range_end = datetime.combine(date_to, time.max)
        return await self.get_list(
            QuerySpec(
                filters=(
                    or_(
                        Repair.well_id.in_(well_ids),
                        Repair.abai_well_id.in_(abai_well_ids),
                    ),
                    Repair.abai_deleted_at.is_(None),
                    Repair.start_time <= range_end,
                    or_(Repair.end_time.is_(None), Repair.end_time >= range_start),
                ),
                order_by=(Repair.start_time.desc(),),
            ),
        )

    async def count_by_well_abai_ids_since(
        self,
        abai_well_ids: Sequence[int],
        *,
        since: datetime,
    ) -> dict[int, int]:
        if not abai_well_ids:
            return {}
        stmt = (
            select(Repair.abai_well_id, func.count(Repair.id))
            .where(
                Repair.abai_well_id.in_(abai_well_ids),
                Repair.start_time >= since,
            )
            .group_by(Repair.abai_well_id)
        )
        result = await self.session.execute(stmt)
        return {row[0]: row[1] for row in result.all()}

    async def list_with_type_by_well_abai_ids(
        self,
        abai_well_ids: Sequence[int],
        *,
        since: datetime | None = None,
    ) -> list[tuple[Repair, str | None]]:
        """Ремонты скважин с названием вида работ — для расчёта МРП.

        Удалённые в ABAI (``abai_deleted_at``) не берутся: их там уже нет, а
        запись осталась лишь ради привязанной аналитики. ``since`` отсекает
        ремонты, закончившиеся раньше этой даты; незакрытые остаются.
        """
        if not abai_well_ids:
            return []
        stmt = (
            select(Repair, RepairType.name_ru)
            .join(RepairType, RepairType.abai_id == Repair.repair_type_id, isouter=True)
            .where(
                Repair.abai_well_id.in_(abai_well_ids),
                Repair.abai_deleted_at.is_(None),
            )
            .order_by(Repair.abai_well_id, Repair.start_time, Repair.id)
        )
        if since is not None:
            stmt = stmt.where(or_(Repair.end_time.is_(None), Repair.end_time >= since))
        result = await self.session.execute(stmt)
        return [(repair, type_name) for repair, type_name in result.all()]

    async def list_active_by_well_abai_ids(
        self,
        abai_well_ids: Sequence[int],
    ) -> Sequence[Repair]:
        if not abai_well_ids:
            return ()
        return await self.get_list(
            QuerySpec(
                filters=(
                    Repair.abai_well_id.in_(abai_well_ids),
                    Repair.is_open,
                ),
                order_by=(Repair.start_time.desc(),),
            ),
        )

    async def list_finished_since(
        self,
        abai_well_ids: Sequence[int],
        *,
        since: datetime,
    ) -> Sequence[Repair]:
        """Завершённые ремонты скважин, закончившиеся не раньше ``since``.

        Сначала самые поздние по окончанию: первый ремонт скважины — последний.
        """
        if not abai_well_ids:
            return ()
        return await self.get_list(
            QuerySpec(
                filters=(
                    Repair.abai_well_id.in_(abai_well_ids),
                    Repair.abai_deleted_at.is_(None),
                    Repair.end_time.is_not(None),
                    Repair.end_time >= since,
                ),
                order_by=(Repair.end_time.desc(),),
            ),
        )

    async def list_by_repair_type_id(self, repair_type_id: int) -> Sequence[Repair]:
        return await self.get_list(
            QuerySpec(
                filters=(Repair.repair_type_id == repair_type_id,),
                order_by=(Repair.start_time,),
            ),
        )

    async def update_by_id(self, repair_id: int, data: UpdateRepairDTO) -> Repair:
        return await self.update(
            data=data,
            filters=(Repair.id == repair_id,),
        )

    async def update_by_abai_id(self, abai_id: int, data: UpdateRepairDTO) -> Repair:
        return await self.update(
            data=data,
            filters=(Repair.abai_id == abai_id,),
        )

    async def delete_by_id(self, repair_id: int) -> None:
        await self.delete(filters=(Repair.id == repair_id,))

    async def list_abai_ids_without_abai_repair_type(self) -> list[int]:
        rows = await self.session.execute(
            select(Repair.abai_id)
            .where(Repair.abai_repair_type_id.is_(None))
            .order_by(Repair.abai_id),
        )
        return list(rows.scalars())

    async def set_abai_repair_type(
        self,
        abai_ids: Sequence[int],
        abai_repair_type_id: int,
    ) -> None:
        if not abai_ids:
            return
        await self.session.execute(
            update(Repair)
            .where(Repair.abai_id.in_(abai_ids))
            .values(abai_repair_type_id=abai_repair_type_id),
        )

    async def list_existing_abai_ids(
        self,
        abai_ids: Sequence[int],
        *,
        chunk_size: int = 1000,
    ) -> set[int]:
        """Какие из ``abai_ids`` уже есть у нас."""
        existing: set[int] = set()
        for start in range(0, len(abai_ids), chunk_size):
            result = await self.session.execute(
                select(Repair.abai_id).where(
                    Repair.abai_id.in_(abai_ids[start : start + chunk_size]),
                ),
            )
            existing.update(result.scalars())
        return existing

    async def list_started_by_abai_ids(
        self,
        abai_ids: Sequence[int],
    ) -> list[StartedRepairDTO]:
        """Ремонты по ``abai_id`` с нашим id, скважиной и видом работ — для
        уведомления о начале ремонта сразу после загрузки."""
        if not abai_ids:
            return []
        stmt = (
            select(
                Repair.id,
                Repair.abai_id,
                Repair.start_time,
                Repair.abai_repair_type_id,
                RepairType.name_ru.label("repair_type_name_ru"),
                Well.id.label("well_id"),
                Well.name.label("well_name"),
            )
            .join(RepairType, RepairType.abai_id == Repair.repair_type_id, isouter=True)
            .join(Well, Well.abai_id == Repair.abai_well_id, isouter=True)
            .where(Repair.abai_id.in_(list(abai_ids)))
            .order_by(Repair.abai_id.asc())
        )
        result = await self.session.execute(stmt)
        return [StartedRepairDTO.model_validate(dict(row)) for row in result.mappings()]

    async def get_last_by_abai_id(self) -> Repair | None:
        rs = await self.get_list(
            spec=QuerySpec(order_by=(Repair.abai_id.desc(),), limit=1),
        )
        return rs[0] if rs else None
