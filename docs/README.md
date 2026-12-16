# Документация бэкенда

## С чего начать

1. [overview.md](overview.md) — процессы, источники данных, приложения, расписание задач.
2. [glossary.md](glossary.md) — термины предметной области и коды (ПРС, СПО, ГЗУ, статусы ABAI, НГДУ, регистры).
3. [data_model.md](data_model.md) — основные таблицы и связи, два id скважины.
4. [pitfalls.md](pitfalls.md) — что уже ломалось: время, пустые ответы ABAI, контекст LLM, Celery.
   Выкат на прод — [deploy.md](deploy.md).
5. README приложения, которое меняете:
   [скважины](../src/apps/wells/README.md), [ремонты](../src/apps/repairs/README.md),
   [телеметрия](../src/apps/telemetry/README.md), [детекторы](../src/apps/detectors/README.md)
   (R2 — [rod_breaks](../src/apps/detectors/rod_breaks/README.md),
   R9 — [load_imbalance](../src/apps/detectors/load_imbalance/README.md),
   R10 — [cits_events](../src/apps/detectors/cits_events/README.md)),
   [контур компенсации](../src/apps/compensation/README.md), [МРП и ЧРФ](../src/apps/kpi/README.md).

В начале каждого документа стоит строка «Статус на …»: реализовано или нет и каким PR. Текст под ней написан на
дату документа и задним числом не правится.

## Папки

| Папка | Что внутри | В git |
|---|---|---|
| `api/` | описания API для фронта | да |
| `methods/` | действующие правила расчёта и каталоги | да |
| `integrations/` | внешние источники: что в них есть и как читать | да |
| `plans/` | планы фич: зачем, варианты, принятые решения | да |
| `research/` | разведки, аудиты, ответы на вопросы заказчика | да |
| `_local/` | техописание для заказчика, HTML-отчёты, сырые выгрузки | нет, `.gitignore` |

## API для фронта — `api/`

Все описания сверены с кодом `main` 62a5bff 04.12.2026. Общее для всех эндпоинтов — префиксы, конверт ответа и
**фактический формат ошибок** — в [api/README.md](api/README.md).

| Документ | О чём | PR |
|---|---|---|
| [well_state_api.md](api/well_state_api.md) | блок `state` — итоговое состояние скважины в матрице и карточке | #49, #51 |
| [well_timeline_api.md](api/well_timeline_api.md) | хронология: сигнал → поломка → ремонт | #50 |
| [well_overview_api.md](api/well_overview_api.md) | `GET /wells/{id}/overview` — сводка по скважине | #52 |
| [well_chat_api.md](api/well_chat_api.md) | скважинный ИИ-чат, ответ в Markdown | #53 |
| [ai_conclusion_api.md](api/ai_conclusion_api.md) | ИИ-заключения по эпизодам R2/R9, история, оценка технолога | #1, #32 |
| [r2_interpretation_api.md](api/r2_interpretation_api.md) | R2: стадии сигнала и итог | #80 |
| [daily_sheet_api.md](api/daily_sheet_api.md) | суточная ведомость R2/R9, рассылка | #2, #6, #7, #33, #34 |
| [tech_signals_report_api.md](api/tech_signals_report_api.md) | отчёт «Сигналы для технолога» по НГДУ: R2 и R9 без ремонта | не слит |
| [sdmo_drive_segments_api.md](api/sdmo_drive_segments_api.md) | отрезки работы привода для графика | #79 |
| [sdmo_scaling.md](api/sdmo_scaling.md) | пересчёт регистров СДМО по `koef` | #3 |

## Правила и методики — `methods/`

| Документ | О чём |
|---|---|
| [crf_calculation.md](methods/crf_calculation.md) | как считается ЧРФ (часто ремонтируемый фонд) |
| [r2_verification.md](methods/r2_verification.md) | проверка тревог R2 независимыми данными; правила v1–v2, с 20.11.2026 действует v3 |
| [notifications_events.md](methods/notifications_events.md) | каталог событий уведомлений |

## Внешние источники — `integrations/`

