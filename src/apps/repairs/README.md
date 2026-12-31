# Ремонты (`apps/repairs`)

> **Состояние на 04.12.2026**, код main cf18678.

Приложение держит копию ремонтов скважин из ABAI и собирает к каждому ремонту данные из источников:
ПОР и акт, динамограммы до и после, замеры СПО, путевые листы транспорта, сводки бригад, нарушения ТБ из CM.
По ним считает аналитику ремонта (ИИ-разборы, общий ИИ-вывод, KPI ПРС) и отдаёт страницу ремонта фронту `prs`.
Ремонты отсюда читают и другие приложения: состояние и хронология скважины, детекторы, компенсация, МРП, чаты.
Термины (ПРС, КРС, СПО, ГТМ, МРП, КБРС, УТО, CM) — в `docs/glossary.md`. МРП и ЧРФ описаны в
`src/apps/kpi/README.md` и `docs/methods/crf_calculation.md`.

Пути без префикса — от `src/apps/repairs/`, пути с `apps/` и `shared/` — от `src/`. Короткие имена: `ai/`, `kpi/`,
`fetchers/`, `inputs.py`, `fill_repair_analytics.py` лежат в `tasks/fill_analytics/`; `candidates.py`, `triggers.py`,
`redis_utils.py` — в `tasks/fetch_sources/`; `update_not_finished_repairs.py` — в `tasks/load_repairs/`.

## Таблицы

| Таблица | Модель | Что хранит | Ключи и связи |
|---|---|---|---|
| `repairs_repair_type` | `models/repair.py` `RepairType` | справочник видов работ ABAI (`repair_work_type`) | `abai_id` |
| `repairs_repair` | `models/repair.py` `Repair` | ремонт из ABAI `emg.well_workover` | `abai_id`; `abai_well_id` → `wells_well.abai_id` (рабочая связь); `well_id` загрузчик не заполняет; `repair_type_id` → `repairs_repair_type.abai_id` (вид работ); `abai_repair_type_id` — тип ремонта, без FK; `abai_deleted_at`, `closed_by_telemetry_at`; `is_open` = нет `end_time` и не удалён |
| `repairs_repair_brigade` | `models/brigade.py` | бригада ремонта | `repair_id` уникален; `brigade_id` → `org_unique_brigade`. Пишет только загрузка сводок |
| `repairs_repair_reports` | `models/reports.py` `RepairSummary` | сводка ПРС за смену | уникальна по (`well_id`, `date`, `shift_type_number`); `repair_id` может быть пуст; `second_well_id` — скважина, откуда переехали |
| `repairs_repair_docs` | `models/docs.py` | ПОР и акт (один PDF ABAI) | `repair_id` уникален; `por_file_id`, `act_file_id` → `files_file`; `source_hash` — SHA-256 PDF |
| `repairs_dynamogram` | `apps/wells/models/dynamogram.py` | динамограммы скважины, общие с фондом | `well_id`, `snapshot_time`, `file_id`. К ремонту не привязаны |
| `repairs_spo` | `apps/wells/models/spo.py` | замер СПО: сырой файл, `chart.csv`, `chart.json`, notes, паспорт | `well_id`, `snapshot_time`; `kbrs_measure_id` (без FK), `raw_size`. К ремонту не привязаны |
| `repairs_spo_event` | `apps/wells/models/spo_event.py` | события замера СПО | `spo_id`, `ON DELETE CASCADE` |
| `kbrs_measure` | `apps/kbrs/models/measure.py` | замер, снятый опросчиком КБРС | `measure_id` уникален; `owner_id` (НГДУ в Toucan), `well_number` из паспорта, файлы в S3 |
| `repairs_transport` | `models/transport.py` | путевой лист УТО | `repair_id`, `ON DELETE CASCADE`; упсерт по (`repair_id`, `request_id`) |
| `repairs_repair_analytics` | `models/analytics.py` | корень аналитики ремонта | `repair_id` уникален; `repair_docs_id`; `is_finalized`; `summary_id` в коде не заполняется |
| `repairs_repair_analytics_dynamogram` | там же | пара «до / после» | `analytics_id` уникален; `dynamogram_before_id`, `dynamogram_after_id` |
| `repairs_repair_analytics_spo` | там же | основная СПО — самая ранняя в окне (`tasks/fill_analytics/inputs.py`) | `analytics_id` уникален; `spo_id` |
| `repairs_repair_analytics_brigade_error_screen` | там же | `cm_screen_id` | в коде не пишется: экраны читаются из CM на лету |
| `repairs_dynamogram_ai_result` | там же | ИИ-разбор динамограммы, общий с проходом по фонду | `dynamogram_id` уникален |
| `repairs_spo_ai_result` | там же | ИИ-разбор замера СПО | `spo_id` уникален |
| `repairs_repair_ai_analysis` | там же | общий ИИ-вывод по ремонту | `analytics_id` уникален; `inputs_fingerprint` |
| `repairs_repair_kpi` | там же | KPI ПРС, шесть карточек в JSON `metrics` | `analytics_id` уникален |

