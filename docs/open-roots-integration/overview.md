# Open Roots integration — overview

AgaveField is an independent field-operations application that can ALSO run as
an Open Roots module. The two never share a database or import each other's
code; integration happens exclusively through:

1. the **module manifest** (`module-manifest.json`, served at
   `GET /module/v1/manifest`) — discovery,
2. the **versioned module API** (`/module/v1/*`) — machine-to-machine calls
   from Open Roots into AgaveField,
3. **signed webhooks** in both directions — events out (transactional outbox),
   events in (`POST /module/v1/webhooks/open-roots`),
4. **external references** — Open Roots ids are stored in the
   `external_references` table, never as AgaveField primary keys.

Standalone mode is the default and is never degraded: with no Open Roots
configuration the module surface answers 503 (auth'd routes) while every
existing workflow — admin UI, tokenized worker links, offline completion,
review, carbon, audit — works exactly as before. Open Roots downtime never
blocks field execution; at worst outbound events queue in the outbox.

## Deployment modes

```
AGAVE_DEPLOYMENT_MODE=standalone   # default
AGAVE_DEPLOYMENT_MODE=open_roots
```

The authenticated `/module/v1` surface activates when
`OPEN_ROOTS_CLIENT_SECRET` is set (see `.env.example`). Both modes run the same
domain logic (work-order state machine, execution records, sync).

## Authentication (machine-to-machine)

Open Roots authenticates with short-lived HMAC service tokens
(`Authorization: Bearer <token>`), format `base64url(claims).hmac_sha256(secret)`:

| claim | meaning |
|---|---|
| `iss` | must equal `OPEN_ROOTS_CLIENT_ID` |
| `aud` | must be `"agave-field"` |
| `exp` / `iat` | short TTL (default 300 s) |
| `jti` | unique token id |
| `org` | EXTERNAL Open Roots organization UUID the call acts for |
| `installation_id` | module installation |
| `scopes` | reserved permission claims |

A token scoped to org A can never read or mutate org B (server-side check +
tenant filters; cross-tenant ids answer 404). Rotate by changing the shared
secret on both sides. `app/services/module_auth.py` documents the scheme and
`mint_service_token()` reproduces it for tests/tooling.

## Resource mapping (external references)

| Open Roots resource | AgaveField projection |
|---|---|
| organization | `Organization` (workspace), via `POST /module/v1/workspaces` |
| project | reference-only projection (`external_references` + metadata), via `POST /module/v1/projects` |
| field | `Farm` projection, via `POST /module/v1/fields` |
| workflow / approved intervention | `WorkOrder` (provenance columns + workflow reference) |
| consumed event ids | `processed_event` references (webhook dedup) |

All mapping operations are idempotent (DB-unique on provider+type+external id).
Projections are references: re-mapping refreshes names/metadata but can never
re-point an external id at a different local row.

## The intervention flow (first vertical slice)

1. Keyline Studio produces a recommendation; a human approves it **in Open
   Roots** (AgaveField never auto-executes algorithmic output and never sees
   Keyline internals).
2. Open Roots calls `POST /module/v1/work-orders` (or delivers
   `openroots.intervention.approved` to the webhook) with the normalized
   intervention request (`source_module`, `source_resource_*`,
   `external_workflow_id`, org/project/field external ids, title, geometry,
   instructions, warnings...).
3. AgaveField creates **exactly one** work order (idempotent on the workflow
   reference; retries and duplicate webhooks replay the same work order) in
   status `approved`, publishes `agave.work_order.created`.
4. Field execution proceeds on AgaveField's own rails: tokenized worker link,
   offline mobile completion, `/sync/v1` push on reconnect.
5. AgaveField publishes `agave.observation.created` per immutable execution
   record and `agave.work_order.completed` carrying `external_workflow_id`,
   which lets Open Roots correlate the outcome to the originating
   recommendation.

## Work-order state machine

Statuses: `draft, proposed, pending_approval, approved, scheduled, assigned,
sent, in_progress, paused, blocked, submitted, completed, cancelled, rejected`
(`sent` = legacy "worker link delivered"). Transitions are validated in
`app/services/work_order_state.py`; every change is recorded in
`work_order_transitions` (actor, actor type, reason, device, GPS, correlation
id) and bumps the work order's `sync_version`. Terminal: `completed`,
`cancelled`, `rejected`. Invalid transitions answer 409 (module API) or a
`conflict` sync result.

## Events

See `contracts/README.md` and `contracts/events/*.schema.json`. Outbound
delivery is a transactional outbox with signed webhooks, retry/backoff and an
auditable publish log; trigger delivery with `POST /module/v1/outbox/deliver`
(cron on serverless). Inbound webhooks are signature-checked and deduplicated
on `event_id`, so redelivery and out-of-order duplicates are safe.

## Endpoint summary

```
GET  /module/v1/manifest | /health | /readiness | /capabilities   (public)
POST /module/v1/workspaces            GET /module/v1/workspaces/{ext_org_id}
POST /module/v1/projects              GET /module/v1/projects/{ext_project_id}
POST /module/v1/fields
POST /module/v1/work-orders           GET /module/v1/work-orders[/{id}]
GET  /module/v1/work-orders/{id}/transitions
POST /module/v1/work-orders/{id}/assign|start|pause|complete|cancel
POST /module/v1/outbox/deliver
POST /module/v1/webhooks/open-roots
POST /sync/v1/pull | /sync/v1/push    GET /sync/v1/status         (worker-token)
```

## What is deliberately NOT here yet

Next phases (see `docs/open-roots-integration/assessment.md` §13): consumed
membership/permission events, PWA sync client in `web/`, embedded `/embed/*`
routes, resumable attachment upload sessions, device registration with
revocable sessions, generated TS/Python clients, mocked-Open-Roots CI harness.
