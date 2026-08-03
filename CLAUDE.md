# CLAUDE.md — Agave Field

Project brain for Claude Code. Read this before making changes.

## Mission
Agave Field is a **field operations, work-order, and traceability platform** for
agave production. Core users: agronomist, field-ops manager, agricultural
compliance lead. The product equation:

> Planned Work Order + Assigned Checklist + Product/Activity Control + Dose/Surface
> + Photo/GPS Evidence + Weather Snapshot + Carbon Factor + Review Approval + Audit
> Trail = **Enterprise Field Traceability**

## Current stack — PRESERVE IT (do not change without strong, explained reason)
- **Language:** Python 3.12
- **API:** FastAPI (`app/main.py`, routers in `app/api/*`)
- **ORM/DB:** SQLAlchemy 2.0 (`app/db.py`, `Base`) → **Supabase PostgreSQL** in prod
  (DB-agnostic models; SQLite for tests). **Alembic is the source of truth for the
  schema** (`alembic/versions/`, baseline `49fa233d5c67`); `supabase_schema.sql` is
  kept for reference only.
- **Validation:** Pydantic v2 (`app/models/schemas.py`, `app/models/ops_schemas.py`)
- **Admin frontend (canonical):** **Next.js / TypeScript** (`web/`, App Router, Tailwind,
  lucide-react) — the primary admin/ops UI. Talks to the API through a same-origin proxy
  (`web/app/proxy/[...path]/route.ts`) that injects the RBAC key server-side.
- **Streamlit dashboard:** `dashboard/app.py` — legacy internal command center, still
  supported for quick internal/ops views; **not** the surface for new admin UI work.
- **Storage:** S3-compatible (`app/integrations/storage_client.py`) → Supabase Storage
- **Weather:** `app/integrations/weather_provider.py` (Open-Meteo / mock)
- **Intake:** Telegram bot (`app/api/telegram_routes.py`) — human-centered, no AI
- **Deploy:** API on Vercel (`vercel.json`, `api/index.py`); `web/` frontend on a separate
  Vercel project (root dir `web/`); Streamlit dashboard on Streamlit Cloud
- **Tests:** pytest (`tests/`), offline on SQLite

> **Backend stack is fixed:** Python 3.12 + FastAPI + SQLAlchemy 2.0 + Pydantic v2. Do
> **not** swap the backend language, web framework, or ORM. **Frontend:** the canonical
> admin UI is the Next.js `web/` app (TypeScript/Tailwind) — build new admin/ops screens
> there. Keep all business logic in the FastAPI services; the frontend is a thin client
> over `/api/*` (no business logic, no direct DB access).

## What already exists (operations / traceability layer)
- Models: `app/models/operations.py` — `Assignee, Product, Activity, WorkOrder,
  WorkOrderItem, ExecutionRecord, PhotoEvidence, OpsWeatherSnapshot, Review,
  TimelineEvent, AuditLog` (all live in Supabase).
- Services: `carbon_service.py` (factor snapshots + per ha/m²/kg/liter/event math),
  `audit_service.py` (append-only audit), `catalog_service.py` (history-safe CRUD).
- Routes: `/api/products`, `/api/activities`, `/api/assignees`, `/api/audit/...`.
- Agronomy base: `Farm`(=field), `Lot`, `FieldZone`(=zone), `AgavePassport`.
- **Organization RBAC** (multi-user profiles): `Organization`, `OrganizationMember`
  (role + 10 normalized permission booleans + `data_scope`), `Invitation`
  (hash-only tokens, expiry, max-uses). Resolution/enforcement in
  `app/services/rbac_service.py`, deps in `app/api/rbac.py`, endpoints in
  `app/api/org_routes.py` (`/api/org/context|members|invitations`). Data
  visibility is filtered **server-side** by `data_scope`; a **member read-only
  guard** in `app/main.py` blocks writes by auditor/worker roles (twin of the
  demo guard). Roles seed defaults but permissions are per-member overridable —
  read the stored booleans, never the role string. Full spec: `docs/RBAC.md`.
  Migration head (current, whole app): **`b7d4e9f10a23`** (baseline
  `49fa233d5c67`). (This RBAC layer landed at `b4b8620239bc`; later heads:
  tenancy `e7a9c4d5f6b8`, rate limits `f1c8b2d3e4a5`, Open Roots module
  `a9c8d7e6f5b4`, multi-crop `b7d4e9f10a23`.)

