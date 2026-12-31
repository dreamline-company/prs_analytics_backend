# Приложение `wells` — скважины

> **Состояние на 04.12.2026**, код main cf18678.

`wells` держит справочник скважин и зеркала ABAI по ним: статусы, привязки к оргструктуре, ГЗУ, категории и
горизонты, способ эксплуатации, ГДИС. Поверх зеркал, телеметрии СДМО, ремонтов и детекторов приложение считает
итоговое состояние скважины и отдаёт экраны по скважине: матрицы НГДУ, карточку, хронологию, сводку, профиль добычи
и динамограммы. Другие приложения (`detectors`, `compensation`, `repairs`, `kpi`, `ai_assistant`) читают эти таблицы
напрямую. Термины — `docs/glossary.md`, обзор платформы и полное расписание — `docs/overview.md`.

## Таблицы

| Таблица (модель) | Что хранит | Ключи и связи |
|---|---|---|
| `wells_well` (`models/well.py`) | скважины из `emg.well` | `id` — локальный ключ, на него ссылаются телеметрия, станции СДМО, детекторы, состояния. `abai_id` = `emg.well.id` (уникален). `name` = `uwi` (до 15 символов, уникально). `coords_id` → `wells_coord.abai_id`. `is_deleted` — нет в ABAI |
| `wells_coord_system`, `wells_coord` (`models/coords.py`) | системы координат и устья (`emg.coord_system`, `emg.spatial_object`) | по `abai_id`; геометрия PostGIS с `srid=-1` |
| `wells_well_status_type`, `wells_well_status_reason`, `wells_well_status` (`models/well_status.py`) | интервалы статусов ABAI (WRK, DWN, PEXP…) с причиной | `abai_well_id` → `wells_well.abai_id`; `status`, `reason` → `abai_id` справочников; индекс (`abai_well_id`, `dbeg`) |
| `wells_well_org` (`models/well_org.py`) | периоды привязки скважины к орг. объекту (`emg.well_org`) | `abai_well_id` → `wells_well.abai_id`; `abai_org_id` — ABAI id организации **без FK** на `org`: зеркало оргструктуры пропускает объекты без имени или типа |
| `wells_well_expl_type`, `wells_well_expl` (`models/well_expl.py`) | способ эксплуатации по периодам | `abai_well_id` → `wells_well.abai_id`; `expl` → `wells_well_expl_type.abai_id` |
| `wells_tech_type`, `wells_tech`, `wells_tech_history`, `wells_well_tech` (`models/tech.py`) | тех. объекты (ГЗУ — код `GMS`) и привязка скважины с номером отвода `tap` | по `abai_id`; `abai_parent_id` в истории — без FK. Читает `compensation` (`services/pool_data.py`, `services/losses.py`) |
| `wells_well_category_type`, `wells_well_category`, `wells_geo_type`, `wells_geo`, `wells_well_geo` (`models/category_geo.py`) | категория (OIL, INJ, OBS…) и горизонты по периодам | по `abai_id`; читают фонд МРП/ЧРФ (`repairs/services`, `kpi`) |
| `wells_gdis_metric`, `wells_gdis_current`, `wells_gdis_current_value` (`models/gdis.py`) | ГДИС: метрики, исследования, значения | исследование → `wells_well.abai_id`; значение → исследование и метрика по `abai_id` |
| `wells_fund_revision` (`models/fund_revision.py`) | ревизия фонда на дату (глубина насоса, Ндин, даты ПРС) | уникальна (`revision_date`, `well_name`); `well_id` → `wells_well.id`, пусто — имени нет в `wells_well`. Читают `compensation`, `detectors` |
| `wells_well_state` (`models/well_state.py`) | журнал итогового состояния: одна открытая строка (`ended_at IS NULL`) на скважину | `well_id` → `wells_well.id`; `abai_ngdu_id` — НГДУ, чей прогон пишет строку |
| `wells_drive_state` | автомат привода по станции СДМО между прогонами; `last_seen_at` — курсор чтения отсчётов | PK `station_id` → `telemetry_sdmo_station.id`; `well_id` без FK |
| `wells_state_run` | последний прогон по НГДУ, начало сбоя СДМО | PK `abai_ngdu_id` |
| `wells_well_status_history` (`models/status_history.py`) | «ручной» статус работает/не работает для карточки | `well_id` → `wells_well.id`. В коде нет ни одного писателя |
| `repairs_dynamogram`, `repairs_spo`, `repairs_spo_event` (`models/dynamogram.py`, `spo.py`, `spo_event.py`) | динамограммы и СПО — модели лежат здесь, таблицы с префиксом `repairs_` | `well_id` → `wells_well.id`, файлы → `files_file.id`. Пишут загрузчики `repairs` и этот модуль (динамограммы) |

