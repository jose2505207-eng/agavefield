# PHASE_LOG — Agave Field → Production MES

One dated entry per phase of `PRODUCTION_MES_PLAN.md`. Gate = `pytest -q` green,
`alembic upgrade head && alembic check` clean, `cd web && npm run build` clean.

---

## Open Roots module — vertical slice 1 — 2026-07-19

Separate initiative from the numbered MES phases (directive: make AgaveField an
independent, Open Roots-integratable module). Assessment + design record:
`docs/open-roots-integration/assessment.md`.

### What shipped

- `module-manifest.json` + startup/CI validation (`module_manifest.py`).
- `/module/v1`: HMAC service-token auth (stdlib, short-lived, org-scoped),
  idempotent workspace/project/field mapping via new `external_references`
  (Open Roots ids never local PKs), **approved intervention → exactly one work
  order** (DB-unique workflow ref, race-safe), transitions, signed inbound
  webhook with processed-event dedup, outbox delivery trigger.
- Work-order **state machine** (`work_order_state.py`): 14 statuses, enforced
  transitions for module/sync paths, non-enforcing recorder retrofitted onto
  legacy send/link/cancel/submit; every change appends `work_order_transitions`
  + bumps new `WorkOrder.sync_version`; new provenance columns
  (`source_*`, `external_workflow_id`, started/completed/cancelled_at).
- Transactional **event outbox** (`event_outbox`) + signed webhook delivery
  with retry/backoff; events: work_order created/approved/assigned/started/
  paused/blocked/completed/cancelled + observation.created (execution submit).
- `/sync/v1`: pull snapshots by worker token; push with client-UUID mutation
  ledger (`sync_mutations`, exactly-once replay), savepoint-per-mutation
  partial success, visible conflicts, graceful expired-token handling.
- Contracts (`contracts/events/*.schema.json`), docs
  (`docs/open-roots-integration/overview.md`, `docs/offline/sync-protocol.md`),
  `.env.example` + CLAUDE.md updated.

### Gate results (all green)

`pytest -q`: **272 passed** (+44: `test_module_v1.py`, `test_sync_v1.py`,
`test_work_order_state.py`, `test_event_outbox.py` — incl. the full vertical
slice test: intervention → offline batch → completion event correlated to the
external workflow). Alembic scratch SQLite: `f1c8b2d3e4a5 -> a9c8d7e6f5b4`,
`alembic check` clean. `web/` untouched (backend-only slice).

### Follow-ups

Consumed membership/permission events; PWA sync client in `web/` (move the
IndexedDB queue onto /sync/v1); embedded `/embed/*` routes; resumable
attachment sessions; device registration/revocation; generated SDKs + CI
contract jobs; strict enforcement on legacy status paths.

---

## Phase 2 — Serverless-safe state & abuse protection — 2026-07-16

**Commit:** `c843f9f`. Branch `production-mes`. Migration head `f1c8b2d3e4a5`.

### What changed

**DB-backed rate limiting (serverless-safe).** New `rate_limit_events` table +
`app/services/rate_limit_service.py` (sliding window: count hits in a rolling
window, opportunistic pruning) + `app/api/rate_limit.enforce()` helper. The
Phase 1 follow-up — the login throttle used an in-process `threading` dict that
resets per Vercel instance — is resolved: `auth_service.login_retry_after/
register_login_failure/reset_login_failures` now take a `db` session and share
the same table, so a lockout holds across every instance.

**Public endpoints protected:** login, completion page/data/submit, photo
upload, invite validate/accept, password-reset request/confirm, and tenant
register — all with env-configurable limits (`.env.example` updated).

**Upload hardening** (`ops_photo_routes` + `image_service.sanitize_image`):
content-type allowlist (only Pillow-decodable types), a Content-Length
pre-check plus a post-read `max_upload_bytes` cap, and a decode → `verify()` →
re-encode-to-JPEG → drop-EXIF pass so stored evidence can't be a polyglot and
never carries camera GPS. Fails CLOSED if Pillow is unavailable.

**Config.** `config_problems()` now makes production refuse to boot on
non-`s3` storage (the serverless FS is ephemeral) or `s3` with a blank bucket.
The single-instance audit found no other module-level mutable state or unsafe
background tasks (Telegram tasks already open their own session; `lru_cache` is
only on immutable settings).

### Adversarial verification (agent) → found & fixed, re-verified