## Open Roots module layer (integration surface)
AgaveField doubles as an installable **Open Roots module** while staying fully
standalone (`AGAVE_DEPLOYMENT_MODE=standalone|open_roots`; field ops never
depend on Open Roots). Pieces: `module-manifest.json` (validated at startup),
`/module/v1` (HMAC service-token machine API: workspace/project/field mapping,
idempotent approved-intervention → work order, transitions, signed webhook
receiver), `/sync/v1` (offline device sync: worker-token mutations,
exactly-once ledger, partial success, conflicts), work-order **state machine**
(`work_order_state.py` — all transitions recorded in `work_order_transitions`,
`sync_version` bump), transactional **event outbox** (signed webhook delivery).
Open Roots ids live ONLY in `external_references` (never local PKs). Contracts
in `contracts/`; docs in `docs/open-roots-integration/` + `docs/offline/`.
Never import Open Roots/Keyline code or share a DB. Migration head:
**`a9c8d7e6f5b4`**.

## Multi-crop layer (crop identity + planting/crop-cycle context)
AgaveField is generalizing into a multi-crop engine **in place** (agave stays
the first distribution). Phase 1 shipped `app/models/crops.py`
(`CropDefinition` → `CropVariety` → `Planting`), services
(`crop_service`, `planting_service`), routes (`/api/crops`, `/api/plantings`),
and an optional `WorkOrder.planting_id`. New crop logic reads
`Planting.crop_id` — **never** `AgavePassport` and never `Lot.crop_type`.
`Lot.crop_type` is now a **deprecated compatibility field** (kept, default
unchanged); do not build new logic on it. Crops/varieties are shared identity
(org-neutral); plantings are tenant-scoped + data-scope filtered. A lot may
have many plantings (rotation / intercropping). Legacy agave tables
(`agave_passports`, `agave_passport_id`) are untouched. Opt-in backfill:
`scripts/backfill_crop_context.py` (dry-run by default). Migration head:
**`b7d4e9f10a23`**. Full spec: `docs/architecture/multi-crop-migration.md`.
Deferred: generic `ManagementUnit`, crop activity packs, generalizing the
observation layer, crop-specific AI, rebranding.

## Field Outcomes & Learning layer
Makes work orders measurable: an optional `WorkOrderOutcomeSpec` (baseline,
expected, metric/unit, method, acceptable range, follow-up date, verifier) per
work order; approving the work auto-creates an idempotent `OutcomeObservation`
(snapshotting the spec) as the follow-up; the agronomist records the measured
value and the service compares it to baseline (delta) + range (met/not_met/
inconclusive). Overdue is derived at read time (serverless-safe). Services:
`outcome_service.py`; routes `/api/work-orders/{id}/outcome-spec` +
`/api/outcomes*` (define = `can_create_work_orders`, record =
`can_review_work_orders`); auto-create hooks `review_service.approve`. Migration
head: **`c8e1f2a3b4d5`**. Spec: `docs/architecture/field-outcomes.md`. Deferred:
operational-economics cost/labor snapshots on executions, offline outcome
capture via /sync/v1, human-reviewed field intelligence.

## Module boundary (two subsystems)
This app hosts **two overlapping domains on one DB/app**. Know which you're in
before extending. Full definition: `docs/wiki/data-flow.md`.
- **Operations / traceability layer** (`app/models/operations.py`): work-order →
  execution → review → carbon/audit. Extend this for work orders, executions,
  evidence, reviews, carbon, audit.
- **Observation / intake layer** (`app/models/database.py`): Telegram/WhatsApp
  intake, observations, tasks, alerts, escalations, weekly reports. Extend this
  for inbound human-reported field signal (AI/vision stays gated OFF).
- **Shared foundation:** `farms/lots/field_zones/agave_passports`, `/media`
  storage, the FastAPI app + RBAC, the DB (one Alembic history).
- **Deliberate divergences:** separate weather tables
  (`ops_weather_snapshots` vs `weather_snapshots`) and separate timelines (ops
  `timeline_events` vs observation history). No unified entity timeline yet
  (roadmap 1.2). Merge-vs-separate is still an open question.

## Enterprise production goal
Real DB persistence, real file storage, env validation, safe secrets, secure
tokenized task links + expiry, soft deletes, immutable execution records, revision
history, server-side validation, clear error/loading/empty/success states,
mobile-first task UI, audit logs, clean provider abstractions (email/storage/weather).

## Coding standards
- Match existing patterns: services in `app/services/`, routes in `app/api/`, Pydantic
  schemas for all request/response bodies, SQLAlchemy 2.0 `Mapped[...]` columns.