| Документ | О чём |
|---|---|
| [abai_well_category_geo.md](integrations/abai_well_category_geo.md) | ABAI: категория скважины и горизонт |
| [abai_well_passport.md](integrations/abai_well_passport.md) | ABAI: из чего собрать паспорт скважины (кода нет) |
| [gzu_mirror.md](integrations/gzu_mirror.md) | зеркало привязки скважин к ГЗУ — памятка |
| [vlt_status_1999.md](integrations/vlt_status_1999.md) | коды статуса привода VLT (регистр 1999 СДМО) |
| [argus_api.md](integrations/argus_api.md) | API «Аргус» — GPS транспорта |

Сбои источников и защита от них — [research/integration_pitfalls_audit.md](research/integration_pitfalls_audit.md).

## Планы — `plans/`

| План | Статус |
|---|---|
| [well_state_plan.md](plans/well_state_plan.md) — итоговое состояние скважины | реализовано, #49 |
| [well_timeline_plan.md](plans/well_timeline_plan.md) — хронология событий | реализовано, #50 |
| [production_profile_periods_plan.md](plans/production_profile_periods_plan.md) — профиль добычи по периодам | реализовано, #55 |
| [compensation_preemption_plan.md](plans/compensation_preemption_plan.md) — перехват доноров крупными потерями | реализовано, #58 |
| [donor_pool_methodology_plan.md](plans/donor_pool_methodology_plan.md) — пул доноров по методике, подбор по ГЗУ | реализовано, #60 |
| [r2_losses_report_plan.md](plans/r2_losses_report_plan.md) — отчёт «Обрыв штанг» | реализовано, #65 |
| [abai_category_geo_mirror_plan.md](plans/abai_category_geo_mirror_plan.md) — зеркало категорий и горизонтов | реализовано, #75 |
| [r2_interpretation_plan.md](plans/r2_interpretation_plan.md) — новая интерпретация сигнала R2 | реализовано, #80 |
| [notifications_plan.md](plans/notifications_plan.md) — уведомления | реализовано, #82, #83, #85 |
| [compensation_decline_losses_plan.md](plans/compensation_decline_losses_plan.md) — потери при падении дебита | бэкенд реализован, #88 |
| [r2_drive_gate_plan.md](plans/r2_drive_gate_plan.md) — гейт R2 по статусу привода | **не реализовано** |
| [tech_signals_report_plan.md](plans/tech_signals_report_plan.md) — отчёт «Сигналы для технолога» (R2, R9) | бэкенд в ветке, PR не слит |

## Разведки и аудиты — `research/`

| Документ | О чём |
|---|---|
| [detectors_r2_r9_answers.md](research/detectors_r2_r9_answers.md) | ответы на вопросы: что реализовано по R2 и R9 (срез 29.10.2026, R2 с тех пор изменён) |
| [integration_pitfalls_audit.md](research/integration_pitfalls_audit.md) | аудит интеграций: сбой источника → неверные данные у нас |
| [donor_methodology_recon.md](research/donor_methodology_recon.md) | данные под методику подбора доноров |
| [donor_gzu_test_criteria.md](research/donor_gzu_test_criteria.md) | тест методики доноров: критерии попадания в пул |

## Не в git — `_local/`

| Папка | Что внутри |
|---|---|
| `_local/ai_assistant_tech_doc/` | техописание модуля «ИИ-ассистент» для заказчика: обзорная, подробная и полная версии (md + docx), рисунки, план, заметки с найденными в коде дефектами |
| `_local/reports/` | HTML-отчёты: «Доноры по ГЗУ — тест», «R2 и пуски привода» |
| `_local/data/` | скрипты и выгрузки с прода к плану R2 |

## Как добавлять документ

- Описание API для фронта — в `api/`, план фичи — в `plans/`, разведку источника — в `integrations/` или
  `research/`. Имя — `snake_case`, у плана суффикс `_plan`, у API — `_api`.
- Сразу под заголовком — строка `> **Статус на ДД.ММ.ГГГГ:** …`. Когда фичу слили, обновить её и строку в этом
  оглавлении.
- В коде ссылаться путём от корня репозитория: `docs/plans/<имя>.md`.
