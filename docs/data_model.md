# Карта таблиц

> **Статус на 04.12.2026:** собрано по моделям `src/apps/*/models` в `main` cf18678. Все модели подключены в
> `src/apps/models_registry.py`; таблицы создаются миграциями Alembic (`src/migrations/`).

Своя база — PostgreSQL (`session_makers["app"]`). Ниже основные таблицы и ключи, по которым они связаны. Полный
список колонок — в моделях. Термины — [glossary.md](glossary.md).

## Два ключа скважины

- `wells_well.id` — наш id. Его отдаёт API и по нему ссылаются **наши расчёты**: состояние, детекторы, компенсация,
  уведомления, станции СДМО, замеры ЦИТС.
- `wells_well.abai_id` — id скважины в ABAI (`emg.well.id`). По нему ссылаются **зеркала ABAI**: статусы, ГЗУ,
  категории, способ эксплуатации, ГДИС, техрежим, оргпривязки.
- У `repairs_repair` есть оба поля, но загрузчик заполняет только `abai_well_id`, а `well_id` пуст
  (`apps/repairs/repositories/repair.py`). Ремонты со скважиной связывать только по `abai_well_id`.

Зеркала ABAI держат `abai_id` своей строки (`AbaiIdMixin`) и ссылаются друг на друга по `abai_id`, а не по нашему id.

## Скважины и оргструктура

| Таблица | Что хранит | Ключи и связи |
|---|---|---|
| `wells_well` | скважины | `id`, `abai_id`, `name`; координаты → `wells_coord.abai_id` |
| `org`, `org_type` | оргструктура ABAI (НГДУ, цеха…) | `abai_id`; у НГДУ тип 10 (`NGDU_ORG_TYPE`, `src/shared/constants/ngdu.py`) |
| `wells_well_org` | привязка скважины к оргструктуре по периодам | `abai_well_id` → `wells_well.abai_id` |
| `oil_fields` | месторождения: префикс + НГДУ | `ngdu_id` → `org.id`; уникально (`prefix`, `ngdu_id`) |
| `org_ngdu` | отдельная таблица НГДУ (только `name`); читает только чат ПРС (`apps/ai_assistant/ai/chat_assistant/tools.py`). Для НГДУ используйте `org` | — |
| `org_brigade`, `org_unique_brigade` | бригады из ABAI и уникальные бригады по НГДУ | `org_unique_brigade.ngdu_id` → `org.id` |

## Зеркала ABAI (`apps/wells`)

| Таблица | Что хранит | Связь со скважиной |
|---|---|---|
| `wells_well_status` (+ `_type`, `_reason`) | статусы скважины по периодам, местное время | `abai_well_id` |
| `wells_tech`, `wells_tech_type`, `wells_tech_history`, `wells_well_tech` | ГЗУ и другие объекты, привязка скважин с номером отвода | `wells_well_tech.abai_well_id` |
| `wells_well_category` (+ `_type`), `wells_well_geo`, `wells_geo` (+ `_type`) | категория и горизонт по периодам | `abai_well_id` |
| `wells_well_expl` (+ `_type`) | способ эксплуатации по периодам | `abai_well_id` |
| `wells_gdis_current`, `wells_gdis_current_value`, `wells_gdis_metric` | исследования ГДИС | `abai_well_id` |
| `telemetry_tech_regime` | техрежим: план по жидкости и нефти | `abai_well_id` |
| `repairs_repair_type` | справочник видов работ | `abai_id` |

## Телеметрия (`apps/telemetry`)

| Таблица | Что хранит | Ключи и связи |
|---|---|---|
| `telemetry_sdmo_station` | станции СДМО всех НГДУ | наш `id`; в источнике — (`abai_ngdu_id`, `sdmo_id`); `well_id` → `wells_well.id`; `type_1900` |
| `telemetry_sdmo_fc_data` | отсчёты станций: колонка на регистр (`r_1991`, `r_1999`…) | `station_id` = `telemetry_sdmo_station.id` (без FK); `savetime` |
| `telemetry_sdmo_fc_reg` | справочник регистров: `koef`, `units` | (`type_1900`, `addr`) |
| `telemetry_well` | замеры ЦИТС из WinCC: Qж, Qн, вода, ГЗУ, отвод | `well_id` → `wells_well.id` |

## Состояние скважины (`apps/wells`)