- Small, composable services. No business logic in route handlers beyond orchestration.
- Type hints everywhere. `from __future__ import annotations` at top of modules.
- Comment only non-obvious design decisions.
- Keep models DB-agnostic (no PostGIS-only types) so tests run on SQLite.

## UI/UX standards (Next.js `web/` admin frontend, Streamlit dashboard, mobile task page)
- Feels like an **agricultural operations command center**, not a generic admin panel.
- Always show loading / empty / error / success states. Never fake data — if there's
  no data, say "data not available".
- The worker **mobile task page** (token link) must be mobile-first and must NOT expose
  the admin dashboard.

## Data-model principles
- Entity mapping: field=`farms`, lot=`lots`, zone=`field_zones`, passport=`agave_passports`.
- Carbon factors are **copied as locked snapshots** onto `WorkOrderItem` / `ExecutionRecord`.
  Never recompute historical records when catalog factors change.
- Catalog records tied to history are **deactivated, never hard-deleted**.
- Corrections create **revision history**; never overwrite a submitted `ExecutionRecord`.
- `TimelineEvent.entity_type` is `lot | field | zone | work_order`. Pick it via
  `timeline_service.entity_for_work_order(wo)` (lot → field → work order) —
  never skip the write because a work order has no lot/field, or the
  append-only record silently loses events.
- Reviewer decisions must propagate to the parent `WorkOrder.status`
  (`review_service._sync_work_order_status`): all items approved → `completed`,
  any correction → `in_progress`. Lists and dashboards read `WorkOrder.status`,
  not item/execution status.
- A member's stored permission booleans are authoritative and may legitimately
  diverge from the role template (invites can grant extras). Never infer
  permissions from the role string; surface divergence in the UI.

## Audit / traceability principles (FDA-style, NOT certified)
- Do not claim official FDA compliance. Implement the principles: controlled records,
  required fields, reviewer approval, immutable execution history, evidence preservation,
  clear accountability.
- Audit-log every create/update/submit/approve/reject/send/upload/carbon action via
  `audit_service.log(...)`.
- Preserve timestamps, reviewer identity, factor snapshots, evidence links.

## Security principles
- Never commit secrets. Secrets live only in `.env` / `.env.vercel` (git-ignored) and in
  Vercel/Streamlit env settings. `.env.example` has placeholders only.
- Work-order links use a random token; store only a **hash** of it; support expiry.
- Validate all input server-side with Pydantic. Fail gracefully on missing third-party
  credentials (email/weather/storage).

## Environment variables
Document every new var in `.env.example` (placeholders only). Current/expected:
`DATABASE_URL, APP_BASE_URL, SECRET_KEY, STORAGE_PROVIDER, STORAGE_BUCKET/S3_*,
STORAGE_ENDPOINT, STORAGE_ACCESS_KEY/SECRET, EMAIL_PROVIDER, SMTP_*, SENDGRID_API_KEY,
RESEND_API_KEY, WEATHER_PROVIDER, WEATHER_API_KEY, TELEGRAM_*, ENABLE_AI_IMAGE_ANALYSIS=false`.

## What NOT to do
- ❌ No LLM/computer-vision image analysis in the MVP (pest/disease/severity/diagnosis).
  `ENABLE_AI_IMAGE_ANALYSIS=false` (default). Photos are evidence; humans are the source of truth.
- ❌ No **backend** framework/language/ORM swap (Python / FastAPI / SQLAlchemy / Pydantic
  are fixed). No business logic or direct DB access in the frontend. (TypeScript / Next.js
  IS allowed and IS the canonical admin frontend — but only in `web/`.)
- ❌ No hard deletes of execution/product/carbon/evidence records.
- ❌ No mutating historical carbon once snapshotted.
- ❌ No fabricated carbon factors, no external carbon APIs.
- ❌ No secrets in code; no `git push` unless explicitly asked.
- ❌ No whole-app rewrites; small, safe, reversible increments only.

## Implementation workflow
1. Inspect relevant files first (use `legacy-code-surgeon`).
2. Plan the smallest safe slice (use `product-architect`).
3. Implement: model → **Alembic migration** (`alembic revision --autogenerate -m "..."`,
   additive; then `alembic upgrade head`) → service → Pydantic schema → route → frontend
   (`web/`; or the Streamlit dashboard for internal views).
4. Keep the suite green: `pytest -q`. Add tests for new critical logic.
5. Update `.env.example` + this file when conventions change.
6. Verify build/import; report risks. Do not push unless asked.