У таблиц ИИ общие поля: `status` (`pending` / `completed` / `failed`), `prompt_version`, `result` (JSON), `error`,
`processed_at`. Динамограммы и СПО лежат у скважины. Ремонт берёт их по окну `[start_time, end_time + 1 сутки]`,
у открытого ремонта вместо `end_time` берётся «сейчас» (`repair_window` в `tasks/fetch_sources/candidates.py`).
Префикс `repairs_` у `repairs_spo` и `repairs_dynamogram` остался исторически.

## Цепочка данных ремонта

```
repairs.sync (ABAI) ─► добытчики: docs, dynamograms, kbrs_poller → link_spo, spo_toucan, transport
                          │ изменился вход → repairs.analytics.run_repair (debounce 10 мин)
                          ▼
              аналитика: ИИ-разборы → общий ИИ-вывод → KPI → финализация      (+ sweep каждый час)
repairs.close_by_telemetry — закрывает ремонт, если скважина уже работает, а ABAI его не закрыл
```

Время в расписании местное (`src/entrypoints/celery.py`, `timezone=settings.TZ_NAME`).

| Шаг | Задача | Когда | Что пишет | Код |
|---|---|---|---|---|
| Синхронизация | `repairs.sync` | :12 и :42 | по порядку: виды работ → новые ремонты → актуализация незакрытых | `tasks/sync_repairs/`, `tasks/load_repairs/` |
| Документы | `repairs.fetch.docs` | каждые 15 мин | PDF из ABAI API (`get_prs_results` + `fetch_attachment`) → S3 `repair_docs/{repair_id}/…` → `repairs_repair_docs` | `tasks/fetch_sources/fetch_docs.py`, `tasks/fill_analytics/fetchers/abai_repair_doc_fetcher.py` |
| Динамограммы | `repairs.fetch.dynamograms` | :05, :20, :35, :50 | догружает `repairs_dynamogram` по скважинам кандидатов тем же загрузчиком, что и фонд | `tasks/fetch_sources/fetch_dynamograms.py`, `apps/wells/tasks/load_dynamograms/` |
| Замеры КБРС | процесс `kbrs_poller` | непрерывно, опрос раз в `KBRS_POLL_INTERVAL_SECONDS` (60 с) | `kbrs_measure` и файлы в S3; новый или выросший замер ставит `repairs.link_spo(measure_id)` | `apps/kbrs/tasks/poll_measures/poller.py` |
| Привязка СПО | `repairs.link_spo` | по событию опросчика и каждые 30 мин | разбирает сырой payload из S3 без RPC в Toucan → `repairs_spo`, `repairs_spo_event` | `tasks/fetch_sources/link_spo.py`, `tasks/fill_analytics/fetchers/spo_persist.py` |
| СПО напрямую | `repairs.fetch.spo_toucan` | каждые 6 ч в :40 | только ремонты без единой СПО в окне; RPC в Toucan, лимит задачи 60 мин | `tasks/fetch_sources/fetch_spo_toucan.py` |
| Транспорт | `repairs.fetch.transport` | каждые 2 ч в :50 и после загрузки сводок | пары «машина × дата» из сводок → УТО `search_all_waybills` → `repairs_transport` | `tasks/fetch_sources/fetch_transport.py`, `tasks/fill_analytics/fetchers/uto_transport_fetcher.py` |
| Нарушения ТБ | не задача | при каждом чтении | ничего: бригада ремонта → бригады CM с тем же номером в её НГДУ → экраны за время ремонта, только `is_processed` | `services/error_screens.py` |
| Аналитика | `repairs.analytics.run_repair` и `repairs.analytics.sweep` | по событию; страховочный проход в :30 | `repairs_repair_analytics*`, ИИ-таблицы, `repairs_repair_kpi` | `tasks/fill_analytics/fill_repair_analytics.py` |
| Закрытие по телеметрии | `repairs.close_by_telemetry` | :20 | `end_time` и `closed_by_telemetry_at` | `tasks/close_by_telemetry/close_by_telemetry.py` |

