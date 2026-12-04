# Выкат на прод

> **Статус на 04.12.2026:** собрано по compose-файлам, `makefile` и выкатам сентября–ноября 2026.

Пошаговый порядок выката бэкенда. Агент читает его перед любым действием на проде.

**Главное правило для агента:** на проде только чтение. `git pull`, миграции, перезапуск контейнеров, дампы и
задачи, которые пишут в базу, — только после явного «да» пользователя в чате, по одному шагу.

## Что где

- Сервер — 10.32.10.90, репозиторий — `/webapps/prs_back/prs_effectiveness_backend`, ветка `main`.
- Контейнеры:

  | Контейнер | Что | Compose |
  |---|---|---|
  | `prs_eff_api` | API, uvicorn, `API_WORKERS` воркеров (по умолчанию 3) | `deploy/app/api.docker-compose.yml` |
  | `prs_eff_celery_worker` | задачи Celery | `deploy/app/celery.docker-compose.yml` |
  | `prs_eff_celery_beat` | расписание | там же |
  | `prs_eff_flower` | мониторинг Celery, порт 5556 | там же |
  | `prs_eff_kbrs_poller` | опросчик замеров КБРС | `deploy/app/kbrs-poller.docker-compose.yml` |
  | `prs_eff_redis` | брокер и сигналы | `deploy/redis/docker-compose.yml` |

- **Код подключён в контейнеры томом** (`src/` → `/src`, `deploy/app/compose.common.yml`). После `git pull`
  достаточно перезапустить контейнеры, пересобирать образ не нужно.
- Настройки — `src/.env`. Контейнеры Celery дополнительно читают `deploy/app/docker.env`. Его нет в git, он сделан
  из `src/.env` заменой адресов БД. Поменялись доступы к БД в `src/.env` — пересоздать `docker.env` руками.
- Дампы перед изменением данных — в `/webapps/prs_back/exports/`.

## Порядок

1. **PR слит в `main`.** Сливает пользователь.
2. **Посмотреть, что в PR:** миграции (`src/migrations/versions/`), новые задачи и записи beat
   (`src/entrypoints/celery.py`), новые переменные `.env`, зависимости (`pyproject.toml`, `uv.lock`), Dockerfile,
   compose, разовые скрипты из описания PR. От этого зависят шаги ниже.
3. **Новые переменные `.env`** — пользователь добавляет их в `src/.env` до перезапуска. Флаги по умолчанию
   выключены (`WELL_STATE_REFRESH_ENABLED`, `DYNAMOGRAM_AI_FUND_ENABLED`, `NOTIFICATIONS_ENABLED`).
4. **Дамп**, если выкат переписывает данные (пересчёт, перенос, массовый UPDATE): `pg_dump -Fc` затронутых таблиц в
   `/webapps/prs_back/exports/<что>_before_<PR>_<дата>.dump`.
5. **`git pull`** в папке репозитория. Делает пользователь: у пользователя `dlc` не хватает прав, нужен root.
6. **Миграции**, если они есть:

   ```bash
   docker exec prs_eff_celery_worker sh -c 'cd /src && alembic heads'          # голова должна быть одна
   docker exec prs_eff_celery_worker sh -c 'cd /src && alembic upgrade head'
   docker exec prs_eff_celery_worker sh -c 'cd /src && alembic current'        # = head
   ```

   Две головы — сначала merge-миграция отдельным PR. Такое уже было после параллельных PR.
7. **Перезапуск** — см. таблицу ниже.
8. **Разовые шаги из PR** (перекачка, пересчёт, backfill) — сначала с `--dry-run`, если скрипт его умеет. Если числа
   ожидаемые, запустить по-настоящему. Долгие шаги — в фоне:

   ```bash
   docker exec -d prs_eff_celery_worker sh -c 'cd /src && python -m apps.<…> > /tmp/<имя>.log 2>&1'
   ```

9. **Проверка** — см. ниже.
10. **Фронт** меняется только после того, как бэкенд выкачен и проверен.

## Что перезапускать

| Что изменилось | Команда |
|---|---|
| эндпоинты, DTO, use cases | `docker restart prs_eff_api` |
| задачи, расчёты, загрузчики, промпты LLM | `docker restart prs_eff_celery_worker` |
| расписание beat, новые задачи | `docker restart prs_eff_celery_beat prs_eff_celery_worker` |
| `apps/kbrs`, клиент КБРС | `docker restart prs_eff_kbrs_poller` |
| `src/.env` | перезапустить все контейнеры, которые читают переменную; при сомнении — все |
| общий код, несколько приложений сразу | `docker restart prs_eff_celery_worker prs_eff_celery_beat prs_eff_flower prs_eff_api` |
| `pyproject.toml`, `uv.lock`, Dockerfile, compose | пересборка: `make up-api`, `make up-celery`, `make up-kbrs-poller` |

`make up-*` пересобирает образ (`--build`) и пересоздаёт контейнеры — это дольше и нужно только в последней строке.

## Проверка

- **Логи без ошибок.** Логи пишутся в UTC: местное время = UTC + 5 ч.

  ```bash
  docker logs --since 15m prs_eff_celery_worker 2>&1 | grep -iE 'error|traceback' | tail -20
  docker logs --since 15m prs_eff_api 2>&1 | grep -iE 'error|traceback' | tail -20
  ```

- **Изменённая задача — двумя запусками подряд.** Первый запуск проходит всегда, ошибка «attached to a different
  loop» проявляется на втором (`docs/pitfalls.md`, раздел «Celery и код»).
- **Изменённый эндпоинт** — запрос к API на сервере, ответ 200 и ожидаемые поля.
- **Flower не показывает сбои по одному НГДУ:** загрузчики ловят ошибку источника внутри задачи и завершаются с
  `success`. Смотреть логи.
- **Разовый пересчёт** — сверить числа «до» и «после» на 2–3 знакомых скважинах.

## Откат

- **Код:** кнопка Revert на странице PR → слить revert-PR → `git pull` на сервере → перезапуск по таблице.
  На сервере не делать `git checkout` на старый коммит: ветка уйдёт из `main`, и следующий `pull` запутается.
- **Миграция:** откатить на ревизию до PR
  (`docker exec prs_eff_celery_worker sh -c 'cd /src && alembic downgrade <ревизия>'`) **до** отката кода, пока
  файл миграции ещё есть.
- **Данные** — из дампа шага 4 (`pg_restore` нужных таблиц).

## Чего здесь нет

Доступ к серверу (VPN, PAM, учётные записи) в репозиторий не записывается.
