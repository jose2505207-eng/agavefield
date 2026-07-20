# Field Outcomes & Learning module

Turns AgaveField from **"here is proof we did the work"** into **"here is proof
of what happened because we did the work."** A work order can declare a
verifiable expected outcome; approving the work schedules the follow-up
measurement; the agronomist records the result, which is compared to the
baseline and the acceptable range.

## Model

Two additive tables (migration `c8e1f2a3b4d5`, additive-only):

- **`work_order_outcome_specs`** — at most one per work order (unique
  `work_order_id`). The plan: `metric`, `unit`, `measurement_method`,
  `baseline_value` (+ `baseline_captured_at`), `expected_value`,
  `acceptable_min`/`acceptable_max` (the range/threshold, either bound optional
  → one-sided allowed), `follow_up_date`, `responsible_person` /
  `responsible_assignee_id`, `notes`.
- **`outcome_observations`** — the follow-up measurement. Created automatically
  on approval; snapshots the spec's targets (`metric`, `unit`, `baseline_value`,
  `expected_value`, `acceptable_min/max`, `responsible_person`) so later spec
  edits never rewrite recorded history. Holds `measured_value`, `measured_at`,
  `recorded_by`, `delta_vs_baseline`, `result`, optional GPS, `notes`, and
  `status` (`scheduled` | `recorded` | `cancelled`).

Both are tenant-scoped (`organization_id`, mandatory server-side filter).

## The learning loop

1. **Define** — create a work order with an optional `outcome` block (or
   `POST /api/work-orders/{id}/outcome-spec` later).
2. **Approve** — when a submitted execution is approved
   (`POST /api/review/{execution_id}/approve`), `outcome_service.
   ensure_observation_for_work_order` creates ONE follow-up observation
   (idempotent: no spec → nothing; already scheduled → returns the existing
   one; approving several executions of the same WO still yields one
   observation). `due_date` = the spec's `follow_up_date`.
3. **Measure** — `POST /api/outcomes/{observation_id}/record` with
   `measured_value`. The service computes:
   - `delta_vs_baseline = measured − baseline` (null if no baseline),
   - `result`: `met`/`not_met` when an acceptable range is set
     (`min ≤ measured ≤ max`, either bound optional), else `inconclusive`.
4. **Learn / re-propose** — recorded results (with delta and pass/fail vs the
   agreed threshold) are the ground truth for the next reviewed proposal.

**Overdue** is derived at read time (`status = scheduled` AND `due_date` in the
past) — no background job, so it stays serverless-safe.
`GET /api/outcomes/overdue` and the `is_overdue` flag surface it.

## API

```
POST   /api/work-orders/{id}/outcome-spec     (can_create_work_orders)
GET    /api/work-orders/{id}/outcome-spec
PATCH  /api/work-orders/{id}/outcome-spec     (can_create_work_orders)
GET    /api/outcomes[?status=&work_order_id=&overdue_only=]
GET    /api/outcomes/overdue
GET    /api/outcomes/{observation_id}
POST   /api/outcomes/{observation_id}/record  (can_review_work_orders)
```

Defining the target is a planning action (`can_create_work_orders`); recording
the verified result is a verification action (`can_review_work_orders`). Reads
need only an authenticated tenant context; cross-tenant ids answer 404.

## Frontend

`web/app/(app)/outcomes/page.tsx` — "Follow-ups due" (with inline record form
for reviewers) and a "Recorded" table showing baseline → measured → Δ → result.
Nav entry `outcomes` is permission-gated in `rbac_service._nav_for`.

## Examples this supports

Soil moisture before/after irrigation; infiltration rate before/after keyline
work; pest incidence before vs 7–14 days after treatment; weed coverage
before/after control; plant mortality by lot; actual vs planned fertilizer;
labor hours / cost per hectare; yield or quality tied back to the work.

## Deliberately deferred (roadmap from the module brief)

- **Operational economics** — actual labor hours, machinery/fuel, input
  consumption, and cost snapshots on each `ExecutionRecord`; cost-per-ha /
  per-plant; "best result per cost" comparisons. Carbon becomes one outcome
  among cost/water/labor/soil/crop. (Next slice — the outcome model is the hook
  these attach to.)
- **Offline hardening for outcome capture** — recording measurements offline
  through the existing `/sync/v1` queue (foundation already exists:
  `docs/offline/sync-protocol.md`).
- **Human-reviewed field intelligence** — explainable proposals (unsafe
  weather, dose over range, GPS outside field, inventory overrun, repeated
  corrections, overdue follow-up, outcome missed threshold). The outcome
  `result`/overdue signals are inputs to this.
- **Keyline Studio → Open Roots → AgaveField** — a reviewed land-design
  proposal becomes work orders that later collect these outcome observations
  (the module + Open Roots slices already provide the intervention→work-order
  and event rails).