- **CRITICAL — rate-limit hits rolled back.** `enforce()` recorded the hit
  inside the request transaction and relied on the handler to commit; GET
  endpoints (completion page/data, invite validate) and every failure path
  never commit, so `get_db`'s close rolled the hit back and the limit was inert
  on its most important surfaces. Fixed: `enforce()` commits its own hit (it is
  always the first DB op in the handler). Proven by a new test that hammers the
  completion GET endpoint to a 429 and asserts the rows persisted.
- **MODERATE — X-Forwarded-For spoofing.** IP was taken from the client-supplied
  leftmost XFF value; rotating it minted a fresh bucket per request. Fixed:
  prefer un-spoofable platform headers (`x-vercel-forwarded-for`/`x-real-ip`),
  else the rightmost (trusted-edge) hop.
- **MODERATE — token in the bucket key.** Completion/photo limits keyed by the
  attacker-chosen token never capped per-IP guessing. Fixed: keyed by IP only.
- Content-Length pre-check added; HEIC/HEIF removed from the allowlist (Pillow
  can't decode them without a plugin — they'd 415 the honest iPhone user after
  passing the allowlist).

### Gate results (all green)

`pytest -q`: **228 passed** (+12 over Phase 1: `tests/test_rate_limiting.py` —
limiter primitives, multi-instance login lockout across two TestClient app
instances on one DB, GET-endpoint durability, XFF-spoof resistance, upload
hardening 415/413/400/201, prod-storage refusal).

Alembic (scratch SQLite): `... -> f1c8b2d3e4a5, add rate_limit_events` then
`alembic check -> No new upgrade operations detected.`

`web/` untouched this phase (backend-only), so its build is unchanged from Phase 1.

### Accept criteria

- Multi-instance throttle/limits hold: **yes** —
  `test_login_lockout_holds_across_two_app_instances` and
  `test_register_endpoint_rate_limited_across_instances` prove a limit set on one
  app instance blocks another sharing the DB.
- Misconfigured prod (local storage) refuses to start: **yes** —
  `test_prod_refuses_local_storage` (`validate_runtime` raises `RuntimeError`).

### Follow-ups (not blockers)

- `x-vercel-forwarded-for`/`x-real-ip` trust assumes the Vercel edge; if the
  proxy topology changes, revisit `client_ip`.
- Phase 3 (observability) should surface rate-limit 429s and add a small prune
  job / TTL for `rate_limit_events` if row volume grows (pruning is currently
  opportunistic per-bucket).

---

## Phase 1 — Tenancy enforcement & auth consolidation — 2026-07-16

**Commits:** `da4047d` (scaffolding), `8c622df` (fan-out + fixes). Branch `production-mes`.

The production blocker from Phase 0 (only 7/108 routes org-scoped; a whole
unauthenticated observation layer; API-key "open mode") is closed.

### What changed

**Tenant model + migration.** A `TenantScopedMixin` puts a NOT NULL, indexed
`organization_id` on all 24 tenant tables. Migration `e7a9c4d5f6b8` adds the
column, backfills legacy NULL rows to a single org, then applies NOT NULL +
index. Backfill is safe and loud: one existing org → auto; zero orgs → a
`Default Organization` is created; **multiple** orgs with legacy rows → the
migration REFUSES unless `TENANCY_BACKFILL_ORG_ID` designates the owner. All
three paths were exercised on scratch DBs (see gate below). `audit_logs` gets a
nullable `organization_id` (system events have no org) plus `changed_by_user_id`.

**Single tenant context.** `app/services/tenancy.TenantContext` (frozen
dataclass: org, user, username, role, data_scope, member, permissions, is_demo,
is_machine) is resolved once per request by `app/api/rbac.tenant_context`:
session Bearer → membership → tenant for humans; `X-API-Key` (machine key) +
explicit `X-Organization-Id` for scripts/CI. **Open mode is removed.** Every
tenant router is mounted with `require_tenant`; writes carry
`require_ctx_permission(...)`. Client-supplied org ids are never trusted.

**Auth consolidation.** `app/api/auth.py` is now machine-to-machine only; the
agronomist/reviewer role keys are retired (a boot warning fires if set) and a
human presenting any API key gets 401. Production refuses to boot with zero
active non-demo users (`app/main.py` lifespan). New user-management API:
`POST /api/org/users`, `.../deactivate`, `.../force-logout` (audit-logged with
the acting user). Web proxy stopped injecting an API key — it forwards the
session; the members page gained create/deactivate/force-logout; the legacy
Streamlit dashboard now sends `X-Organization-Id`.

