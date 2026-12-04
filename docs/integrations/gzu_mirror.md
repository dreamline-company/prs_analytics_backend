# ГЗУ: памятка

> **Статус на 04.12.2026:** зеркало ГЗУ — PR #59 (слит 03.11.2026).

**Что есть.** Привязка скважин к ГЗУ с номером отвода. Это зеркало ABAI в нашей БД (`prs`), выкачено 03.11.2026.

| Таблица | Что хранит | Ключ и связи |
|---|---|---|
| `wells_tech_type` | Типы объектов. ГЗУ — `code = 'GMS'` | `abai_id` |
| `wells_tech` | Объекты (ГЗУ, ГУ, КНС, ВРП…) | `abai_id`, `abai_tech_type_id` → `wells_tech_type.abai_id` |
| `wells_tech_history` | Названия объектов по периодам («ГЗУ-28_VMB») и родитель | `abai_tech_id` → `wells_tech.abai_id`; `abai_parent_id` без FK |
| `wells_well_tech` | Привязки скважин к объектам; `tap` — номер отвода | `abai_well_id` → `wells_well.abai_id`, `abai_tech_id` → `wells_tech.abai_id` |

**Обновление.** Celery-задача `wells.tech.sync` раз в сутки в 05:20 полностью сверяет зеркало с ABAI. Вручную:
`cd src && python -m apps.wells.tasks.load_tech.load_tech [--dry-run]`.
Код: `apps/wells/models/tech.py`, `apps/wells/tasks/load_tech/`, модели ABAI — в `shared/integrations/abai/models.py`.

**Правила запросов.**
- Действующая запись: `current_date BETWEEN dbeg AND dend`. Открытый период — `dend` = 3333-12-31 у привязок и 9999-12-31 у названий. NULL в датах нет.
- Название ГЗУ берите из `wells_tech_history` на ту же дату.
- **Всегда фильтруйте по статусу скважины.** ABAI не закрывает привязку при ликвидации и консервации. Берите текущий статус из `wells_well_status` с кодом `WRK` или `PEXP`, либо наше состояние из `wells_well_state` (`ended_at IS NULL`).

**Подвохи.**
- На одном отводе бывает две скважины. Чаще это старая ликвидированная и новая, но среди работающих тоже есть 64 таких отвода (пример — ГЗУ-28_VMB, отвод 1).
- У 1 150 привязок нет номера отвода, вероятно, это ВРП и КНС (по типам не проверено). 9 привязок к объектам, которых нет в ABAI, не загружены.
- Типы «АГЗУ» (`AGMS`) и «ЗУ» (`MS`) есть в справочнике, но текущих привязок к ним нет: все установки записаны как ГЗУ.
- Родитель (ГУ) заполнен только у 111 объектов.
- Замеры дебита к ГЗУ не привязаны. В ЦИТС колонки `telemetry_well.gzu` и `otvod` пусты, в `meas_liq` ABAI установки нет. Сопоставляйте через `wells_well_tech` на дату замера.

**Объёмы.** 30 типов, 435 объектов, 6 226 привязок. Около 3 000 скважин на 267 ГЗУ, обычно до 14 отводов на установку. Всё вместе — около 3 МБ.

**ГЗУ скважины:**
```sql
SELECT w.name, h.name_ru AS gzu, wt.tap, wt.dbeg
FROM wells_well_tech wt
JOIN wells_well w ON w.abai_id = wt.abai_well_id
JOIN wells_tech t ON t.abai_id = wt.abai_tech_id
JOIN wells_tech_type tt ON tt.abai_id = t.abai_tech_type_id AND tt.code = 'GMS'
JOIN wells_tech_history h ON h.abai_tech_id = t.abai_id
                         AND current_date BETWEEN h.dbeg AND h.dend
WHERE w.name = 'VMB_0629'
  AND current_date BETWEEN wt.dbeg AND wt.dend;
```

**Состав ГЗУ, только работающие скважины:**
```sql
SELECT wt.tap, w.name
FROM wells_well_tech wt
JOIN wells_tech_history h ON h.abai_tech_id = wt.abai_tech_id
                         AND current_date BETWEEN h.dbeg AND h.dend
JOIN wells_well w ON w.abai_id = wt.abai_well_id
JOIN LATERAL (
    SELECT s.status FROM wells_well_status s
    WHERE s.abai_well_id = wt.abai_well_id
    ORDER BY s.dbeg DESC LIMIT 1
) cs ON true
JOIN wells_well_status_type st ON st.abai_id = cs.status AND st.code IN ('WRK', 'PEXP')
WHERE h.name_ru = 'ГЗУ-28_VMB'
  AND current_date BETWEEN wt.dbeg AND wt.dend
ORDER BY wt.tap;
```
