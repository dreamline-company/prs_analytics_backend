# Телеметрия — СДМО, замеры ЦИТС, техрежим (`apps/telemetry/`)

> **Состояние на 04.12.2026**, код main cf18678.

Термины (СДМО, ЦИТС, ЭВН, ШГН, VLT, техрежим, НГДУ) — `docs/glossary.md`. Пути: внутри приложения — от
`src/apps/telemetry/`, остальной код — от `src/`, документы — от корня репозитория.

Приложение копирует в свою БД три потока промысловых данных: телеметрию станций управления СДМО (момент,
скорость, ток, статус привода), замеры дебитов WinCC/ЦИТС и плановый техрежим из ABAI. Само оно почти ничего не
считает. На этих таблицах работают детекторы R2/R9/R10, состояние скважины, карточка и матрица, контур компенсации,
чат и KPI. Приложение отдаёт четыре эндпоинта для графиков и общие сервисы: пересчёт регистров по koef,
классификацию «привод работает» и дебиты «факт + план».

## Источники

| Источник | Что берём | Подключение | Код |
|---|---|---|---|
| СДМО, MySQL, своя база на каждое НГДУ (схемы одинаковые) | `stations`, `fc_reg`, `fc_data_day_parted` (JSON регистров на отсчёт) | `SDMO_{KMG,DMG,ZHMG,ZHLMG}_ASYNC_DATABASE_URL`, необязательные; ключ сессии `sdmo_<ngdu>` | `shared/integrations/sdmo/`, `tasks/load_sdmo/sources.py` |
| WinCC/ЦИТС, MSSQL через aioodbc, 4 НГДУ | `dbo."EMG-KMG-TM"`, `DMG_CITSS_TM`, `ZHMG_CITS_TM`, `"ZHYLMG-CITS-TM"`: замеры Qж, Qн, Qв | `KAINAR_*`, `DMG_*`, `ZHMG_*`, `ZHYLMG_*`, обязательные; сессии `kainar_telemetry`, `dmg_telemetry`, `zhmg_telemetry`, `zhylmg_telemetry` | `shared/integrations/wincc/` |
| ABAI | `emg.tech_mode_prod_oil`: план Qж, Qн, обводнённость | `session_makers["abai"]` | `tasks/load_tech_regime/load_regime.py` |

Движки создаются в `shared/database/sql/setup.py`. SDMO-движок появляется только у НГДУ с заданным URL
(`Settings.sdmo_database_urls`, `core/settings/base.py`). НГДУ — `AbaiNGDUIDsEnum` (`shared/constants/ngdu.py`):
DMG 9, ZHlMG 10, ZHMG 11, KMG 12.

## Таблицы

| Таблица (модель) | Что хранит | Ключи и связи |
|---|---|---|
| `telemetry_sdmo_station` (`SdmoStation`) | станции СДМО всех НГДУ | локальный `id` — ключ станции во всей системе: на него ссылаются `fc_data.station_id`, курсоры и инциденты детекторов (`entity_id`). Уникальная пара `(abai_ngdu_id, sdmo_id)`, где `sdmo_id` — `stations.id` источника: он уникален только внутри своего НГДУ. `well_id` → `wells_well.id`. `type_1900` — тип станции. Строки не удаляются, только upsert |
| `telemetry_sdmo_fc_reg` (`SdmoFcReg`) | общий для всех НГДУ справочник регистров: `name`, `units`, `koef` | уникальная пара `(type_1900, addr)`. `sdmo_id` справочный: id в базе, откуда регистр пришёл первым, в разных НГДУ он разный |
| `telemetry_sdmo_fc_data` (`SdmoFcData`) | отсчёты станций, широкая строка: `r_<addr>` REAL на каждый адрес из `SDMO_REGISTERS` (108 адресов) | `station_id` = `SdmoStation.id`, внешнего ключа нет намеренно (COPY). Уникальность `(station_id, sdmo_id)`, индекс `(station_id, savetime)`. `abai_ngdu_id` продублирован для фильтров |
| `telemetry_well` (`Telemetry`) | замеры ЦИТС: `qv_liquid`, `qm_oil`, `qv_water`, `qm_water`, `oil_field` | `well_id` → `wells_well.id`. Индексы `(well_id, date_time)` и `(abai_ngdu_id, date_time)`. Уникального ключа нет: дубли отсекает загрузчик |
| `telemetry_tech_regime` (`TechRegime`) | режимы: `start_date`, `end_date`, `liquid`, `oil`, `water_cut` | `abai_id` уникален (id режима в ABAI). `abai_well_id` → `wells_well.abai_id`, а не `id` |