**Per-service org filtering** (parallel 8-slice workflow): every tenant-scoped
service function takes a required `*, organization_id`, filters every
read/write, and does detail-by-id as fetch-then-verify-org so cross-org ids
answer **404** (indistinguishable from nonexistent), never 403. Aggregates
(carbon, audit history, system status, review queue, timeline) compute only over
the caller's org. Worker token flows + webhooks stay public and inherit the org
from the parent work order / `tenancy.intake_org_id`.

### Adversarial verification (3 agents) → found & fixed, then re-verified clean

- **CRITICAL — privilege escalation via deactivation:** `deactivate_member` set
  a flag but neither revoked the user's sessions nor stopped `tenant_context`'s
  legacy fallback from re-granting (and, for workers, *escalating* to engineer)
  permissions. Fixed: deactivation now revokes all the user's sessions, and the
  fallback only fires when the user has **zero** membership rows ever (not merely
  zero active). Re-verified closed across multi-membership / fresh-login /
  legacy-admin / demo edge cases.
- **MODERATE — cross-org label disclosure:** carbon `by_lot`/`by_field` returned
  a foreign `lot_code`/farm name for a planted cross-org id. Fixed: both re-check
  org before exposing the label, and `work_order_service` now validates all
  location FKs (field/lot/zone/passport/season) against the caller's org on
  create AND update, dropping any that don't belong.
- Minor: photo upload validates `work_order_item_id` belongs to the token's WO.

Regression tests added (`tests/test_tenancy_regressions.py`). One fail-closed
lock-out edge (a user active only in a non-home org) is noted as a **Phase 2
follow-up** — strictly a security improvement over the old escalation.

### Gate results (all green)

`pytest -q`: **216 passed** (was 138 at Phase 0; +78 tenancy/regression tests
across `tests/test_tenancy_{catalog,work_orders,review_timeline,aggregates,
observations,agronomy,org,regressions}.py`).

Alembic (scratch SQLite; never prod):
```
... c5d1e2f3a4b6 -> e7a9c4d5f6b8, tenancy: organization_id on all tenant tables
alembic check -> No new upgrade operations detected.
```
Backfill scenarios verified on legacy DBs (one pre-existing farm + work order):
```
single org       -> upgraded OK  (farm_org = 1, wo_org = 1)
multi org (no env)-> REFUSED      ("Tenancy backfill is AMBIGUOUS ... set TENANCY_BACKFILL_ORG_ID")
multi org + env=2 -> upgraded OK  (farm_org = 2, wo_org = 2)
```

`cd web && npm run build`: **clean** (Compiled successfully, 18/18 pages).

Migration head: `e7a9c4d5f6b8`.

### Accept criteria

- Cross-tenant suite green: **yes** — org A vs org B list isolation, cross-org
  detail/mutation → 404, and org-scoped aggregates covered for every area in the
  Phase 0 map.
- No tenant-scoped `select()` without an org filter: **yes** — adversarial grep
  audit passed; every residual raw `select(Model)` has an adjacent
  `.where(...organization_id...)` or is a legitimately-exempt token/webhook path.
- A human cannot authenticate via API key: **yes** — role keys and any human
  API-key path return 401; only the machine key + `X-Organization-Id` works.

### Deviations / notes

- The plan said "make `organization_id` non-nullable"; in reality ~20 tenant
  tables had no such column at all (Phase 0 finding), so the migration ADDs +
  backfills + constrains — larger than the plan implied, but additive and
  reversible.
- RLS: `supabase/rls_policies.sql` header updated to note the new direct
  `organization_id` on all tenant tables (previously parent-join-only); the app
  layer stays authoritative, RLS regeneration is roadmapped with the wiring work.
- New env vars documented in `.env.example`: `MACHINE_API_KEY`,
  `INTAKE_ORGANIZATION_ID`, `TENANCY_BACKFILL_ORG_ID`.
- Phase 2 follow-ups captured: DB-backed login throttle (still in-process),
  WhatsApp webhook has no signature check (Telegram does), the non-home-org
  member lock-out edge.

---

## Phase 0 — Baseline & branch — 2026-07-16

**Branch:** `production-mes` created from `main` @ `700150c`.

