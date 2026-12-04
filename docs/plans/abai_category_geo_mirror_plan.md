# План: зеркало категорий и горизонтов скважин из ABAI

> **Статус на 04.12.2026:** реализовано — PR #75 (слит 16.11.2026).

Состояние на 16.11.2026. Разведка источника — [abai_well_category_geo.md](../integrations/abai_well_category_geo.md).

## Цель и границы

Копировать к себе пять таблиц ABAI — категорию скважины (OIL, INJ, OBS…) и её горизонты по
периодам — и держать копию в актуальном состоянии раз в сутки.

**В этот PR входит только зеркало:** таблицы, ежедневная сверка, тесты.

**Не входит**, это отдельные PR после зеркала:
- фонд и KPI только по нефтяным скважинам;
- подбор доноров по одному горизонту;
- категория и горизонт в досье скважинного чата;
- API.

## Источник и что с ним делаем

| ABAI (`emg`) | Строк | Наша таблица |
|---|---|---|
| `well_category_type` | 14 | `wells_well_category_type` |
| `well_category` | 10 703 | `wells_well_category` |
| `geo_type` | 11 | `wells_geo_type` |
| `geo` | 1 512 | `wells_geo` |
| `well_geo` | 17 795 | `wells_well_geo` |

Изменений немного: в `well_geo` 35–75 новых периодов в месяц, в `well_category` 1–28. Ежедневной сверки
хватает с запасом.

Краевые случаи (проверено на проде) и решения по ним:

| Что в источнике | Сколько | Решение |
|---|---|---|
| `well_geo.dbeg` — `0001/0002-01-03 BC` или `1899-12-31` | 5 строк | asyncpg падает на BC-датах, поэтому ABAI-репозиторий читает даты выражением `CASE`: всё, что раньше 1900-01-01, становится `NULL` («начало неизвестно»). Правило действует на обе даты; сейчас затронуто только `dbeg`. |
| Открытый период: `9999-12-31` (5 336) и `3333-12-31` (3 234) в `well_geo`, `3333-12-31` в `well_category` | — | Копируем как есть, как в зеркале ГЗУ. Потребители проверяют `dend > дата`, это работает с обеими заглушками. |
| `well_geo`: `dbeg > dend` | 43 | Копируем как есть: условие `dbeg <= d < dend` их и так не выберет. |
| `well_geo`: дубли (скважина, горизонт, `dbeg`) — 183, пересечения периодов одного горизонта — 739 | — | Копируем как есть, без уникального ключа. Потребители берут уникальные `geo` на дату. Описать в docstring модели. |
| `well_geo.share_extr_liq` | пусто везде | Не переносим. Если ABAI начнёт его заполнять, добавим колонку отдельной миграцией. |
| `well_category.dbeg/dend` — timestamp, у 3 417 старых строк время 01:00 / 05:00 / 08:00 / 09:00 (после 2015 года таких 15) | — | Храним `timestamp` без пояса, как в источнике и как в `wells_well_status`. |
| Скважина не из `wells_well` | 16 категорий, 15 горизонтов | Пропускаем: FK на `wells_well.abai_id`. В статистике это «пропущено». |
| `well_geo.geo` нет в `geo` | 7 | Пропускаем. |
| `geo.geo_type` нет в справочнике | 0 | Пишем без типа (`NULL`), как объект ГЗУ без типа. |
| `well_category.category` нет в справочнике | 0 | Пропускаем: категория обязательна. |
| `tbd_id` в справочниках | — | Не переносим, как и в зеркале ГЗУ. |
| `geo`: id 215, 216, 612, 1765 лежат дважды (полные дубли, у FDW нет первичного ключа) | 4 | Найдено при реализации. Общий движок сверки оставляет первую строку на каждый `abai_id`, а повторы считает пропущенными и пишет предупреждение в журнал. Это защищает и зеркало ГЗУ. |

## Таблицы у нас

У всех таблиц есть `id` и уникальный `abai_id` (`IntPkMixin`, `AbaiIdMixin`). Связи — по ABAI id,
как в остальных зеркалах.

```
wells_well_category_type   name_ru, name_short_ru, code
wells_well_category        abai_well_id → wells_well.abai_id          (NOT NULL)
                           abai_category_type_id → wells_well_category_type.abai_id (NOT NULL, index)
                           dbeg, dend timestamp
                           index (abai_well_id, dbeg)
wells_geo_type             name_ru, name_short_ru, code
wells_geo                  abai_geo_type_id → wells_geo_type.abai_id  (NULL, index)
                           name_ru, name_short_ru, field_code
wells_well_geo             abai_well_id → wells_well.abai_id          (NOT NULL)
                           abai_geo_id → wells_geo.abai_id            (NOT NULL, index)
                           dbeg, dend date (NULL)
                           index (abai_well_id, dbeg)
```

Ожидаемый объём — около 10 МБ.

## Код