Все модели регистрируются в `src/apps/models_registry.py`.

**Два ключа скважины.** Своё (детекторы, телеметрия WinCC, станции СДМО, состояния) ссылается на `wells_well.id`.
Данные ABAI (статусы, ремонты, техрежим, зеркала) — на `wells_well.abai_id`: `Repair.well_id` загрузчиком не
заполняется (`apps/repairs/repositories/repair.py`). Отсюда два ключа в одном use case
(`use_cases/get_well_matrix_incidents.py`).

**Станции СДМО.** `telemetry_sdmo_station.well_id` ставит загрузчик СДМО: `station.code` → имя скважины среди
скважин своего НГДУ (`apps/telemetry/tasks/load_sdmo/loader.py`, `resolve_well_id`). У скважины может быть несколько
станций; состояние берёт станцию с самым свежим пригодным отсчётом (`services/well_state/refresh.py`, `_sdmo_input`).

**Скважины НГДУ** (`services/ngdu_wells.py`): `Org` НГДУ → дочерние объекты по `org.parent_id` (там ABAI id) →
скважины, чья текущая привязка в `wells_well_org` лежит в этом поддереве → неудалённые `wells_well`. Текущая
привязка — последняя по `dbeg` (`repositories/well_org.py`, `_CURRENT_ORDER`), `dend` не проверяется. Фильтр по
месторождению — префикс имени до `_`.

## Загрузки и задачи

Расписание — `src/entrypoints/celery.py`, время местное (`TZ_NAME = Asia/Atyrau`).

| Celery-задача | Когда | Источник | Как |
|---|---|---|---|
| `wells.well_status.incremental_load` | каждый час, :10 | `emg.well_status_type`, `reason`, `well_status` | справочники целиком; новые id keyset'ом; восстановление пропавших в копии интервалов, кончившихся за 3 сут или открытых; перечитка открытых, исчезнувшие в источнике удаляются |
| `wells.well_org.incremental_load` | 05:15 | `emg.well_org` | новые id; дочитка строк скважин, у которых строк нет; перечитка открытых (`dend` пуст или в будущем) |
| `wells.tech.sync` | 05:20 | `emg.tech_type`, `tech`, `tech_history`, `well_tech` | полная сверка (`services/abai_mirror_sync.py`) |
| `wells.category_geo.sync` | 05:25 | `emg.well_category_type`, `well_category`, `geo_type`, `geo`, `well_geo` | полная сверка |
| `wells.well_expl.incremental_load` | 05:30 | `emg.well_expl` | как `well_org`; неизвестный способ дотягивается из `emg.well_expl_type` на лету |
| `wells.gdis.incremental_load` | 05:40 | `metric`, `gdis_current`, `gdis_current_value` (FDW из `emg_integration`) | метрики upsert; новые id; перечитка исследований за 90 сут — заключения дописывают позже |
| `wells.state.refresh` | каждые 5 мин (:02, :07…) | своя БД | итоговое состояние; в beat только при `WELL_STATE_REFRESH_ENABLED` |
| `wells.dynamograms.analyze` | :10 и :40 | `repairs_dynamogram` + LLM | ИИ-разбор динамограмм фонда от свежих к старым, бюджет 20 мин; в beat только при `DYNAMOGRAM_AI_FUND_ENABLED` |

