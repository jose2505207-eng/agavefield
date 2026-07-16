# PHASE_LOG — Agave Field → Production MES

One dated entry per phase of `PRODUCTION_MES_PLAN.md`. Gate = `pytest -q` green,
`alembic upgrade head && alembic check` clean, `cd web && npm run build` clean.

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