Станция привязывается к скважине по коду: `Station.code` → `Well.name`. Префикс заменяется по
`WELL_NAME_PREFIX_MAP` (`MLD_0177` → `VMB_0177`). Ищем только среди скважин своего НГДУ. Если зеркало
оргструктуры для НГДУ пусто, ищем по всем скважинам и пишем предупреждение в лог (`tasks/load_sdmo/loader.py`).
Типы станций: 1 — ШГН, 6 — ЭВН (`services/drive_segments.py`, `EVN_STATION_TYPES`). У типа 12 регистра 1999 нет
(`repositories/sdmo.py`).

## Регистры СДМО, которые читает код

Хранятся все 108 адресов из `SDMO_REGISTERS`, но код читает только эти. Константы — в начале `repositories/sdmo.py`.

| Регистр | Смысл | Где читается |
|---|---|---|
| 1991 | момент на штанге/валу. У ШГН отрицательный момент приходит как uint16 (65536 − x), см. `list_drive_stats(moment_wrap)` | R2 и R9 (`apps/detectors/{rod_breaks,load_imbalance}/config.py`), отчёт R2, пул доноров (`apps/compensation/services/pool_data.py`), карточка и обзор скважины, чат |
| 1998 | скорость ротора: у ШГН ход/мин (koef 0.1), у ЭВН об/мин | R2, R9, R10 (`apps/detectors/cits_events/config.py`), запасной признак работы в `services/drive.py`, состояние скважины, закрытие ремонтов по телеметрии (`apps/repairs/tasks/close_by_telemetry/`), `/sdmo-parameters` |
| 1614 | ток двигателя | `/sdmo-parameters` (`engine_current`), сводка привода `list_drive_stats` (обзор, чат). Для признака работы не используется: при остановке ток бывает больше нуля (`services/drive.py`) |
| 1997 | относительное заполнение насоса | карточка (`pump_fill`), пул доноров |
| 1999 | статус привода VLT, битовая маска | `services/drive.py`, `services/drive_segments.py`, матрица и сводка НГДУ (`get_last_vlt_status_by_well_ids`), карточка, состояние скважины, проверка R2, отчёт R2, пул доноров |

Коды 1999 описаны в `docs/integrations/vlt_status_1999.md`, koef по типам станций — в `docs/api/sdmo_scaling.md`.

## Загрузки

| Задача Celery | Когда (местное время, `TZ_NAME`) | Код |
|---|---|---|
| `telemetry.sdmo.incremental_load` | каждые 5 мин, отдельная запись beat на каждое НГДУ с настроенной базой | `tasks/load_sdmo/incremental_load.py` |
| `telemetry.wincc.incremental_load` | ежечасно в :20 | `tasks/load_telemetry/load_wincc.py` |
| `telemetry.wincc.reconcile` | 03:35 | там же |
| `telemetry.tech_regime.incremental_load` | 05:45 | `tasks/load_tech_regime/load_regime.py` |
| разовая заливка истории СДМО | вручную | `tasks/load_sdmo/bulk_load.py` |

**СДМО, инкремент.** Один прогон обрабатывает одно НГДУ, станции идут по очереди (`incremental_load.py`):
1. `load_dimensions` обновляет upsert'ом `fc_reg` и станции своего НГДУ и заново привязывает станции к скважинам.
2. Для каждой станции берётся курсор: `(max savetime, sdmo_id)` из нашей таблицы (`get_last_cursor_by_station`).
3. Строки новее курсора читаются keyset-пагинацией по `(savetime, id)` батчами по 100 тыс. Этот порядок попадает
   в индекс источника `trend`. Каждый батч пишется через COPY и сразу коммитится, поэтому после падения
   загрузка продолжается с курсора.
4. JSON `data` разворачивается в колонки `r_<addr>` (`loader.to_record`).
5. Станции, по которым пришли строки, передаются в `dispatch_detectors.delay("sdmo", [station.id…])`. Это
   диспетчер детекторов (`apps/detectors/tasks/dispatch/dispatch.py`), он запускает R2. Если брокер недоступен,
   вызов пропускается: станции догонит `detectors.sweep` (каждые 15 мин).