Динамограммы из ABAI (HTTP, формы ГДИС → S3 + `files_file` + `repairs_dynamogram`) по расписанию тянет
`repairs.fetch.dynamograms` (каждые 15 мин) тем же `LoadDynamograms`, но только по скважинам с открытыми ремонтами
(`apps/repairs/tasks/fetch_sources/fetch_dynamograms.py`).

Только вручную (из `src/`):

```bash
python -m apps.wells.tasks.load_wells.load_wells [--force]          # скважины: новые, переименования, удаления
python -m apps.wells.tasks.load_wells.load_coords                   # системы координат и устья
python -m apps.wells.tasks.load_well_expl.load_well_expl_types      # справочник способов эксплуатации
python -m apps.wells.tasks.load_fund_revision.load_fund_revision [--file X.xlsx] [--dry-run]
python -m apps.wells.tasks.load_dynamograms.load_dynamograms [--well-id N] [--concurrency N]   # весь фонд
python -m apps.wells.tasks.load_dynamograms.refetch_rejected [--dry-run] [--limit N]
```

Ревизия фонда по умолчанию берётся из `apps/wells/data/fund_revision_2026-10-28.json`; ревизия на ту же дату
заменяется целиком, скважина ищется по имени без учёта регистра. Задачи из расписания тоже запускаются модулем:
`load_tech` и `load_category_geo` — с `--dry-run` / `--force`; `refresh_well_state` — с `--dry-run` (первый прогон
после миграции — только вручную: без курсоров ищет начало состояния привода по 30 суткам истории каждой станции);
`analyze_dynamograms` — с `--well-id`, `--limit`, `--concurrency`.

## Расчёты

- **Итоговое состояние** — `services/well_state/`. `rules.py` — чистая функция `decide`, приоритет
  repair > inactive > stopped > alarm > no_link > warning > working; коды ABAI разложены на работу (WRK), периодику
  (PEXP, CNTM), простой (DWN, NINF, ADEN), остальное — вне эксплуатации. `drive.py` — смена привода засчитывается
  после двух пригодных отсчётов подряд, «нет связи» — тишина дольше 60 мин, станция без отсчётов 7 суток считается
  снятой; работа привода — по коду 1999, без него по оборотам (`apps/telemetry/services/drive.py`). `transitions.py`
  — как решение ложится в журнал. `refresh.py` — сбор входов по НГДУ; сбой СДМО по НГДУ — за 20 мин отчиталось
  меньше половины станций, отчитывавшихся за 7 суток. `read.py` — чтение для матрицы и карточки; `stale`, если прогона
  НГДУ не было 15 мин. API — `docs/api/well_state_api.md`, история решений — `docs/plans/well_state_plan.md`.
- **Хронология** — `services/well_timeline/rules.py` (случаи «сигнал → поломка → ремонт») и `config.py` (окна:
  сигнал за 14 сут до поломки, цепочка простоя до 60 сут). Считается на чтении, своих таблиц нет. API —
  `docs/api/well_timeline_api.md`, план — `docs/plans/well_timeline_plan.md`.
- **Сводка** — `services/well_overview/rules.py` (строки и наблюдения, пороги в начале файла), сбор входов —
  `use_cases/get_well_overview.py`. На каждый запрос, без LLM. API — `docs/api/well_overview_api.md`.
- **Профиль добычи** — `services/production_profile.py`: дебит — медиана трёх последних замеров ЦИТС в работе;
  доля работы — по часам из СДМО, без СДМО — по статусам ABAI WRK/PEXP; факт = дебит × доля; план — техрежим на
  дату точки. Карточка берёт месяц тем же сервисом. План — `docs/plans/production_profile_periods_plan.md`.
