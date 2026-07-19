# AgaveField → Open Roots module — repository assessment

Date: 2026-07-19. Branch: `production-mes` (Phases 0–2 of `PRODUCTION_MES_PLAN.md`
complete). This document is the pre-implementation assessment required before the
Open Roots module refactor, and the record of the architecture decisions behind
the first vertical slice.

## 1. Current architecture

- **Backend:** Python 3.12 / FastAPI / SQLAlchemy 2.0 / Pydantic v2. Single app
  (`app/main.py`), routers in `app/api/*`, business logic in `app/services/*`.
  Deployed as one Vercel serverless function (`api/index.py`); also runs under
  `docker-compose.yml` (postgis + api + streamlit).
- **DB:** Supabase PostgreSQL in prod, SQLite in tests. Alembic is the schema
  authority; single linear chain, head `f1c8b2d3e4a5`.
- **Frontends:** canonical Next.js admin (`web/`, session cookie → same-origin
  proxy), legacy Streamlit dashboard, legacy self-contained FastAPI worker HTML
  page. Worker mobile page: `web/app/complete/[token]/page.tsx`.
- **Auth:** per-user sessions (`AppUser` + `app_sessions`, HMAC-signed stateless
  tokens with server-side jti revocation); org RBAC (`Organization`,
  `OrganizationMember` with 10 permission booleans + `data_scope`); machine
  callers use `X-API-Key` + `X-Organization-Id`. No open mode. Every tenant
  router is mounted behind `require_tenant` (`TenantContext`), and every
  tenant-scoped query filters by `organization_id` (Phase 1). DB-backed rate
  limiting + login lockout (Phase 2), serverless-safe.
- **Field-worker surface:** tokenized per-work-order links (SHA-256 hash only,
  expiry, rotation), public mobile completion page, hardened photo upload
  (allowlist, size caps, re-encode, EXIF strip).

## 2. Existing domain model (owned by AgaveField — preserved)

`app/models/operations.py`: `WorkOrder` (status: draft/sent/submitted/cancelled,
soft delete), `WorkOrderItem` (locked carbon snapshots), `ExecutionRecord`
(immutable, revision chain via `is_revision_of_id`, GPS, weather, carbon),
`PhotoEvidence`, `Review`, `TimelineEvent`, append-only `AuditLog`, catalogs
(`Product`, `Activity`, `Assignee`, `Season`). Agronomy base in
`app/models/database.py`: `Farm`(field), `Lot`, `FieldZone`, `AgavePassport`,
plus the observation/intake layer (Telegram/WhatsApp `FieldObservation`, tasks,
alerts).

**Works today and must be preserved:** work-order create → send tokenized link →
worker completes on mobile (GPS + photos + weather snapshot) → immutable
execution records with carbon → review/correction cycle → audit log + timeline.
228 pytest tests green; strict cross-tenant isolation tests.

## 3. Existing offline capability

- `web/lib/offline-queue.ts`: IndexedDB queue (`agavefield-offline`) storing the
  submission payload **and photo Blobs**; the completion page detects
  `navigator.onLine`, queues when offline, replays photos-then-submit on
  reconnect.
- Server-side idempotency for those replays: **none** (re-submission creates a
  revision, which is safe but not duplicate-proof). No sync cursor, no
  per-record versions, no mutation ids, no conflict surface. No service
  worker/PWA shell yet (planned in `PRODUCTION_MES_PLAN.md` Phase 6).

## 4. Existing integration points

Inbound only: Telegram webhook (secret header) and WhatsApp webhook
(verify-token). Provider abstractions for email/storage/weather. **No** outbound
webhooks, no event outbox, no idempotency keys, no external-reference mapping,
no versioned public API, no module manifest, no Google Forms/spreadsheet
integrations (CSV catalog import only).

## 5. Boundary violations found

None against the Open Roots rules — AgaveField never imports Open Roots or
Keyline code and owns its DB. Internal boundary notes:

