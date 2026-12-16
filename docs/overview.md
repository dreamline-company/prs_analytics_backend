# Обзор бэкенда

> **Состояние на 04.12.2026**, код `main` 62a5bff. Сведения взяты из кода: `src/apps/api.py`, `src/apps/ws.py`,
> `src/entrypoints/celery.py`, `src/shared/database/sql/setup.py`, `deploy/app/`.

Один бэкенд на FastAPI и Celery обслуживает два фронта: цифровой двойник с ИИ-ассистентом
(`ai-digital-twin-front`) и экраны эффективности ПРС (`prs`). Бэкенд собирает данные из промысловых систем,
считает по ним состояние скважин, детекторы, KPI и контур компенсации и отдаёт результат по HTTP и WebSocket.

## Процессы

| Процесс | Что делает | Compose / make |
|---|---|---|
| `api` | uvicorn, 3 воркера, порт 8000 | `deploy/app/api.docker-compose.yml`, `make up-api` |
| `celery_worker` | выполняет задачи | `deploy/app/celery.docker-compose.yml`, `make up-celery` |
| `celery_beat` | запускает задачи по расписанию (ниже) | там же |
| `flower` | мониторинг Celery, порт 5555 | там же |
| `kbrs_poller` | постоянный опросчик замеров СПО из КБРС (Toucan) | `deploy/app/kbrs-poller.docker-compose.yml`, `make up-kbrs-poller` |
| `redis` | брокер Celery и сигналы уведомлений | `deploy/redis/docker-compose.yml`, `make up-redis` |

Все контейнеры читают `src/.env` (переменные — `src/core/settings/base.py`). Прод — сервер 10.32.10.90.

Префиксы: HTTP — `/prs-analytics/api`, WebSocket — `/prs-analytics/ws`, Swagger — `/prs-analytics/api/docs/`.
Ответы HTTP — в конверте `{"data": ...}`, ошибки — стандартный `{"detail": "..."}` FastAPI без машинного кода
(`docs/api/README.md`).

## Источники данных

| Источник | Что берём | Подключение | Код |
|---|---|---|---|
| Своя БД (PostgreSQL) | всё, что считаем и храним | `session_makers["app"]` | `src/apps/*/models` |
| ABAI (PostgreSQL `abai_integration`, схема `emg`) | скважины, оргструктура, статусы, ремонты и работы, ГЗУ, категории и горизонты, способ эксплуатации, ГДИС, добыча | `session_makers["abai"]` | `shared/integrations/abai/` |
| СДМО — станции управления (MySQL, своя база на НГДУ) | телеметрия приводов: момент, скорость, ток, статус привода (регистр 1999) | `SDMO_<НГДУ>_ASYNC_DATABASE_URL` | `shared/integrations/sdmo/`, `apps/telemetry/` |
| WinCC / ЦИТС (MSSQL, 4 НГДУ) | замеры дебитов | `session_makers["*_telemetry"]` | `shared/integrations/wincc/` |
| CM | бригады, экраны нарушений ТБ | `session_makers["cm"]` | `shared/integrations/cm/` |
| КБРС (Toucan) | замеры СПО | HTTP, процесс `kbrs_poller` | `shared/integrations/kbrs/`, `apps/kbrs/` |
| УТО | путевые листы транспорта | HTTP | `shared/integrations/uto/` |
| «Аргус» | GPS-треки транспорта ЭМГ | HTTP | `shared/integrations/argus/`, `apps/gps/` |
| Сводки ПРС из почты | xlsx-сводки бригад | внешний парсер шлёт их в `POST /repairs/v1/summaries/parsed` | `apps/repairs/` |
| S3 / MinIO | динамограммы, файлы СПО, документы ремонтов, отчёты | `S3_*` | `shared/database/s3/` |
| LLM (OpenAI-совместимый API) | ИИ-заключения, чаты, разбор динамограмм | `LLM_*` | `apps/ai_assistant/` |
| SMTP | рассылка ведомостей и отчётов «Обрыв штанг», «Сигналы для технолога» | `SMTP_*` | `shared/integrations/mail/` |