- **Матрица `/matrix`** (`use_cases/get_wells_matrix.py`): открытый ремонт из `repairs`; бригада из сводок ПРС, а
  если в сводках её нет — по GPS: чей подъёмник стоит у этой скважины (`brigade_source`: `summary` или `gps`; при
  подъёмниках разных бригад у одной скважины бригада не подставляется, нарушения ТБ такой бригаде не приписываются).
  Нарушения ТБ из CM, статус «Работа [n]» по последнему коду работы СПО или «ПРС» (`services/well_status.py`), флаг ЧРФ тем же
  расчётом, что сводка ЧРФ (`compute_kmg`).
- **Матрица инцидентов** (`use_cases/get_well_matrix_incidents.py`): способ эксплуатации, `state`, эпизоды
  детекторов, идущий ремонт, дебиты, последний отсчёт и код VLT СДМО. У Кайнармунайгаза — только месторождение VMB.
- **Карточка** (`use_cases/get_well_card.py`): то же по одной скважине плюс параметры насоса СДМО с пересчётом по
  `koef` (`SdmoRegisterScaler`), Ндин из ГДИС (`services/gdis.py`), координата, месячный факт из профиля.

## HTTP-эндпоинты

Префикс `/prs-analytics/api/wells/v1`, роутер `routers/api/v1/wells.py`. `well_id` — `wells_well.id`. Ответ — в
конверте `{"data": ...}`; нет скважины — 404 с `detail` «Well not found. …» (`shared/errors.py`).

| Путь | Что отдаёт | Use case |
|---|---|---|
| `GET /wells/search?name=&limit=20` | неудалённые скважины по подстроке имени | `SearchWellsByNameUseCase` |
| `GET /wells/matrix?ngdu_id=` | скважины НГДУ: ремонт, бригада, нарушения ТБ, статус, ЧРФ | `GetWellsMatrixUseCase` |
| `GET /wells/matrix/incidents?ngdu_id=&oil_field_id=` | состояние, эпизоды, ремонт, дебиты, СДМО по скважинам НГДУ | `GetWellMatrixIncidentsUseCase` |
| `GET /wells/coords?ngdu_id=` | точки для карты (6 знаков) | `GetWellCoordsUseCase` |
| `GET /wells/{well_id}/card` | карточка скважины | `GetWellCardUseCase` |
| `GET /wells/{well_id}/production-profile?period=day\|3d\|week\|month` | план, факт, точки графика; по умолчанию `3d` | `GetWellProductionProfileUseCase` |
| `GET /wells/{well_id}/overview` | сводка | `GetWellOverviewUseCase` |
| `GET /wells/{well_id}/timeline?days=365&limit=20` | хронология отказов | `GetWellTimelineUseCase` |
| `GET /wells/{well_id}/dynamograms?expires_in=3600` | динамограммы с presigned-ссылками и ИИ-разборами | `ListDynamogramsByWellIdUseCase` |

`routers/api/v1/wells_twin.py` (`/twin/{well_name}`) — заглушка с константами; в `routers/api/v1/__init__.py` она
импортируется, но не подключена, поэтому не отдаётся. WebSocket-роутеров нет (`routers/ws/v1/` пуст).

## Подводные камни

- **Время.** `wells_well_status` хранит местное наивное время, открытый интервал — до 3333-12-31
  (`models/well_status.py`). При этом докстринги `tasks/load_well_status/load_well_status.py` и
  `shared/integrations/abai/models.py` (`WellStatus`) говорят «UTC», а загрузчик считает окно восстановления и
  открытые интервалы от `datetime.now(UTC)`. Состояние, хронология, профиль берут местное «сейчас»
  (`settings.ZONE_INFO`). Времена `wells_well_state`, `wells_drive_state`, `wells_state_run` ставятся в Python:
  БД в UTC, `server_default=now()` сдвинул бы их на 5 ч (`models/well_state.py`). У `wells_well_status_history`
  как раз `server_default=func.now()`.
- **Открытые периоды** в ABAI — дата в далёком будущем (3333-12-31, 9999-12-31), не NULL. В категориях и горизонтах
  NULL в дате — мусор до 1900 года; у горизонтов есть перевёрнутые периоды и дубли (`models/category_geo.py`).
  Привязку к ГЗУ источник не закрывает при ликвидации — смотреть вместе со статусом (`models/tech.py`).
