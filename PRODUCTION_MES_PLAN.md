# Claude Code Master Prompt — Agave Field → Production-Ready Agave MES

> Usage: save this file as `PRODUCTION_MES_PLAN.md` in the repo root, then start Claude Code with:
> "Read PRODUCTION_MES_PLAN.md and CLAUDE.md, then execute Phase 0. Stop at the end of each phase, show me the verification results, and wait for my approval before the next phase."
> Do NOT ask it to run all phases in one shot.

---

## Mission

Evolve **Agave Field** (this repo) from a single-org pilot into a **production-ready Manufacturing Execution System (MES) for the agave industry**: multi-tenant, auditable, offline-tolerant, Spanish-first, with a workbook-style (spreadsheet-grade) admin UI and full lot genealogy/traceability from planting to jima/harvest handoff.

Think of the domain mapping explicitly as MES concepts:

| MES concept | Agave Field equivalent |
|---|---|
| Work order / operation | `WorkOrder` (planting, maintenance, agrochemical application, jima) |
| Routing / process plan | Season + lifecycle stage sequence per lot |
| Material consumption | Products applied per execution (catalog-linked, quantity + unit) |
| Work center / resource | Ranch → Lot; crew/worker as labor resource |
| Genealogy / traceability | AgavePassport ↔ lot ↔ executions ↔ evidence ↔ carbon snapshot |
| Quality / disposition | Review queue (approve / reject / correction) + quality holds |
| Electronic records / audit | `audit_service` append-only log with per-user attribution |

## Hard constraints (never violate)

1. **Backend stack is fixed** per `CLAUDE.md`: Python / FastAPI / SQLAlchemy / Pydantic. Admin UI lives in `web/` (Next.js) as a thin client over `/api/*` — no business logic in the frontend. Streamlit dashboard is legacy; do not extend it.
2. **Alembic is the sole schema authority.** Every schema change = a new Alembic revision. `alembic upgrade head && alembic check` must pass. Never edit `supabase_schema.sql` as a source of truth.
3. **Do not rebuild what exists.** Read `docs/wiki/missing-features-gaps.md` → "Already implemented" table first. Tokenized links, soft deletes, immutable executions, revision history, review flow, email/storage/weather abstractions, audit logging, carbon snapshots are DONE.
4. **Never invent carbon factors or agronomic data.** The catalog stays user-supplied.
5. **Keep the read-only DEMO account and demo seed working** after every phase.
6. **Serverless-safe by default:** no in-process state (memory throttles, module-level caches used as state, threads) that assumes a long-lived single instance. Vercel is the target for the API.
7. **Every phase ends with the full gate:** `pytest -q` green, `alembic upgrade head && alembic check` clean, `cd web && npm run build` clean, plus that phase's acceptance criteria. Commit per phase with a descriptive message. If a gate fails, fix before moving on.
8. **Tests accompany code.** New behavior = new tests (backend pytest; frontend Playwright from Phase 4 onward). Do not weaken or delete existing tests to make them pass.
9. If you are uncertain about a product decision (e.g., exact lifecycle stage names for agave), STOP and ask — do not guess domain facts.

---

## Phase 0 — Baseline & branch

1. Create branch `production-mes`.
2. Run the full gate (constraint 7) and record results in `PHASE_LOG.md` (create it; append a dated entry per phase from now on).
3. Read: `PRODUCTION_AUDIT.md`, `GO_LIVE.md`, `docs/wiki/missing-features-gaps.md`, `docs/RBAC.md`, `app/config.py`, `app/api/auth.py`, `app/services/auth_service.py`, `app/services/rbac_service.py`, `supabase/rls_policies.sql`.
4. Produce a short written map (in `PHASE_LOG.md`) of: every API route file → which auth dependency it uses → whether its queries are organization-scoped. This map drives Phase 1. Do not change code in this phase.

## Phase 1 — Tenancy enforcement & auth consolidation (the production blocker)

**Problem:** `organization_id` exists on models but core service queries (e.g. `work_order_service.list_work_orders`) do not filter by it, and shared `X-API-Key` role keys break per-user audit attribution.

