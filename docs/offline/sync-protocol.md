# Offline sync protocol (/sync/v1)

The field device (worker phone) is offline-first: it downloads its assigned
work orders while connected, executes in the field with no signal, and pushes
queued mutations when connectivity returns. The client talks ONLY to the
AgaveField backend — never to Open Roots.

## Security model

Every mutation carries the work-order **completion token** that authorizes it —
the same hash-stored, expiring, rotatable token that secures the existing
mobile completion page. No admin session exists on a field device. All
endpoints are per-IP rate limited (`SYNC_RATE_LIMIT`).

## Pull

```
POST /sync/v1/pull
{"device_id": "<stable client uuid>", "tokens": ["<wo token>", ...]}
```

Returns a snapshot per valid token — work order + items + `sync_version` —
plus per-token errors (`invalid_or_expired_token`) and `server_time`. The
client caches snapshots (IndexedDB) for offline rendering.

## Push

```
POST /sync/v1/push
{"device_id": "...", "mutations": [
  {"mutation_id": "<client uuid>", "token": "<wo token>",
   "operation": "work_order.start" | "observation.create" | "work_order.complete",
   "payload": {...}, "base_version": 3, "client_timestamp": "..."}]}
```

- **Exactly-once**: `mutation_id` is a unique ledger key (`sync_mutations`).
  A replayed mutation returns status `duplicate` with the ORIGINAL result —
  safe to retry the whole queue after any failure.
- **Partial success**: each mutation runs in its own savepoint. One bad
  mutation yields `error`/`conflict` for itself only; the rest of the batch
  applies. The client removes applied/duplicate mutations from its queue and
  keeps/flags the others.
- **Ordering**: mutations apply in array order; queue them chronologically.
- Photos upload first (existing hardened `POST /api/photos/upload`, also
  token-authorized) exactly like the current offline queue; the resulting
  photo ids ride in `observation.create` payloads.

### Operations

| op | payload | server effect |
|---|---|---|
| `work_order.start` | `{gps_latitude?, gps_longitude?, actor?}` | state-machine transition → `in_progress` (idempotent if already in progress); transition row records device + GPS |
| `observation.create` | the completion-submit shape (`items[]`, GPS, notes, `evidence_photo_ids`) | immutable `ExecutionRecord`(s) + weather + carbon; re-submissions form a revision chain; publishes `agave.observation.created` |
| `work_order.complete` | `{completion_summary?, gps_*}` | transition → `completed` (idempotent if already completed); publishes `agave.work_order.completed` |

### Results

Each mutation returns
`{mutation_id, status: applied|duplicate|conflict|error, server_version,
result?, conflict?, error?}`.

## Conflict rules

- Observations and photos are **append-only → always merge** (revision chain,
  never overwritten).
- Start/complete are **idempotent** when the order is already in the target
  state.
- Any other transition that no longer applies (e.g. `start` after another
  device completed, order cancelled while offline) returns `conflict` with the
  canonical server state (`server_status`, `server_version`). Nothing is
  silently overwritten; the client surfaces the conflict and keeps local
  evidence.
- A token expired/rotated/cancelled while offline yields
  `error: invalid_or_expired_token`; queued evidence stays on the device for
  support (matches PRODUCTION_MES_PLAN Phase 6 rule).
- `base_version` (from the last pull) is stored as a claim on the ledger row
  for diagnostics; server state validation is authoritative.

## Status

`GET /sync/v1/status?device_id=...` → this device's ledger counts by status +
aggregate outbox health + server time. No tenant data.

## Restart recovery

The ledger lives server-side and the queue client-side (IndexedDB, already
implemented in `web/lib/offline-queue.ts` for the legacy submit path). After an
app restart the client replays its whole queue; duplicates are absorbed by the
mutation ledger. Migrating the completion page's queue from the legacy submit
endpoint onto `/sync/v1` is the next frontend phase.
