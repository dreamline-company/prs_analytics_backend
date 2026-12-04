# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

**Setup:**
```bash
uv sync                      # install dependencies
. .venv/bin/activate         # activate venv
```

**Run locally (outside Docker):**
```bash
# All commands that import project code must run from src/ (Python path root)
cd src && uvicorn entrypoints.server:app --reload
```

**Migrations (run from `src/`):**
```bash
cd src && alembic upgrade head
cd src && alembic revision --autogenerate -m "description"
```

**Lint:**
```bash
ruff check src/
ruff format src/
```

**Tests (run from `src/`: settings read `.env` from the current directory, so collection fails from the repo root):**
```bash
cd src && pytest
```
Unit tests mock the databases. DB integration tests (`apps/repairs/tests/test_link_spo_db.py`) run only when `REPAIRS_TEST_DATABASE_URL` points to a disposable PostgreSQL.

**Deploy to production:** before any deploy, rollout, migration or container restart on the server, read `docs/deploy.md` and follow it step by step. Production is read-only for agents: `git pull`, migrations, restarts, dumps and data-writing scripts run only after the user's explicit "yes" in chat, one step at a time. Do not run `make up-*` to "deploy": it rebuilds images and is needed only when dependencies, the Dockerfile or compose files change.

**Docker locally:**
```bash
make up-redis      # start Redis
make up-api        # build and start FastAPI + uvicorn
make up-celery     # build and start Celery worker, beat and Flower
make logs-api TAIL=100 FOLLOW=1
```

**Run a task script directly:**
```bash
cd src && python -m apps.wells.tasks.load_wells.load_wells
```

## Architecture

### Python path root

All imports are absolute from `src/`. The `src/` directory is the Python root:
```python
from apps.kpi.use_cases.get_main_kpi_status_updates import GetMainKpiStatusUpdates
from shared.repository.sqlalchemy import AsyncAlchemyRepository, QuerySpec
from core.settings import get_settings
```

### App structure

Each app under `src/apps/{app_name}/` follows this layout:
```
dto/
  commands/       # write-scenario input schemas
  queries/        # read-scenario query objects
  requests/       # HTTP/WS incoming schemas
  responses/      # HTTP/WS outgoing schemas
  internal/       # internal DTOs (e.g. repository create/update schemas)
    repositories/
models/           # SQLAlchemy Mapping ORM models
repositories/     # AsyncAlchemyRepository subclasses
routers/
  api/v1/         # FastAPI HTTP routers
  ws/v1/          # FastAPI WebSocket routers
tasks/            # Celery/standalone async task classes
use_cases/        # one class per business scenario
services/         # shared service classes (broader than use cases)
```

Dependency direction: `router → use_case → repository/service → database/external`

### Repository pattern

All repositories extend `AsyncAlchemyRepository[CreateDTO, UpdateDTO, ModelT]` from `shared/repository/sqlalchemy.py`. Use `QuerySpec` for model queries and `ProjectionQuerySpec` for DTO/aggregate queries. Repositories never commit — transaction control belongs to the caller (task or service layer).

### Database sessions

`shared/database/sql/setup.py` exports `session_makers` dict. Keys: `"app"` (PostgreSQL, main DB), `"abai"` (PostgreSQL, ABAI `abai_integration`, schema `emg`), `"dmg_telemetry"` / `"kainar_telemetry"` / `"zhmg_telemetry"` / `"zhylmg_telemetry"` (MSSQL via aioodbc/WinCC), `"cm"` (CM: brigades, safety error screens), `"sdmo_<ngdu>"` (SDMO stations per NGDU, only for configured `SDMO_<NGDU>_ASYNC_DATABASE_URL`). Use `shared/dependencies/db.py` FastAPI dependency `get_app_session` for HTTP routes.

### External integrations

- **ABAI** (PostgreSQL) — source of truth for wells, repair work types, coordinates: `shared/integrations/abai/`
- **SDMO** (MySQL, one database per NGDU) — drive telemetry of control stations: `shared/integrations/sdmo/`, loaded into `apps/telemetry/`
- **WinCC / ЦИТС** (MSSQL via ODBC, 4 NGDU) — well rate measurements: `shared/integrations/wincc/`
- **KBRS / Toucan** (HTTP) — SPO measurements, polled by `apps/kbrs/`; **UTO** (HTTP) — transport waybills; **CM** (DB) — brigades and safety screens
- **S3 / MinIO** — dynamograms, SPO files, reports: `shared/database/s3/`
- **Argus** (HTTP SDK, GPS of EMG vehicles) — client `shared/integrations/argus/`, tracks loaded into `apps/gps/` (`gps_unit`, `gps_message`)

### Celery tasks

Tasks live in `{app}/tasks/{task_name}/` as standalone async classes with a `.run()` method. They can be executed directly via `asyncio.run(main())` or scheduled via Celery beat. Beat schedule is configured in `src/entrypoints/celery.py`.

### Models registry

`src/apps/models_registry.py` imports all ORM models so Alembic autogenerate picks them up. Add new models here.

### Settings

`src/core/settings/base.py` defines `Settings` (pydantic-settings). Read from `src/.env`. Required env vars include `ENV`, `APP_ASYNC_DATABASE_URL`, `APP_SYNC_DATABASE_URL`, `ABAI_ASYNC_DATABASE_URL`, `KAINAR_*`, `DMG_*`, `REDIS_*`, `S3_*`, `LLM_API_KEY`, `LLM_MODEL_NAME`.

### AI assistant

LangGraph/LangChain logic is isolated in `src/apps/ai_assistant/ai/`: the well chat — `well_chat_assistant/` (agent, dossier in the system prompt, `tools/`), the PRS chat — `chat_assistant/` (`agent.py`, `tools.py`). AI use cases must not be invoked from routers directly — route through `use_cases/`. The production model has a ~16k-token context window: keep prompts compact (see `docs/pitfalls.md`).

## Documentation

Before changing code, read:
- `docs/glossary.md` — domain terms and codes (ПРС/КРС, СПО, ГЗУ, ЦИТС, СДМО, ЭВН/ШГН, ABAI statuses, NGDU ids, registers);
- `docs/pitfalls.md` — known traps: local naive time, empty ABAI responses, the two well ids, LLM context limit, `run_async` in Celery tasks;
- `docs/data_model.md` — main tables and how they link;
- the README of the app you touch: `src/apps/{wells,repairs,telemetry,detectors,compensation,kpi}/README.md`.

`docs/README.md` is the index; `docs/overview.md` is the platform overview (processes, data sources, apps, Celery schedule). Front-end API notes go to `docs/api/`, feature plans to `docs/plans/`, source research to `docs/integrations/` or `docs/research/`. Every doc starts with a `> **Статус на ДД.ММ.ГГГГ:** …` line under the title; update it and the index when the feature is merged. `docs/_local/` is git-ignored (customer deliverables, HTML reports, raw exports).

## Git

- Do NOT add a `Co-Authored-By: Claude ...` trailer (or any other Claude/Anthropic attribution) to commit messages or PR bodies. Commits are authored by the user only.