- Обрыв связи с MySQL (`OperationalError`) — до 5 повторов от последнего закоммиченного курсора, пауза 15 с × номер
  попытки. Если повторы кончились, прогон НГДУ падает. Закоммиченное остаётся, а диспетчер не зовётся.
- Блокировка: замок Redis `sdmo:incremental:<abai_ngdu_id>` (`tasks/load_sdmo/lock.py`). TTL 30 мин, фоновая
  задача продлевает его каждые 10 мин. Если замок занят, прогон пропускается. Если Redis недоступен, загрузка идёт
  без замка.
- Bulk держит тот же замок: TTL 60 мин, продление каждые 10 мин. Инкремент на это время пропускает прогоны.
  Замок упавшего bulk можно снять вручную: `redis-cli DEL sdmo:incremental:<id>`.
- Недоступный источник одного НГДУ роняет только свою задачу: у каждого НГДУ своя запись beat. Список записей
  строится из `configured_ngdus()` при импорте `entrypoints/celery.py`, то есть при старте beat. Уведомление
  о сбое СДМО шлёт не загрузчик, а пересчёт состояния скважин (`apps/wells/services/well_state/refresh.py`).
- Bulk (`bulk_load.py`) разбивает станции на шарды по оставшемуся числу строк (жадный LPT) и запускает по
  процессу на шард. Упавшая станция пропускается, тогда команда завершается с кодом 1, и повторный запуск
  догружает её от курсора. По умолчанию индексы не трогаются: `--rebuild-indexes` допустим только на пустой
  таблице или в окно обслуживания.

**WinCC/ЦИТС** (`load_wincc.py`). НГДУ грузятся по очереди внутри одной задачи. Ошибка одного НГДУ пишется в лог
и не останавливает остальные.
- Окно перечитки: от последнего нашего замера НГДУ минус 7 суток (`OVERLAP`). ЦИТС дописывает замеры задним
  числом.
- Раз в ночь источник сверяется за 90 суток (`RECONCILE_WINDOW`): замеры месторождения, молчавшего дольше недели,
  в окно перечитки не попадают. Ни id, ни времени вставки в таблицах ЦИТС нет.
- Загрузки одного НГДУ (часовая, ночная, ручная) идут по очереди — advisory-замок `lock_wincc_load`: уникального
  ключа у `telemetry_well` нет.
- Уже загруженные пары `(well_id, date_time)` из этого окна пропускаются. Источник читается батчами по 50 тыс.
  по `Meas_date`, граница батча включается (`>=`).
- Имя скважины собирается из `Oil_field` и `Well` (`wincc_well_name`, алиас `ZNT` → `ZHT`). Если скважины нет
  в `wells_well`, замер пропускается.
- Плановый прогон после каждого НГДУ проверяет свежесть замеров. Если новых замеров нет 3 ч, уходит уведомление
  `feed.cits_stale`, когда они снова пошли — `feed.cits_restored` (`apps/notifications/producers/feeds.py`).
- Диспетчер детекторов не зовётся: у R10 своё расписание.

**Техрежим** (`load_regime.py`).
1. Новые режимы: `id > max(abai_id)` батчами по 5000.
2. Перечитка режимов, действующих последние 60 суток (`dend >= сегодня − 60` или `dend` пуст). Изменённые режимы
   обновляются, недостающие создаются, пропавшие в ABAI удаляются. Если пропавших больше max(50, 5 %), это
   считается сбоем чтения и ничего не удаляется.
- Режимы без `dend` и режимы скважин, которых нет в `wells_well`, пропускаются.

**Время.** `savetime` СДМО и `date_time` ЦИТС копируются из источника без преобразования. Это местное наивное
время (`Asia/Atyrau`): см. `services/clock.py`, `services/well_rates.py`, docstring
`apps/wells/services/well_state/refresh.py`. Обе загрузки не пишут отсчёты позже `future_limit()` (сейчас + 1 сутки),
и такие отсчёты не участвуют в курсоре (`services/clock.py`). Время с поясом в запросе к местному приводит только
`/sdmo-drive-segments` (`to_local_naive` в `use_cases/list_sdmo_drive_segments_by_well_id.py`).

## HTTP

Префикс `/prs-analytics/api/telemetry/v1`, ответ в конверте `{"data": [...]}`. Для неизвестной скважины или
скважины без станций ответ — пустой список.