1. Make `organization_id` **non-nullable** on all tenant-scoped tables (new Alembic migration with a safe backfill: assign existing rows to the first/default organization; fail loudly if ambiguous).
2. Introduce a single request-scoped **tenant context**: a FastAPI dependency that resolves the authenticated user's session → `user_id`, `role`, `organization_id`, `data_scope`. Every tenant-scoped service function must take this context and apply a mandatory `organization_id` filter server-side. Client-supplied org ids are never trusted.
3. **Consolidate auth onto per-user sessions** (`app_users` + `app_sessions`, already implemented): admin/agronomist/reviewer become roles on `AppUser`. Add user management endpoints + UI (create user, assign role, deactivate, force logout — reuse existing revocation). The shared `X-API-Key` mechanism is demoted to machine-to-machine only (scripts, CI seeding) and must never be the auth path for human admin actions; remove "open mode" in production (extend `config_problems()` to refuse to start if prod has no users and open RBAC).
4. Audit log: every mutating admin action records the acting `user_id`/username (not just a role).
5. Add cross-tenant tests: two orgs seeded; org A's session must never read or mutate org B's work orders, executions, reviews, catalog, photos, reports, timeline, carbon aggregates. Test every list/detail/mutate route in the Phase 0 map.
6. Update `supabase/rls_policies.sql` docs if the tenant claim mechanism changes; RLS stays defense-in-depth, app layer stays authoritative.

**Accept:** cross-tenant test suite green; grep shows no tenant-scoped `select()` without org filter; a human cannot authenticate via API key.

## Phase 2 — Serverless-safe state & abuse protection

1. Replace the in-process login throttle (`threading` in `auth_service.py`) with a **database-backed** throttle/lockout (works across Vercel instances). Keep the existing behavior contract and tests.
2. Add DB-backed rate limiting to all **public** endpoints: login, token completion page resolution, photo upload, invite/reset-password token endpoints. Sensible defaults, configurable via env.
3. Audit for other single-instance assumptions: module-level mutable caches, background tasks that must survive the response on Vercel (extend the existing `telegram_webhook_sync` pattern where needed), local-disk storage writes in prod (require `storage_provider=s3` in production via `config_problems()`).
4. Upload hardening: enforce max file size, content-type allowlist, and image re-encode/strip on photo upload.

**Accept:** simulated multi-instance test (two app instances, shared DB) shows throttle/rate limits hold; misconfigured prod (local storage) refuses to start.

## Phase 3 — Observability

1. Integrate **Sentry** for FastAPI and the Next.js app (env-gated via `SENTRY_DSN`; no-op when unset so tests stay offline).
2. Structured JSON logging (request id, user id, org id, route, latency, status) behind an env flag; plain logs in dev.
3. Expand `/api/system/status` into a real health check (DB reachability, migration head matches code, storage reachable, email live) suitable for an external uptime monitor; document wiring it to a free monitor in `GO_LIVE.md`.
4. Add `X-Request-ID` propagation frontend → backend → logs → Sentry.

**Accept:** forced test error appears in Sentry (or in the local capture stub when DSN unset); status endpoint reports each subsystem; docs updated.

## Phase 4 — The Workbook (ERP/MES-grade data UI)

This is the product goal: make the admin UI feel like a controlled spreadsheet.

1. **Server-side data API contract** first: all list endpoints gain cursor or offset pagination, multi-column sort, per-column filter, and free-text search parameters, org-scoped. Cap page sizes; add covering indexes via Alembic where query plans need them.
2. **Grid UI** in `web/` using TanStack Table + row virtualization (or AG Grid Community if justified — pick one, document why): inline cell editing with optimistic updates + server validation errors surfaced per cell, multi-row select, bulk actions (assign, status change, soft delete), keyboard navigation, column show/hide + persistence, sticky headers. Apply to Work Orders, Catalog (products/activities), Review Queue, and Executions first.
3. **Exports:** CSV and XLSX export on every grid, respecting current filters/sort, org-scoped, streamed server-side (`openpyxl` or `xlsxwriter`). Include an audit log entry per export (who exported what).
4. **UI-driven imports:** CSV import wizard for catalogs and work orders — upload → server-side validation preview (row-level errors shown in a grid) → confirm commit → import summary + audit entry. Reuse `scripts/seed_catalog.py` logic by refactoring it into a service both the CLI and API call.
5. Frontend testing starts here: **Playwright** e2e covering login, grid edit, bulk action, export download, import wizard happy path + validation-error path. Add a `web` job to `.github/workflows/ci.yml` (build + Playwright against the FastAPI test server with seeded demo data).

**Accept:** Playwright suite green in CI; a 10k-row seeded table scrolls and filters smoothly; export/import round-trips a catalog without data loss.

## Phase 5 — MES core for agave