Образец — зеркало ГЗУ (PR #59, `apps/wells/tasks/load_tech`). Общую часть выносим, а не копируем.

1. **Вынести общее из зеркала ГЗУ** (поведение не меняется, 9 тестов `test_load_tech.py` проходят без
   правок):
   - `_ABAIKeysetRepository` (чтение целиком порциями по id) — в
     `shared/integrations/abai/repositories/base.py` как `ABAIKeysetRepository[ModelT]`. Сейчас его
     тип ограничен классами ГЗУ, ограничение заменяем на bound.
   - `_MirrorRepository` (`list_all`, `update_by_abai_id`, `delete_by_abai_ids`) — в
     `apps/wells/repositories/abai_mirror.py` как `AbaiMirrorRepository[DTOT, ModelT]`.
   - `SyncPlan`, `TableStats`, `plan_sync`, проверки «источник меньше половины копии» и «удалений
     больше 50 или 5 %», `SourceShrunkError` — в `apps/wells/services/abai_mirror_sync.py`. В
     `load_tech.py` останутся импорты этих имён, чтобы тесты и вызовы не менялись.
2. **ABAI-модели** в `shared/integrations/abai/models.py`: `WellCategoryType`, `WellCategory`,
   `GeoType`, `Geo`, `WellGeo`.
3. **ABAI-репозитории** в `shared/integrations/abai/repositories/category_geo.py`. Для `WellGeo` —
   своё чтение порциями, где `dbeg`/`dend` выбираются через `CASE WHEN … < '1900-01-01' THEN NULL`.
4. **Наши модели** в `apps/wells/models/category_geo.py`, регистрация в `apps/models_registry.py`.
5. **DTO** в `apps/wells/dto/internal/repositories/category_geo.py`. Как и у ГЗУ, один DTO на таблицу
   и для вставки, и для обновления.
6. **Наши репозитории** в `apps/wells/repositories/category_geo.py` поверх `AbaiMirrorRepository`.
7. **Таска** `apps/wells/tasks/load_category_geo/load_category_geo.py`, класс `LoadCategoryGeo`:
   - две цепочки в одной транзакции: `category_type → category` и `geo_type → geo → well_geo`;
   - добавления и правки идут от справочников к привязкам, удаления — в обратном порядке;
   - проверки защиты срабатывают до первой записи, по каждой таблице;
   - CLI: `python -m apps.wells.tasks.load_category_geo.load_category_geo [--dry-run] [--force]`;
   - Celery-таска `wells.category_geo.sync`.
8. **Расписание** в `entrypoints/celery.py`: ежедневно в 05:25 (между `wells.tech.sync` 05:20 и
   `wells.well_expl.incremental_load` 05:30).
9. **Миграция** от `6d5383b26f01`, текущей головы и на main, и на проде. Пять таблиц, FK, индексы,
   `downgrade` удаляет их в обратном порядке.

## Тесты (`apps/wells/tests/test_load_category_geo.py`)

- Правила пропуска: категория чужой скважины или неизвестного типа; горизонт чужой скважины или
  неизвестного геообъекта; геообъект неизвестного типа пишется без типа.
- Чтение порциями прочитывает все порции (по образцу `test_abai_list_all_reads_every_batch`).
- Порядок записи: от справочников к привязкам, удаления в обратном порядке, для обеих цепочек.
- `--dry-run` откатывает транзакцию.
- Слишком короткий источник и массовое удаление прерывают прогон до первой записи; `--force`
  пропускает проверку удалений.
- Выражение для дат `well_geo` компилируется в `CASE` с порогом 1900-01-01: проверяем
  скомпилированный SQL, без базы.
- Существующие `test_load_tech.py` проходят без изменений.

Локально:
- `ruff check` и `ruff format` по изменённым файлам;
- `pytest apps/wells/tests`;
- `alembic upgrade head` → `downgrade -1` → `upgrade head` на локальной базе.

## Работа и выкат

Работаем в отдельном git worktree от `origin/main`: в общей папке другие сессии переключают ветки.
Ветка `feature/abai-category-geo-mirror`.

1. Реализация и тесты → ревью (агент reviewer) → PR.
2. Пользователь мёрджит PR и делает `git pull` на .90.
3. Я на .90 через PuTTY (`vputty`):
   - `docker exec prs_eff_celery_worker sh -c 'cd /src && alembic upgrade head'`;
   - `… python -m apps.wells.tasks.load_category_geo.load_category_geo --dry-run` и сверка цифр;
   - тот же запуск без `--dry-run`;
   - `docker restart prs_eff_celery_worker prs_eff_celery_beat`.
4. Проверка после выката:
   - строк ≈ 14 / 10 687 / 11 / 1 508 / ~17 773;
   - у каждой нашей скважины одна открытая категория;
   - текущие горизонты совпадают с разведкой (1 — 7 352, 2 — 361, …);
   - размер таблиц ~10 МБ;
   - на следующий день в журнале beat-прогон без удалений.

## Что решить до начала

Ниже рекомендации, по ним план написан. Скажи, если хочешь иначе.

1. Даты раньше 1900 года и BC в `well_geo` → `NULL`. Альтернатива — пропускать такие строки целиком.
2. `share_extr_liq` не переносим.
3. Категория — `timestamp`, как в источнике. Альтернатива — `date`: проще сравнивать, но теряется время у
   старых записей.
4. Общую часть зеркала ГЗУ выносим в общие модули. Альтернатива — копировать: ГЗУ не трогаем, но
   ~150 строк дублируются.
5. Одна таска на обе цепочки. Альтернатива — две отдельные таски: сбой горизонтов не задерживал бы
   категории.