| Запрос | Что отдаёт |
|---|---|
| `GET /telemetry?well_id=&date_time_from=&date_time_to=` | замеры ЦИТС скважины по возрастанию времени (`TelemetryDTO`) |
| `GET /tech-regime?well_id=&start_date_from=&start_date_to=` | режимы скважины, ищутся по её `abai_id`, сортировка по `start_date` (`TechRegimeDTO`) |
| `GET /sdmo-parameters?well_id=&start_time=&end_time=` | ряд `rotor_speed`, `pump_moment`, `engine_current` по всем станциям скважины, пересчитанный по koef, с флагом `scaled` — `docs/api/sdmo_scaling.md` |
| `GET /sdmo-drive-segments?well_id=&start_time=&end_time=&no_data_gap_minutes=30` | отрезки состояния привода по коду 1999, отдельно по каждой станции — `docs/api/sdmo_drive_segments_api.md` |

Сервисы для других приложений: `SdmoRegisterScaler` (`services/sdmo_scale.py`), `drive_running` (`services/drive.py`),
`WellRatesService` (`services/well_rates.py`) — дебиты для карточки, матрицы и чата.

## Подводные камни

- **Мусор в 1999.** Встречаются −1, 9999, 9999999, 134250496, дробные значения, NaN. `vlt_status_kind` считает
  их мусором (`services/drive.py`), отрезки привода пропускают такие отсчёты. При этом `drive_running` по явным
  наборам кодов относит −1, 9999 и 134250496 к «стоит». Состояние скважины и сводки работают на `drive_running`.
  Это две разные классификации.
- **1999 приходит не в каждом отсчёте.** Он пуст в 70 % отсчётов ЖМГ и 15 % КМГ (`services/drive.py`). Без
  статуса признак работы берётся по оборотам 1998. Последний статус ищется в хвосте из 50 отсчётов станции
  (`VLT_STATUS_LOOKBACK_ROWS`).
- **Раздельные пакеты.** Часть станций пишет регистры отдельными строками с разницей в секунды (UVK_0444). В
  карточке каждый регистр берётся как последнее заполненное значение среди 50 строк (`merge_pump_tail`). `data`
  источника бывает списком пакетов: они сливаются, поздний ключ перекрывает ранний (`loader.merge_packets`).
  В отрезках привода из двух отсчётов с одинаковым `savetime` берётся последний пакет.
- **koef применяется только на выдаче.** В `fc_data` лежат сырые значения. Если у станции нет `type_1900`,
  отдаются сырые значения и `scaled=false`. Детекторы R2/R9 читают сырые значения: их пороги откалиброваны на них
  (`services/sdmo_scale.py`).
- **Новый регистр.** Значения регистров, которых нет в `SDMO_REGISTERS`, не сохраняются, загрузчик пишет об
  этом в лог. Для нового регистра нужны колонка, миграция и запись в кортеж. Уже загруженные строки
  загрузка не перечитывает: она только дописывает от курсора.
- **Ключ станции — пара `(abai_ngdu_id, sdmo_id)`.** Один `sdmo_id` в разных НГДУ — разные станции.
- **План в `WellRatesService`** — последний режим по `start_date`, даже если он уже закончился
  (`get_last_by_abai_well_ids`). Для план/факт на дату есть `get_current_by_abai_well_ids` с допуском `grace_days`.
- **`/sdmo-parameters` без лимита.** Без `start_time`/`end_time` эндпоинт отдаёт всю историю станций скважины.
- **`telemetry_well`:** `oil_field` хранится в написании ЦИТС (`ZNT`, а не `ZHT`). Колонки `gzu` и `otvod` загрузчик
  не заполняет.
- **Устаревшие docstring в `repositories/sdmo.py`.** Там 1999 описан как «станция онлайн / на связи». Актуальный
  смысл (код состояния привода) — в `services/drive.py`.

## Ручной запуск и тесты

```bash
cd src && python -m apps.telemetry.tasks.load_sdmo.incremental_load --ngdu 12
cd src && python -m apps.telemetry.tasks.load_sdmo.bulk_load --ngdu 9 --workers 4   # --stations 1,2 --rebuild-indexes
cd src && python -m apps.telemetry.tasks.load_telemetry.load_wincc                  # --ngdu ZHMG --since 2023-11-01
cd src && python -m apps.telemetry.tasks.load_tech_regime.load_regime               # --reread-days 365
```

Тесты лежат в `tests/` и работают на заглушках, без БД: `cd src && pytest apps/telemetry/tests`. При импорте
модулей читаются настройки, поэтому нужен `src/.env`.