**Синхронизация** (`tasks/load_repairs/`):
- Новые ремонты читаются по курсору `id > max(abai_id)`. Ремонты скважин, которых нет в `wells_well`, пропускаются:
  `load_wells` запускается вручную. Ещё раз за прогон перечитываются ремонты ABAI за последние 60 дней, и те, которых
  у нас нет, создаются (`RESTORE_DAYS`). Ошибка шага не глотается и прерывает `repairs.sync`.
- Незакрытые ремонты сверяются все, без ограничения давности (`update_not_finished_repairs.py`). Когда в ABAI
  появился `dend`, у нас обновляются `end_time`, работы и `abai_repair_type_id`, а `closed_by_telemetry_at` сбрасывается.
- Уведомления `well.repair_started` и `feed.abai_guard` шлёт только плановый прогон Celery. Ручной запуск их не шлёт.

**Кандидаты** — один отбор для всех добытчиков и аналитики (`tasks/fetch_sources/candidates.py`). Ремонт не
финализирован, не удалён в ABAI и при этом идёт, или закончился не больше 10 дней назад (`GRACE_DAYS`), или у него ещё
нет аналитики. Аналитика дополнительно берёт ремонты с упавшим общим ИИ-выводом ещё 30 дней (`AI_RETRY_DAYS`).
Запуск с `--repair-id` / `--well-id` фильтр финализации не применяет.

**Привязка СПО.** Замер ищется по НГДУ (`owner_id` ↔ `shared/constants/kbrs.py` `OWNERS_MAP`), номеру скважины из
паспорта и пересечению с окном ремонта. Аналитику ставит только новая СПО. Рост уже привязанного замера подхватит
часовой проход: живой замер растёт каждую минуту, иначе ИИ запускался бы по кругу.

**Аналитика** (`fill_repair_analytics.py`):
1. Событие от добытчика проходит через debounce 10 мин (`tasks/fetch_sources/triggers.py`). На каждый ремонт берётся
   замок в Redis на 30 мин. Sweep работает под общим замком и с бюджетом 20 мин, остаток ждёт следующего часа.
2. Входы: динамограмма, ближайшая к началу ремонта (до него), и ближайшая после конца (без ограничения давности);
   документ; СПО в окне. Замер считается закрытым, когда прибор не пишет дольше `KBRS_POLL_REFRESH_GRACE_MINUTES`
   (120 мин). СПО без замера опросчика считаются закрытыми.
3. ИИ разбирает динамограммы (`ai/dynamogram_analyzer.py`, общий с `wells.dynamograms.analyze`) и только закрытые СПО.
   Общий вывод пересчитывается, когда меняется отпечаток входов: динамограммы, закрытые СПО с объёмом, файлы ПОР/акта,
   `end_time`, нарушения, исходы разборов СПО, способ добычи (`inputs.py`, `ai/coordinator.py`).
4. KPI ПРС (`kpi/repair_kpi_calculator.py`): выход на техрежим (медиана замеров за 30 суток после ремонта), КПД насоса,
   подтверждение операций ПОР и анализ СПО (оба через ИИ, сверка со сводками), нарушения ТБ, KPI динамограмм.
5. Финализация (`_should_finalize`). Ремонт финализируется в двух случаях: прошло 10 дней после `end_time` и вывод
   `completed` (через 40 дней — при любом выводе); или есть ПОР и акт, а вывод `completed`. Финализированный ремонт
   больше не пересчитывается.

**Закрытие по телеметрии.** Смотрятся открытые ремонты старше суток. Признак работы — один из двух:
ЦИТС (Qж > 0 в двух разных сутках) или СДМО (станция на связи последние 2 ч, ротор крутился в ≥ 50 % отсчётов за сутки).
`end_time` = первый признак работы. Дата ABAI потом заменит нашу.

Все постановки задач fail-soft: без Redis или брокера событие теряется, его догоняют кроны (`triggers.py`, `redis_utils.py`).

## Сводки ПРС из почты

Внешний парсер почты шлёт распарсенные xlsx в `POST /prs-analytics/api/repairs/v1/summaries/parsed`
(тело `{"summaries": [...]}`, `dto/requests/summaries.py`). Что делает `use_cases/upload_parsed_summaries.py`:
- дата — `ДД.ММ.ГГГГ`; из поля `car` остаётся госномер («Урал-4320 E964AL» → `E964AL`);
- скважина ищется по имени. Если не нашлась — без учёта регистра, затем без буквы-суффикса (`KRK_179V` → `KRK_0179`)
  и с нулём в дроби (`DSR_1/1` → `DSR_01/1`). Неизвестные возвращаются списком `unknown_wells`; если не нашлась ни одна —
  `400 wells_not_found`;