1. Work-order **status transitions are decentralized** — services assign
   `wo.status = ...` directly; only cancel/patch guard a terminal set. No
   transition history.
2. The observation layer and ops layer share the app but have deliberate
   divergences (two weather tables, two timelines) — documented in
   `docs/wiki/data-flow.md`, unchanged by this work.
3. The worker page calls the backend directly for multipart uploads (bypassing
   the Next proxy) — acceptable (token-authorized public endpoint).

## 6. Target module architecture (adapted to this repo, not imposed)

The spec's `backend/api/{standalone,module_v1,sync_v1}` layout maps onto the
existing structure — we adapt rather than move directories:

| Spec concept | This repo |
|---|---|
| `api/standalone` | existing `app/api/*` routers (unchanged) |
| `api/module_v1` | `app/api/module_v1.py` → `/module/v1/*` |
| `api/sync_v1` | `app/api/sync_v1.py` → `/sync/v1/*` |
| `domain` state machine | `app/services/work_order_state.py` |
| `integrations/open_roots` | `app/services/module_auth.py`, `external_ref_service.py`, `event_outbox_service.py` (adapter code; domain services stay ignorant of Open Roots) |
| `events` + outbox | `event_outbox` table + `event_outbox_service` |
| `contracts/` | `contracts/` (event JSON Schemas, manifest schema) |
| manifest | `module-manifest.json` (validated at startup + in tests) |

Deployment modes: `AGAVE_DEPLOYMENT_MODE=standalone|open_roots`. The module
surface activates only when Open Roots credentials are configured; standalone
behavior is untouched either way. Same domain logic in both modes.

## 7. Proposed work-order state machine

Statuses (snake_case, superset of the legacy set):
`draft, proposed, pending_approval, approved, scheduled, assigned, sent,
in_progress, paused, blocked, submitted, completed, cancelled, rejected`.
`sent` is the legacy "link delivered to worker" state and remains first-class.

Transitions enforced in `work_order_state.transition()` (domain layer); every
transition records actor, actor_type, timestamps, previous/new state, reason,
device id, correlation id in `work_order_transitions`, bumps `sync_version`,
and emits outbox events for started/completed/cancelled. Legacy admin paths
(send/link/cancel/submit) are routed through the same recorder in
non-enforcing mode this slice (they keep their existing guards); module and
sync paths are strictly enforced. Tightening legacy paths to strict enforcement
is a follow-up phase (it needs a migration of existing test expectations).

## 8. Proposed sync protocol (`/sync/v1`)

Device-scoped, worker-token-authorized (the existing security model for field
work), rate-limited:

- `POST /sync/v1/pull` — `{device_id, tokens[]}` → current work-order
  snapshots + `sync_version` each + server time.
- `POST /sync/v1/push` — `{device_id, mutations[]}`; each mutation
  `{mutation_id (client UUID), token, operation, payload, base_version,
  client_timestamp}`. Operations this slice: `work_order.start`,
  `observation.create` (immutable execution record + photo refs),
  `work_order.complete`. **Partial success**: each mutation is processed in a
  savepoint; results are per-mutation (`applied | duplicate | conflict |
  error`). Duplicates are detected via a unique `mutation_id` ledger
  (`sync_mutations`) and return the originally stored result (exactly-once
  effect). Conflicts (invalid transition for current server state, stale
  `base_version` on transitions) return the canonical server state and are
  never silently destructive — observations are append-only and always merge.
- `GET /sync/v1/status?device_id=` — device mutation counts + outbox health.

Photos ride the existing hardened `POST /api/photos/upload` (token-authorized),
uploaded before the mutation push exactly as the current offline queue does.
Resumable chunked upload is a later phase.

## 9. Proposed module API (`/module/v1`)

Machine-to-machine, authenticated by short-lived HMAC-signed service tokens
(client-credentials style: issuer = Open Roots, audience = `agave-field`,
expiry, jti, external organization claim; same stdlib HMAC scheme as the
existing session tokens — no new dependencies).