**Pre-existing working-tree state:** `main` carried uncommitted WIP from a prior
session (multi-assignee work orders + IndexedDB offline queue + Supabase project-ref
update in `.mcp.json`). Committed as-is on this branch as `5aa1ccb` so phase commits
stay clean. One fix was required to pass the gate: migration `c5d1e2f3a4b6` created
`work_order_assignees.created_at/updated_at` as `nullable=True` while the model
declares them NOT NULL — `alembic check` flagged the drift; the (never-applied,
never-committed) migration was corrected to `nullable=False`. If this migration was
already hand-applied to prod Supabase before the fix, the prod columns will be
nullable and need an `ALTER COLUMN ... SET NOT NULL` — verify at next prod migration.

### Gate results (all green)

`pytest -q` (venv `.venv`, offline SQLite):

```
138 passed, 277 warnings in 49.24s
```

`DATABASE_URL=sqlite:///<scratch> alembic upgrade head` (scratch DB used deliberately —
no `.env` present locally; never run the gate against prod Supabase):

```
INFO  [alembic.runtime.migration] Running upgrade  -> 49fa233d5c67, baseline schema
INFO  [alembic.runtime.migration] Running upgrade 49fa233d5c67 -> 6e1219fdb59c, add seasons table
INFO  [alembic.runtime.migration] Running upgrade 6e1219fdb59c -> a1b2c3d4e5f6, add app_users table (admin/staff login accounts)
INFO  [alembic.runtime.migration] Running upgrade a1b2c3d4e5f6 -> b2c3d4e5f6a7, add app_sessions table (server-side session revocation)
INFO  [alembic.runtime.migration] Running upgrade b2c3d4e5f6a7 -> b4b8620239bc, add organizations, members, invitations (RBAC)
INFO  [alembic.runtime.migration] Running upgrade b4b8620239bc -> d73fc3ae1bd8, add invite email verification + AppUser email / password-reset columns
INFO  [alembic.runtime.migration] Running upgrade d73fc3ae1bd8 -> c5d1e2f3a4b6, add work_order_assignees association table (multiple recipients per work order)
```

`alembic check` (after the `c5d1e2f3a4b6` nullable fix):

```
No new upgrade operations detected.
```

`cd web && npm run build`:

```
✓ build completed — 20 routes (static + dynamic), middleware 26.6 kB, no errors
```

Migration head: `c5d1e2f3a4b6` (baseline `49fa233d5c67`).

### Route → auth → org-scoping map

Method: one analysis agent per route file traced every route → service → SQLAlchemy
query for `organization_id` filtering; an independent adversarial agent per file then
tried to refute each claim. **All 25 verifications agreed, zero corrections.**
Full per-route detail (108 routes, with file:line evidence): `docs/phase0-route-auth-map.md`.

**Headline: of 108 routes, 7 are org-scoped (`yes`), 13 partial, 76 not scoped, 12 n/a.**
Only `org_routes.py` is fully scoped. Two auth worlds coexist: the session/Org-RBAC
layer (scoped) and the legacy API-key layer (`require_staff`/`require_reviewer`,
unscoped, and fully OPEN when no API keys are configured).