Подводные камни интеграций (пустой ответ источника, частичные данные) — `docs/research/integration_pitfalls_audit.md`.

## Приложения

| Приложение | Что делает | HTTP / WS | Подробно |
|---|---|---|---|
| `wells` | скважины: матрица, карточка, итоговое состояние, хронология, сводка, профиль добычи, динамограммы; зеркала ABAI (статусы, ГЗУ, категории, способ эксплуатации, ГДИС) | `/wells/v1/wells` (роутер `/twin` есть в коде, но не подключён) | `src/apps/wells/README.md`, `docs/api/well_*_api.md` |
| `repairs` | ремонты и синхронизация с ABAI, источники ремонта (документы, динамограммы, СПО, транспорт), аналитика и ИИ-вывод, сводки ПРС, МРП | `/repairs/v1/{repairs,analytics,summaries,mrp}` | `src/apps/repairs/README.md` |
| `telemetry` | загрузка СДМО, WinCC, техрежима; параметры СДМО и отрезки привода | `/telemetry/v1/{telemetry,sdmo-parameters,sdmo-drive-segments,tech-regime}` | `src/apps/telemetry/README.md`, `docs/api/sdmo_*.md` |
| `detectors` | правила R2, R9, R10, итог сигнала R2, ИИ-заключения, суточные ведомости, отчёты «Обрыв штанг» и «Сигналы для технолога» | `/detectors/v1/{incidents,findings,conclusions,reports}` | `src/apps/detectors/README.md` |
| `compensation` | контур компенсации: потери, пул доноров, подбор доноров | `/compensation/v1/{losses,donors,contour}` | `src/apps/compensation/README.md` |
| `kpi` | KPI бригад, сводка НГДУ, МРП и ЧРФ | `/kpi/v1/*`, WS `/kpi/v1/main-kpi` | `src/apps/kpi/README.md`, `docs/methods/crf_calculation.md` |
| `org` | НГДУ, месторождения, бригады | `/org/v1/{ngdu,oil-fields,brigades}` | — |
| `notifications` | журнал уведомлений, рассылка по WebSocket | `/notifications/v1/notifications`, WS `/notifications/...` | `docs/plans/notifications_plan.md`, `docs/methods/notifications_events.md` |
| `ai_assistant` | LangGraph-агенты: скважинный чат и чат ПРС | WS `/ai-assistant/v1/wells/...`, `/ai-assistant/v1/prs/...` | `docs/api/well_chat_api.md` |
| `files` | выдача файлов из S3 по ссылке | `/files/v1/files/{file_id}` | — |
| `gps` | загрузка треков «Аргуса» | — | `docs/integrations/argus_api.md` |
| `kbrs` | опросчик замеров СПО | — | — |

Слои внутри приложения и правила кода — `CLAUDE.md` и `AGENTS.md` в корне репозитория. Термины — [glossary.md](glossary.md), таблицы — [data_model.md](data_model.md), известные ловушки — [pitfalls.md](pitfalls.md).

## Расписание Celery beat

Время местное (`TZ_NAME = Asia/Atyrau`).