- ключ — «скважина × сутки × смена»: дубль внутри батча — побеждает последний, повторная отправка перезаписывает;
- `repair_id` — самый свежий не удалённый в ABAI ремонт скважины, который покрывает сутки сводки;
- бригада — из последней сводки ремонта в БД (сутки, затем смена): «Бригада №N» ищется в НГДУ скважины и пишется в
  `repairs_repair_brigade`. Сменилась бригада — связь обновляется, повторная загрузка старого файла прежнюю не вернёт.
  Связи ремонтов, по которым сводки больше не приходят, не меняются. Перепривязка между НГДУ — `tasks/relink_repair_brigades/`;
- после commit ставится `repairs.fetch.transport` по этим ремонтам. Аналитику загрузка не запускает;
- ответ — счётчики `received`, `created`, `updated`, `deduplicated`, `skipped_unknown_well`, `unknown_wells`,
  `linked_brigades`, без конверта `{"data": ...}`.

## HTTP-эндпоинты

Префикс `/prs-analytics/api/repairs/v1`, роутеры — `routes/api/v1/`. Кроме `POST /summaries/parsed`, ответы в конверте `{"data": ...}`.

| Метод и путь | Параметры | Что отдаёт |
|---|---|---|
| `GET /repairs` | `well_id` | ремонты скважины (связь по `abai_well_id`), новые сначала; удалённые в ABAI тоже, с `abai_deleted_at` |
| `GET /summaries` | `repair_id` | сводки с этим `repair_id`, по дате |
| `POST /summaries/parsed` | тело со сводками | загрузка сводок, см. выше |
| `GET /analytics/by-repair/{repair_id}` | — | страница ремонта: скважина, бригада, ремонт; динамограммы до/после с ИИ; все СПО окна с ИИ, паспортом и ссылками на файлы (живут 1 ч); обработанные экраны CM; общий ИИ-вывод; путевые листы. 404, если аналитики ещё нет |
| `GET /analytics/by-repair/{repair_id}/timeline` | — | хронология из 9 событий (`use_cases/get_repair_timeline.py`); у «Спецтехники» дата всегда пустая |
| `GET /analytics/by-repair/{repair_id}/kpi` | — | KPI ПРС из `repairs_repair_kpi` |
| `GET /mrp/by-well` | `well_id` | МРП скважины до и после каждого ремонта — см. `src/apps/kpi/README.md` |

## Подводные камни

- **Время.** `start_time` / `end_time` — местное наивное время ABAI (Asia/Atyrau), в UTC не переводится. «Сейчас»
  брать как `datetime.now(settings.ZONE_INFO).replace(tzinfo=None)` (`services/current_repair.py`, `candidates.local_now`).
  Даты ABAI бывают без времени, поэтому окно СПО продлено на сутки (`SPO_WINDOW_TAIL`). Внимание: в четырёх местах
  конец окна открытого ремонта берётся как `datetime.now()` без зоны: `services/error_screens.py`,
  `fetchers/uto_transport_fetcher.py`, `fetchers/kbrs_spo_fetcher.py`, `kpi/repair_kpi_calculator.py`.
- **Скважина ремонта.** `Repair.well_id` пуст. Скважину находить через `abai_well_id` (`resolve_repair_well`).
- **Удалённые в ABAI.** Ремонт, пропавший из ABAI, получает `abai_deleted_at`. Запись остаётся, но ремонт не считается
  идущим и не входит в кандидаты. Если пропало больше 3 ремонтов и больше 10 % проверенных — это сбой ответа ABAI:
  ничего не помечается, уходит `feed.abai_guard`. Пустой ответ на батч пропускается. Ремонт, который снова нашёлся,
  пометку теряет. Сверяются только открытые ремонты и закрытые по телеметрии, удаление закрытого ремонта не заметят.
- **Незакрытые ремонты.** Если у скважины несколько открытых, идущим считается начатый позже
  (`repositories/repair.py` `list_current_by_abai_well_ids`). Вид работ и начало ремонта после загрузки из ABAI не
  обновляются. Пока нет `dend`, не обновляется вообще ничего.
- **Гонки и дубли СПО.** Опросчик, крон и запуски по соседним замерам могут писать один замер одновременно. Запись
  СПО идёт под `pg_advisory_xact_lock(7302, measure_id)`, при дублях берётся самая ранняя строка
  (`apps/wells/repositories/spo.py`). `link_spo` проходит по снимкам `RepairRef`: после `rollback` ORM-объекты протухают,
  и чтение атрибута в async-сессии падает `MissingGreenlet`. `fetch_docs`, `fetch_transport`, `fetch_spo_toucan` и
  аналитика по-прежнему ходят по ORM-объектам после `rollback`.