Slice endpoints: `GET manifest|health|readiness|capabilities`;
`POST/GET workspaces` (Open Roots org → local Organization, idempotent);
`POST/GET projects` (projection stored as external reference + metadata);
`POST/GET fields` (Open Roots field → local `Farm` projection);
`POST /work-orders` (**approved intervention → idempotent work order**, keyed
by `(source_module, source_resource_type, source_resource_id)` and
`external_workflow_id`), `GET /work-orders`, `GET/PATCH /work-orders/{id}`,
`POST /work-orders/{id}/{assign|start|complete|cancel}` via the state machine.
Request/correlation ids honored; Open Roots ids are **never** local PKs —
they live in `external_references` (unique per provider+type+external id,
idempotent mapping).

## 10. Proposed event catalog (published)

Envelope per the module spec (event_id, event_type, event_version, occurred_at,
source `agave-field`, installation/organization/project/field external ids,
actor, correlation/causation ids, data). Transactional outbox
(`event_outbox`), delivered by signed webhook (HMAC signature header) with
retry + backoff; delivery is triggered by a worker endpoint (serverless-safe —
Vercel has no resident workers) and never blocks field operations.

Slice events: `agave.work_order.created`, `agave.work_order.started`,
`agave.work_order.completed` (references `external_workflow_id`),
`agave.work_order.cancelled`, `agave.observation.created`. JSON Schemas in
`contracts/events/`. Consumed-event handling (webhook receiver, processed-event
ledger) is the next phase.

## 11. Offline risks

1. **Stale authorization offline** — worker tokens already expire server-side;
   queued work against an expired/cancelled order must fail visibly on sync
   (conflict result), not silently. Covered by conflict tests.
2. **Duplicate replay** — solved by the mutation ledger; the legacy submit path
   (revision chain) remains as defense in depth.
3. **Photo blobs in IndexedDB** — survive restart (already true); resumable
   upload for very large media is deferred.
4. **Clock skew** — client timestamps recorded as claims; server time is
   authoritative for ordering (`occurred_at`, `sync_version`).

## 12. Migration risks & data-migration requirements

- All schema changes are **additive** (new tables + nullable/defaulted columns
  on `work_orders`); no backfill needed beyond `sync_version` default 1 and
  `source='local'` for existing rows (server defaults handle both).
- Prod Supabase must be migrated by hand (established process — see
  `PHASE_LOG.md` / memory); `alembic upgrade head` on scratch DBs in the gate.
- Existing 228 tests are the regression net; legacy status writes stay
  behavior-identical this slice.

## 13. Incremental implementation plan

1. **This slice:** manifest + validation; `external_references`; service-token
   auth; `/module/v1` (workspace/project/field mapping + idempotent
   intervention → work order + transitions); state machine + transition
   history + `sync_version`; event outbox + signed delivery;
   `/sync/v1` pull/push with mutation ledger, partial success, conflicts;
   contract schemas; docs; tests (idempotency, tenant isolation, offline e2e,
   completion↔workflow correlation).
2. Webhook consumption from Open Roots (processed-event ledger, out-of-order
   safety) + permission claims → local permission mapping.
3. Frontend: PWA shell + sync-client rewrite of the offline queue onto
   `/sync/v1`; pending-change indicators; conflict UI; embedded
   `/embed/work-orders` routes with strict origin controls.
4. Attachment upload sessions (resumable, checksums) + malware-scan adapter.
5. Device registration + revocable device sessions + permission snapshots
   with expiry.
6. Contract packages (OpenAPI export per router, generated TS client), CI
   contract jobs, mocked-Open-Roots integration harness.

Convergence with `PRODUCTION_MES_PLAN.md`: this work implements Phase 6's
offline server side early and adds the module layer; remaining MES phases
(3–5, 7) are unaffected and still pending approval.