1. **Lifecycle model:** first-class lifecycle stages per lot/passport (e.g. planting → year-N maintenance → castration/desquiote → jima), building on the existing `seasons` table. Stages are an ordered, org-configurable catalog (do not hardcode agronomy — ship a suggested default set the org can edit). Each work order links to a stage; a lot's current stage is derived from approved executions.
2. **Genealogy / passport view:** one unified, chronological timeline per lot/passport merging BOTH subsystems (ops work orders/executions/reviews AND the legacy observation/Telegram events + both weather snapshot tables) — this closes the "overlapping subsystems" gap in the wiki. Read-side merge is acceptable; document the boundary.
3. **Material consumption records:** executions record product + quantity + unit against the catalog (extend if partial today); per-lot and per-season consumption reports; this feeds carbon and traceability.
4. **Quality holds:** a hold entity on lot or work order (placed/released by reviewer/admin, with reason). While held: new executions blocked, pending links suspended; everything audit-logged. Hold state visible in grids and on the passport.
5. **Traceability export:** a per-lot "passport report" (PDF or print-ready HTML + CSV bundle): identity, stage history, all executions with products/quantities, evidence references, reviews, holds, carbon summary. Design it as the document an auditor or buyer (e.g., a distillery or CRT-style regulator) would request. Do not claim compliance with any specific regulation — label it "traceability report."
6. **MES KPIs dashboard (in `web/`):** on-time completion rate, first-pass approval rate (approved without correction), open holds, overdue work orders, consumption by product/season. All org-scoped, all backed by tested aggregate endpoints.

**Accept:** seeded demo shows a lot progressing through ≥3 stages with consumption, a hold blocking then releasing work, and a generated passport report; unified timeline test proves events from both subsystems appear ordered.

## Phase 6 — Field reality: offline + Spanish

1. **i18n:** `next-intl` (or equivalent) with **es-MX as the default locale** and English secondary, covering the admin UI and the worker completion page. All backend user-facing strings (emails, worker page, validation messages surfaced to users) localized too. No hardcoded UI strings remain (add a lint/CI check).
2. **Offline-capable worker flow (PWA):** the token completion page becomes installable and offline-tolerant — cache the assigned work order after first load; queue submissions and photos in IndexedDB when offline; background/foreground sync with retry + exponential backoff when connectivity returns; explicit UI states (offline, queued, syncing, synced, failed). Server side: idempotency keys on submission + photo upload so retries never duplicate records (extend the immutable-execution model, don't break it).
3. Conflict rule: token expired or work order held while offline → sync fails gracefully with a clear localized message; queued evidence is preserved locally for support.

**Accept:** Playwright test with network emulation: go offline mid-completion, submit, come back online, exactly one execution + all photos land; UI fully renders in Spanish with no untranslated strings.

## Phase 7 — Operational hardening & handoff

1. **Backup/restore runbook** in `docs/`: how to verify Supabase PITR/backups, and a rehearsed restore procedure into a scratch project; include a script that sanity-checks a restored DB (table counts, migration head).
2. **Data retention & privacy:** configurable retention for photos + GPS (personal data of workers); a documented privacy notice template placeholder; an admin export-and-purge tool per worker (audit-logged). Flag in docs that Mexico's LFPDPPP applies — do not generate legal text, just the hooks and a TODO for counsel.
3. **Email deliverability docs:** SPF/DKIM/DMARC setup steps for the chosen provider added to `GO_LIVE.md`; a test-send admin endpoint that reports delivery status.
4. **Security pass:** dependency audit (`pip-audit`, `npm audit`) wired into CI as non-blocking report; security headers on the Next.js app; confirm CORS is explicit in prod; secrets scan of the repo history — report findings, don't rewrite history without asking.
5. Refresh `PRODUCTION_AUDIT.md` and `GO_LIVE.md` to reflect the new reality; regenerate `docs/wiki/missing-features-gaps.md`; final `PHASE_LOG.md` summary.
6. Open a PR from `production-mes` to `main` with a changelog grouped by phase. Do not merge — leave it for human review.

**Accept:** full gate green; CI green including Playwright; runbooks exist; PR open.

---

## Working style

- Work phase-by-phase; within a phase, small commits with passing tests.
- Prefer extending existing services over new parallel ones; when you must refactor, keep public API contracts stable or version them.
- When a decision is ambiguous (library choice, stage names, retention defaults), state options + recommendation in `PHASE_LOG.md` and ask before proceeding.
- Never mark a phase complete without pasting the actual gate command outputs into `PHASE_LOG.md`.
