# Agave Field

Agave Field is a field operations and traceability platform for agave production. An agronomist plans a work order, a field worker completes it from a link on their phone with photos and GPS as evidence, a reviewer approves it, and every step is kept in an audit trail with a carbon footprint estimate attached. It replaces the usual mix of spreadsheets, WhatsApp messages, loose photos, and paper notes with one structured record.

The practical goal is to let a field team answer, for any piece of work:

- what was planned, where, and with which product and dose
- who did it, and what evidence proves it (photos, GPS, notes, weather)
- who reviewed it, and what was approved, rejected, or corrected
- what changed over time, and who changed it
- what its estimated carbon footprint is

It started as a record system for agave operations in Jalisco, Mexico. It does not replace the agronomist. Photos are evidence, people make the decisions, and AI image analysis is switched off by default.

![Agave Field: one work order goes through six stages — plan, assign, execute, capture, review, trace — on a Next.js, FastAPI and PostgreSQL platform with 316 automated tests, 152 API endpoints, 41 database tables and 5 roles](docs/assets/overview.png)

## Try the live demo

**[agave-field.vercel.app](https://agave-field.vercel.app)**

```txt
Username: DEMO
Password: DEMO
```

The demo account is read-only. After signing in, use the demo profile switcher to see the app as a worker, supervisor, engineer, admin, or auditor.

## How a work order moves through the system

| # | Stage | What happens |
|---|---|---|
| 1 | **Plan** | An agronomist builds a work order from approved catalogs: activity, product, dose, lot, due date, and the evidence required. |
| 2 | **Assign** | The assigned worker receives a secure link, by email or as a shareable link. Only a hash of the token is stored, and the link expires. |
| 3 | **Execute** | The link opens a mobile page that shows only that task. The worker ticks the checklist, takes photos, shares location, and adds notes. There is no app to install and no account to create. |
| 4 | **Capture** | On submit, the system saves a weather snapshot and locks the carbon factors that applied at that moment. |
| 5 | **Review** | The work lands in a review queue. The agronomist approves it, rejects it, or requests a correction, which creates a new revision instead of overwriting the old one. |
| 6 | **Trace** | Every action is written to an append-only audit log and a timeline. Carbon totals roll up into reports. |

## What is built

**Record integrity**
- Submitted executions are never overwritten. Corrections create a revision history.
- Catalog entries that appear in past records are deactivated, never deleted.
- Every create, update, submit, approve, reject, send, and upload is audit-logged with before and after values.

**Access control**
- Organizations, members, and invitations, with five roles: worker, supervisor, engineer, admin, auditor.
- Ten permissions stored per member, so one person can differ from the role default.
- Data visibility is filtered on the server by each member's data scope. Details: [`docs/RBAC.md`](docs/RBAC.md).

**Carbon accounting**
- Factors per hectare, square meter, kilogram of product, liter, or event.
- Factors are copied onto each record as a locked snapshot, so history does not change when the catalog does.
- Missing data is reported as missing, never estimated. Manual overrides require a reason.

**Beyond the single work order**
- **Field intake:** workers can report observations through Telegram or WhatsApp.
- **Outcomes:** a work order can define an expected result, and a follow-up measurement records whether the work achieved it. See [`docs/architecture/field-outcomes.md`](docs/architecture/field-outcomes.md).
- **Multi-crop:** crops, varieties, and plantings per lot, so the engine is not limited to agave. See [`docs/architecture/multi-crop-migration.md`](docs/architecture/multi-crop-migration.md).
- **Offline sync:** a device sync API with an exactly-once mutation ledger and conflict handling. See [`docs/offline/sync-protocol.md`](docs/offline/sync-protocol.md).
- **Module API:** an HMAC-authenticated machine API and signed webhooks, so the app can run standalone or as a module inside a larger platform. See [`docs/open-roots-integration/overview.md`](docs/open-roots-integration/overview.md).

## Architecture

```
  Field worker (phone)          Agronomist / reviewer (browser)        Telegram / WhatsApp
          │                                   │                                 │
   tokenized task link               Next.js admin (web/)                    webhooks
          │                                   │                                 │
          └────────────────────┬──────────────┴─────────────────────────────────┘
                               ▼
                 FastAPI backend (app/main.py)
        routes (app/api)  →  services (app/services)  →  models (app/models)
                               │
        ┌──────────────────────┼─────────────────────────┐
        ▼                      ▼                         ▼
  PostgreSQL (Supabase)   S3-compatible storage    Providers: email, weather
  Alembic migrations      photo evidence           (each with a safe fallback)
```

All business logic lives in the FastAPI services. The Next.js app is a thin client that talks to the API through a same-origin proxy, which forwards the signed-in user's session from an httpOnly cookie. More detail: [`docs/wiki/architecture.md`](docs/wiki/architecture.md) · [`docs/wiki/data-model.md`](docs/wiki/data-model.md) · [`docs/wiki/api-reference.md`](docs/wiki/api-reference.md).

| Layer | Technology |
|---|---|
| API | Python 3.12, FastAPI, Pydantic v2 |
| Data | SQLAlchemy 2.0, PostgreSQL on Supabase, Alembic migrations |
| Admin frontend | Next.js 14 (App Router), TypeScript, Tailwind CSS |
| Worker page | Mobile task page behind a per-task token |
| Storage | S3-compatible object storage (Supabase Storage) |
| Integrations | Open-Meteo weather, SMTP / SendGrid / Resend email, Telegram, WhatsApp |
| Deploy | Vercel (API and frontend as separate projects) |
| CI | GitHub Actions: test suite plus a migration drift check |

## By the numbers

| | |
|---|---|
| Automated tests | 316, all passing, run offline on SQLite |
| API endpoints | 152 across 30 route modules |
| Database tables | 41, built by 12 versioned migrations |
| Service modules | 36 |

## Run it locally

**API**

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
DATABASE_URL=sqlite:///./dev.db uvicorn app.main:app --reload
# http://localhost:8000/docs  for the interactive API reference
```

Every setting has a safe default, so the API starts with no `.env` file. With no API keys set it runs in open development mode. Copy `.env.example` to `.env` to configure PostgreSQL, storage, email, and the other providers.

**Tests**

```bash
pytest -q
```

**Admin frontend**

```bash
cd web
npm install
npm run dev        # http://localhost:3000
```

Deployment and go-live steps are in [`DEPLOY_VERCEL.md`](DEPLOY_VERCEL.md) and [`GO_LIVE.md`](GO_LIVE.md).

## Repository layout

```
app/
  api/            FastAPI routers (work orders, review, carbon, audit, org, sync, ...)
  services/       Business logic (work orders, executions, review, carbon, RBAC, outcomes, ...)
  models/         SQLAlchemy models and Pydantic schemas
  integrations/   Storage, email, weather, Telegram, WhatsApp clients
alembic/          Versioned database migrations
web/              Next.js admin frontend
dashboard/        Streamlit dashboard (legacy internal view)
tests/            pytest suite
contracts/        JSON Schemas for the events the app emits
docs/             Architecture notes, RBAC spec, sync protocol, wiki
```

## Scope and honesty notes

- **Not a certified compliance system.** The design follows FDA-style record-keeping principles (controlled records, reviewer approval, immutable history, preserved evidence), but it has not been validated or certified.
- **AI is off by default.** A photo-analysis agent exists in `app/agents/`, but it only runs when `ENABLE_AI_IMAGE_ANALYSIS` is turned on. The core workflow needs no AI key.
- **Carbon figures are estimates** computed from the factors an organization enters in its catalogs. The app calls no external carbon API.
- **Two timelines exist today.** Field-intake observations and work-order operations keep separate histories. A single merged timeline per lot is on the roadmap: [`docs/wiki/future-scope-roadmap.md`](docs/wiki/future-scope-roadmap.md).
- **It supports the agronomist.** Final agronomic decisions stay with qualified people.