- **Документы.** `act_file_id` — тот же PDF, что и ПОР. Он ставится, как только у ремонта есть `end_time`, в том числе
  после закрытия по телеметрии (`fetchers/abai_repair_doc_fetcher.py`). Поэтому «ПОР и акт есть» для финализации значит
  «PDF есть и ремонт закрыт».
- **Лимиты LLM.** Комментарий в `ai/spo_processor.py` исходит из контекста модели 16 384 токена. Под него график СПО
  сжимается до 200 строк (`MAX_CHART_ROWS`), картинка динамограммы — до 2000 px (`ai/dynamogram_image.py`). Промпт
  общего вывода (все разборы СПО и все нарушения) и текст ПОР для KPI не обрезаются. У динамограммы таймаут 120 с и
  нет повторов (`ai/agent_factory.py`).
- **Повторы.** Упавший разбор СПО или динамограммы повторяется не чаще раза в 6 ч (`SPO_AI_RETRY_AFTER`,
  `FAILED_RETRY_AFTER`). Нечитаемый файл динамограммы не повторяется до смены версии промпта. У упавшего общего вывода
  паузы нет: он повторяется каждым проходом, пока ремонт остаётся кандидатом. ИИ-блоки KPI ПОР и СПО
  переиспользуются по версии промпта и файлу ПОР или СПО с её объёмом. Новые сводки их не пересчитывают.
- **Классификатор ГТМ** (`services/repair_classifier.py`). Решают регулярные выражения по названию вида работ. Текст
  работ смотрится, только если названия нет. Для видов без названия есть список id (`GTM_REPAIR_TYPE_IDS`).
  `is_technical_repair` — «по технической причине» (замена устья или штока). Классификатор используют МРП
  (`services/mrp_inputs.py`, `use_cases/get_well_mrp.py`) и хронология скважины (`apps/wells/services/well_timeline/rules.py`).
  Аналитика ремонта его не использует.
- **ПРС или КРС.** `repair_type_id` — это вид работ, а не тип ремонта. Тип — `abai_repair_type_id`: 1 КРС, 2 ТРС,
  3 ПРС, 4 прочие простои, 5 наземный ремонт. Отбор кандидатов тип не смотрит, поэтому аналитика, ИИ и KPI считаются и
  по КРС. Тип читают хронология скважины, пул доноров (`apps/compensation/services/pool_data.py`) и скважинный чат.
- **Ошибки загрузки.** В ABAI `dbeg` и `repair_work_type` могут быть пустыми, а `CreateRepairDTO` требует оба поля.
  Такая строка уронит `repairs.sync`.

## Ручные запуски

Все команды пишут в базу из `src/.env`.

```bash
cd src && python -m apps.repairs.tasks.sync_repairs.sync_repairs                 # repairs.sync без уведомлений
cd src && python -m apps.repairs.tasks.fetch_sources.fetch_docs --repair-id N    # или --well-id N; без флагов — все кандидаты
cd src && python -m apps.repairs.tasks.fetch_sources.fetch_dynamograms --repair-id N
cd src && python -m apps.repairs.tasks.fetch_sources.link_spo --measure-id N     # или --repair-id / --well-id
cd src && python -m apps.repairs.tasks.fetch_sources.fetch_spo_toucan --repair-id N
cd src && python -m apps.repairs.tasks.fetch_sources.fetch_transport --repair-id N
cd src && python -m apps.repairs.tasks.fill_analytics.fill_repair_analytics --repair-id N
cd src && python -m apps.repairs.tasks.close_by_telemetry.close_by_telemetry --dry-run
cd src && python -m apps.repairs.tasks.load_repairs.backfill_abai_repair_type    # разово: тип ремонта у старых записей
cd src && python -m apps.repairs.tasks.relink_repair_brigades.relink_repair_brigades
cd src && python -m apps.kbrs.tasks.poll_measures.poll_measures                  # опросчик; на проде — контейнер kbrs_poller
cd src && python -m apps.kbrs.tasks.poll_measures.refresh_recent --days 7        # перекачка досланных хвостов замеров
cd src && python -m apps.kbrs.tasks.poll_measures.backfill_device_descriptions
```

Файлы в `tasks/parse_docs/` пустые.

## Тесты

Тесты приложения лежат в `tests/`, опросчика — в `apps/kbrs/tests/`. Запуск: `cd src && pytest apps/repairs apps/kbrs`
(из корня репозитория тесты не собираются: настройки читают `.env` из текущей папки). Для `tests/test_link_spo_db.py`
нужен `REPAIRS_TEST_DATABASE_URL` — одноразовая база, не рабочая. Без этой переменной тест пропускается.