| Когда | Задача | Что делает |
|---|---|---|
| каждые 5 мин | `telemetry.sdmo.incremental_load` | телеметрия СДМО, отдельно по каждому НГДУ; после загрузки диспетчер запускает R2 |
| каждые 5 мин (:02, :07…) | `wells.state.refresh` | итоговое состояние скважин; только при `WELL_STATE_REFRESH_ENABLED` |
| каждые 15 мин | `detectors.sweep` | догоняет станции, по которым не прошёл R2 |
| каждые 15 мин | `repairs.fetch.docs`, `repairs.fetch.dynamograms` | документы и динамограммы ремонтов |
| каждые 15 мин (:07…) | `gps.tracks.incremental` | треки «Аргуса» |
| :10 и :40 | `wells.dynamograms.analyze` | ИИ-разбор динамограмм фонда; только при `DYNAMOGRAM_AI_FUND_ENABLED` |
| :12 и :42 | `repairs.sync` | ремонты из ABAI |
| каждые 30 мин | `repairs.link_spo` | привязка СПО к ремонтам — страховка, основной путь — событие от опросчика КБРС |
| :10 | `wells.well_status.incremental_load` | статусы скважин из ABAI |
| :15 | `compensation.assign_donors` | подбор доноров под потери |
| :20 | `telemetry.wincc.incremental_load` | замеры дебитов WinCC |
| :20 | `repairs.close_by_telemetry` | закрывает ремонты, у которых скважина уже работает по ЦИТС/СДМО, а ABAI их ещё не закрыл |
| :30 | `detectors.rod_breaks.verify` | итог сигнала R2 |
| :30 | `repairs.analytics.sweep` | аналитика ремонтов — страховка: основной запуск по событию от источников |
| :40 | `detectors.cits_events.run_incidents` | R10 за сегодняшние неполные сутки |
| каждые 2 ч, :50 | `repairs.fetch.transport` | путевые листы УТО |
| каждые 6 ч, :40 | `repairs.fetch.spo_toucan` | СПО напрямую из Toucan — запасной путь для ремонтов без замеров |
| 03:35 | `telemetry.wincc.reconcile` | сверка замеров WinCC за 90 суток, добирает дописанные задним числом |
| 04:10 | `detectors.load_imbalance.run_incidents` | R9 за вчера |
| 04:40 | `org.sync` | оргструктура ABAI |
| 04:50 | `gps.units.sync` | справочник машин «Аргуса» |
| 05:00 | `gps.tracks.incremental` | перечитка треков за 72 ч |
| 05:15 | `wells.well_org.incremental_load` | привязки скважин к оргструктуре |
| 05:20 | `wells.tech.sync` | зеркало ГЗУ |
| 05:25 | `wells.category_geo.sync` | категории и горизонты |
| 05:30 | `wells.well_expl.incremental_load` | способ эксплуатации |
| 05:40 | `wells.gdis.incremental_load` | ГДИС |
| 05:45 | `telemetry.tech_regime.incremental_load` | техрежим |
| 06:10 | `compensation.build_pool` | пул доноров |
| 06:30 | `detectors.cits_events.run_incidents` | R10 за вчера |
| 07:30 | `detectors.daily_sheet.build` | суточные ведомости R2/R9 |
| 07:35 | `detectors.r2_loss_report.build` | отчёт «Обрыв штанг» |
| 07:40 | `detectors.tech_signals_report.build` | отчёт «Сигналы для технолога» по НГДУ |
| 07:50 | `detectors.daily_sheet.mail` | рассылка ведомостей |

Не в расписании, запускаются вручную: загрузка скважин (`apps/wells/tasks/load_wells`), месторождения
(`apps/org/tasks/fill_oil_fields`), ревизия фонда (`apps/wells/tasks/load_fund_revision`), перекачка динамограмм
(`apps/wells/tasks/load_dynamograms/refetch_rejected.py`).

## Флаги в `.env`

| Флаг | По умолчанию | Что включает |
|---|---|---|
| `WELL_STATE_REFRESH_ENABLED` | `false` | пересчёт итогового состояния скважин каждые 5 минут |
| `DYNAMOGRAM_AI_FUND_ENABLED` | `false` | ИИ-разбор всех динамограмм фонда |
| `NOTIFICATIONS_ENABLED` | `false` | запись уведомлений в журнал; чтение журнала и WS работают при любом значении |

## Время

Детекторы, ведомости и сводки считают по местному времени (`Asia/Atyrau`, UTC+5). Статусы скважин и ремонты
ABAI хранятся в местном наивном времени (`apps/wells/models/well_status.py`).