| Route file | Auth (router level) | Org-scoping | Routes |
|---|---|---|---|
| `alert_routes.py` | none/public (mounted bare, `app/main.py:196`) | **not-scoped** | 3 (3 no) |
| `assignee_routes.py` | `require_staff` (API-key, `main.py:206`) | **not-scoped** | 4 (4 no) |
| `audit_routes.py` | `require_staff` (API-key, `main.py:209`) | **not-scoped** | 1 (1 no) |
| `auth_routes.py` | public by design (login/me/logout, `main.py:186`) | **not-tenant-data** | 6 (6 n/a) |
| `carbon_routes.py` | `require_reviewer` (API-key) + soft `scope_context` | **partially-scoped** | 8 (8 partial) |
| `catalog_routes.py` | `require_staff` (API-key, `main.py:207`) | **not-scoped** | 9 (9 no) |
| `completion_routes.py` | worker token (hash lookup + expiry), public page | **not-scoped** | 3 (3 no) |
| `dashboard_routes.py` | none/public (mounted bare, `main.py:191`) | **not-scoped** | 5 (5 no) |
| `execution_routes.py` | `require_staff` (API-key) + `scope_context` on list | **partially-scoped** | 3 (2 no, 1 partial) |
| `lot_routes.py` | none/public (mounted bare, `main.py:192`) | **not-scoped** | 4 (4 no) |
| `map_routes.py` | none/public | **not-scoped** | 1 (1 no) |
| `observation_routes.py` | none/public (mounted bare, `main.py:190`) | **not-scoped** | 10 (10 no) |
| `ops_photo_routes.py` | worker token (upload); staff-gated listing | **not-scoped** | 2 (1 no, 1 partial) |
| `org_routes.py` | session Bearer + membership (`current_user`/`require_permission`) | **fully-scoped** | 9 (7 yes, 2 n/a) |
| `passport_routes.py` | none/public (mounted bare, `main.py:194`) | **not-scoped** | 6 (6 no) |
| `report_routes.py` | none/public (mounted bare, `main.py:198`) | **not-scoped** | 2 (2 no) |
| `review_routes.py` | `require_reviewer` (API-key) + `scope_context` on queue | **partially-scoped** | 5 (4 no, 1 partial) |
| `season_routes.py` | `require_staff` (API-key, `main.py:208`) | **not-scoped** | 4 (4 no) |
| `system_routes.py` | `require_staff` (API-key, `main.py:217`) | **partially-scoped** | 1 (1 partial) |
| `task_routes.py` | none/public (mounted bare, `main.py:195`) | **not-scoped** | 4 (4 no) |
| `telegram_routes.py` | optional shared-secret header (webhook) | **not-scoped** | 1 (1 no) |
| `timeline_routes.py` | `require_reviewer` (API-key, `main.py:214`) | **not-scoped** | 4 (4 no) |
| `weather_routes.py` | none/public (mounted bare, `main.py:197`) | **not-tenant-data** | 3 (3 n/a) |
| `whatsapp_routes.py` | webhook verify-token (GET); POST unauthenticated | **not-scoped** | 2 (1 no, 1 n/a) |
| `work_order_routes.py` | `require_staff` (API-key) + `scope_context` on list | **partially-scoped** | 8 (7 no, 1 partial) |

### Findings that shape Phase 1 (no code changed this phase)

1. **The whole observation/intake layer is unauthenticated AND unscoped.** Routers
   mounted bare in `app/main.py:190–198` (observations, dashboard, lots, passports,
   maps, tasks, alerts, reports) accept anonymous reads *and writes*
   (e.g. `POST /api/alerts/escalate` can trigger outbound email/telegram; `PATCH
   /api/alerts/{id}/read` mutates by id enumeration). The demo/member read-only
   middlewares only bind callers who *present* a Bearer token.
2. **Many tenant tables have no `organization_id` column at all** (observation-layer
   models, plus ops `assignees`, `audit_logs`, catalog `products`/`activities`,
   `timeline_events`). Phase 1's "make organization_id non-nullable" must be preceded
   by *adding* the column to these tables — a bigger migration than the plan implies.
3. **API-key open mode**: with no role keys configured, `require_staff`/
   `require_reviewer` pass everyone (role `OPEN`). `config_problems()` flags this as
   critical in prod, but the code path still exists.
4. **`scope_context` is soft** — it filters by `data_scope` (farm/lot) only when a
   session membership resolves; API-key/open callers get everything (documented
   backward compat). `data_scope` filtering ≠ org filtering.
5. **Aggregates leak cross-tenant**: `/api/carbon/*`, `/api/review-queue`,
   `/api/system/status`, `/api/timeline`, `/api/audit/*` compute over all orgs.
6. **RLS is dormant**: `supabase/rls_policies.sql` exists (opt-in GUC contract) but
   the app never sets the GUCs; several tables have no policies (no tenant key).
7. Docs (PRODUCTION_AUDIT.md 2026-06-30, GO_LIVE.md, missing-features-gaps.md) confirm:
   already implemented — tokenized links (hash+expiry), soft deletes, immutable
   executions, revision history, review flow, provider abstractions, audit logging,
   carbon snapshots, session auth with revocation + throttle (in-process — Phase 2
   target), config validation. Known config-level gaps: email console-only, CORS `*`,
   prod migrations must be applied by hand, credentials exposed in an early chat must
   be rotated.

### Deviations from plan

- Fixed nullable timestamps in the uncommitted WIP migration `c5d1e2f3a4b6` (gate
  failure; constraint 7 requires fixing before moving on). No other code touched.
- Alembic gate ran against a scratch SQLite DB, not a live Postgres — no local `.env`
  exists and running `upgrade head` against prod Supabase from a gate script is
  unacceptable. Prod migration remains a deliberate manual step (see memory/docs).