| Таблица | Что хранит | Ключи |
|---|---|---|
| `wells_well_state` | итоговое состояние скважины (`docs/api/well_state_api.md`) | `well_id` |
| `wells_drive_state` | подтверждённое состояние привода станции и кандидат на смену | `station_id` → `telemetry_sdmo_station.id` |
| `wells_state_run` | последний прогон расчёта по НГДУ | — |
| `wells_well_status_history` | ручной статус «работает / не работает». Карточка и чат его читают, но писателя в коде нет — таблица пустая, `status` в карточке всегда `null` | `well_id` |
| `wells_fund_revision` | ревизия фонда (оборудование) | `well_id` |

## Ремонты (`apps/repairs`, `apps/kbrs`)

| Таблица | Что хранит | Ключи и связи |
|---|---|---|
| `repairs_repair` | ремонты из ABAI | `abai_id`; `abai_well_id` → `wells_well.abai_id` (`well_id` не заполняется); вид работ → `repairs_repair_type.abai_id`; `abai_repair_type_id` — тип (ПРС/КРС…) |
| `repairs_repair_brigade` | бригады ремонта | → `repairs_repair.id`, `org_unique_brigade.id` |
| `repairs_spo`, `repairs_spo_event` | СПО и события в них | `well_id`; файл → `files_file.id`. Модели лежат в `apps/wells/models/` |
| `kbrs_measure` | замеры СПО, снятые опросчиком КБРС | файл → `files_file.id` |
| `repairs_dynamogram` | динамограммы | `well_id`; файл → `files_file.id`. Модель в `apps/wells/models/` |
| `repairs_repair_docs`, `repairs_repair_reports` | документы ремонта из ABAI, отчёты | у отчёта `well_id`, `second_well_id` → `wells_well.id` |
| `repairs_transport` | путевые листы УТО | → `repairs_repair.id` |
| `repairs_repair_analytics` | сводная аналитика ремонта | → `repairs_repair.id` |
| `repairs_repair_analytics_spo`, `_dynamogram`, `_brigade_error_screen` | что попало в аналитику | → `repairs_repair_analytics.id` |
| `repairs_repair_ai_analysis`, `repairs_spo_ai_result`, `repairs_dynamogram_ai_result` | ИИ-выводы | → аналитика / СПО / динамограмма |
| `repairs_repair_kpi` | KPI ремонта | → `repairs_repair_analytics.id` |

## Детекторы (`apps/detectors`)

| Таблица | Что хранит | Ключи и связи |
|---|---|---|
| `detectors_detector` | реестр правил R2, R9, R10 | `code` |
| `detectors_finding` | находки (одно срабатывание) | `detector_code`, `well_id` |
| `detectors_incident` | эпизоды | `detector_code`, `well_id`; уровень, статус, `payload` с уликами |
| `detectors_cursor` | докуда правило разобрало ленту источника | `detector_code` + сущность |
| `detectors_verification` (+ `_history`) | итог проверки эпизода R2 | → `detectors_incident.id` |
| `detectors_conclusion` (+ `_feedback`) | ИИ-заключения и оценки технологов | → `detectors_incident.id` |
| `detectors_daily_sheet` (+ `_delivery`), `detectors_r2_loss_report` | ведомости, отчёт «Обрыв штанг», журнал рассылки | файл → `files_file.id` |
| `detectors_tech_signals_report` | отчёт «Сигналы для технолога» на дату и НГДУ, судьба письма | `ngdu_id` → `org.id`; файл → `files_file.id` |

## Компенсация, уведомления, файлы, GPS

| Таблица | Что хранит | Ключи и связи |
|---|---|---|
| `compensation_loss` | потери | `well_id` |
| `compensation_donor` | пул доноров | `well_id` |
| `compensation_recommendation` | пары «потеря → донор», открыта, пока `closed_at` пуст | → `compensation_donor.id`; `loss_well_id` → `wells_well.id` |
| `notifications_notification` (+ `_view`) | журнал уведомлений, строки не меняются | `well_id` |
| `files_file` | объекты в S3 (динамограммы, СПО, отчёты) | на него ссылаются по `file_id` |
| `gps_unit`, `gps_message` | машины и точки треков «Аргуса» | `gps_message.unit_id` → `gps_unit.id` |

## Чужие базы

Модели источников лежат в `src/shared/integrations/*/models.py` и в нашей базе не создаются: ABAI (схема `emg`),
СДМО, WinCC, CM. Из них только читаем.