- **Пустой или неполный ответ ABAI.**
  - `load_wells`: помечаемых удалёнными больше max(50, 5 % фонда) — `WellsSourceShrunkError` до записи, `--force`.
  - Полная сверка (`services/abai_mirror_sync.py`): источник меньше 50 % копии или удалений больше max(50, 5 %) —
    `SourceShrunkError` до первой записи; `--force`. Повторы `abai_id` в источнике (дубли `emg.geo`) — берётся
    первая строка.
  - Статусы: исчезло больше max(50, 5 %) открытых интервалов — ничего не удаляется, плановый прогон пишет
    уведомление `feed.abai_guard`. Восстановление пропавших — ответ на сбой 04.11.2026, когда прогон удалил 7,8 тыс.
    открытых интервалов (докстринг загрузчика).
  - `well_org`, `well_expl`, ГДИС не удаляют строки: удалённое в ABAI остаётся в копии.
- **«Удалена в источнике».** Скважина, которой нет в ответе ABAI, получает `is_deleted = true` (только ручной
  `load_wells`), вернулась — `false`. Удалённые отсекают `NGDUWellsService`, поиск и загрузка динамограмм, но не
  `WellRepository.get_by_id`: карточка, профиль и хронология удалённой скважины отвечают 200. Статус ABAI, исчезнувший
  из источника, удаляется из копии. Состояние скважины, выпавшей из всех НГДУ, закрывается (`_close_dropped`).
- **Новые скважины.** Строки зеркал по скважине, которой нет в `wells_well`, пропускаются (FK на `abai_id`), а
  `load_wells` ручной. `well_org` и `well_expl` потом дочитывают строки таких скважин; статусы подхватят только
  открытые и недавние интервалы, ГДИС — исследования за 90 сут.
- **Флаги** (`core/settings/base.py`). `WELL_STATE_REFRESH_ENABLED` и `DYNAMOGRAM_AI_FUND_ENABLED` (по умолчанию
  `false`) читаются при сборке расписания в `entrypoints/celery.py`: без них задачи нет в beat, ручной запуск модуля
  работает. Параллельность разбора — `DYNAMOGRAM_AI_FUND_CONCURRENCY` (4). Уведомления об остановке и пуске привода
  и о сбое СДМО пишет только плановый прогон состояния и только при `NOTIFICATIONS_ENABLED`.
- **Блокировки** (Redis, `redis_lock`): `wells:state:refresh` — TTL 15 мин, у задачи soft/hard лимит 10/12 мин;
  `wells:dynamograms:analyze` — TTL 30 мин. Второй запуск при занятом замке пропускается. У загрузчиков зеркал
  замков нет. Ошибка одного НГДУ в прогоне состояния не обрывает остальные (`refresh.py`).
- **Ремонт в двух смыслах.** `/matrix` считает скважину на ремонте по `Repair.is_open`. Состояние (`state`) ещё
  требует, чтобы после начала ремонта в ABAI не было статуса, кроме простоя (`refresh.py`, `active_repairs`): ремонт,
  закрытый статусом, но не датой, в матрице ещё «на ремонте», а в `state` уже нет.
- **Динамограммы.** `measure_date` в ABAI — без времени: из нескольких файлов за день сохраняется первый.
  09–11.09.2026 в S3 легли страницы входа ABAI вместо файлов — перекачка `refetch_rejected.py`.

## Тесты

`src/apps/wells/tests/` — юнит-тесты на моках, без базы: правила состояния, автомата привода и журнала, хронология,
сводка, профиль, матрицы, защиты загрузчиков (`test_load_wells_guards.py`, `test_load_well_status.py`,
`test_well_links_restore.py`), разбор ревизии фонда. Запуск: `cd src && pytest apps/wells` — из корня
репозитория тесты не собираются, настройки читают `.env` из текущей папки.
