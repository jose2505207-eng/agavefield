# Multi-crop migration — Phase 1

AgaveField is becoming a multi-crop field-operations engine while remaining the
first agave-focused distribution. This is an **incremental generalization in
place** — not a clone or rewrite. Phase 1 adds the crop-identity foundation and
one working vertical slice (define crops → create plantings → tie work orders to
plantings) without disturbing any legacy agave data.

## Coupling inventory

**Universal (crop-neutral — already reusable, preserved):**
- `WorkOrder`, `WorkOrderItem`, `ExecutionRecord`, `PhotoEvidence`
- `Activity`, `Product`, `Assignee`, `Season`
- `Review`, `TimelineEvent`, `AuditLog`, carbon snapshots
- Secure tokenized completion links, human approval, RBAC/tenancy

**Configurable (made crop-aware this phase):**
- `Lot.crop_type` — free-form string, default `agave_azul`. **Now a deprecated
  compatibility field**: kept and unchanged, but new business logic must read
  crop identity from `Planting.crop_id`, never from this string.
- Work orders — gain an optional `planting_id`; crop context flows from the
  planting.

**Agave-specific (deliberately NOT generalized this phase):**
- `AgavePassport` and every `agave_passport_id` reference (observations, tasks,
  alerts, work orders, photos, timeline).
- `passport_service` AGV- identifiers; Hermes prompts; Telegram/WhatsApp/email
  agave wording; demo/seed data.

## New model relationships

```
CropDefinition (shared identity: agave, maize, …)
  └── CropVariety (crop_id FK; unique per crop+code: azul, …)

Planting (tenant-scoped crop-cycle instance)
  ├── crop_id     FK → crop_definitions   (required)
  ├── variety_id  FK → crop_varieties     (optional; must match crop_id)
  ├── farm_id     FK → farms              (optional)
  ├── lot_id      FK → lots               (optional)
  ├── season_id   FK → seasons            (optional)
  └── organization_id FK → organizations  (tenant owner, server-resolved)

WorkOrder.planting_id  FK → plantings     (optional, additive)
```

Crop definitions and varieties are **shared identity** (org-neutral): every org
draws from one crop catalog. Plantings are **tenant data** (org-scoped, member
data-scope filtered).

### A lot has many plantings

A lot is a place; a **planting** is "this crop, this cycle, on this lot." A lot
may have multiple plantings **over time** (rotation: agave harvested → maize
planted) or **concurrently** (intercropping). Work orders attach to a planting,
so crop context is unambiguous even when a lot's history spans crops. This is
why crop identity does not live on the lot.

## Work-order planting rules

- `planting_id` is optional; legacy orders (NULL) keep working unchanged.
- A supplied planting must exist, belong to the caller's org, and be
  `planned` or `active`.
- A variety on a planting must belong to that planting's crop.
- If the work order omits `lot_id`/`field_id`/`season_id`, they are **derived**
  from the planting.
- If it supplies one that **conflicts** with the planting's, the request is
  rejected (HTTP 400) — no silent overwrite.
- Duplicating a work order copies `planting_id` (and succeeds even if the
  planting has since closed — a copy is not a new assignment).
- Crop identity for new functionality comes from `Planting.crop_id`, never from
  `AgavePassport`.

## Legacy compatibility strategy

- No legacy table/column is renamed or dropped: `agave_passports`,
  `AgavePassport`, `agave_passport_id`, `Lot.crop_type` are all intact.
- `Lot.crop_type` keeps its `agave_azul` default this phase (changing it is
  deferred). It is documented as deprecated-for-logic; the model docstring and
  this file are the record.
- Completion, evidence, review, carbon and audit are untouched and work without
  any crop-specific knowledge.

## Backfill (opt-in, non-destructive)

`scripts/backfill_crop_context.py` creates crop identity + one legacy planting
per lot from `Lot.crop_type`, without modifying any legacy row.

- **Dry run by default**; writes only with `--apply`.
- **Idempotent**: one planting per lot via the stable code `PL-LEGACY-LOT-<id>`;
  crops/varieties looked up by code. Re-running creates nothing new.
- `agave_azul` → crop `agave` (Agave tequilana) + variety `azul` (Blue Agave).
- Any other non-empty `crop_type` → a slug-coded crop with **no invented**
  scientific name or variety (shown in dry-run output for review).
- Preserves `Lot.planted_at` and `estimated_age_months` onto the planting.
- Never alters or clears `Lot.crop_type`. Never runs at app startup.

Preview safely (no writes):

```
DATABASE_URL=<your db url> python -m scripts.backfill_crop_context
```

Apply after reviewing the dry-run output:

```
DATABASE_URL=<your db url> python -m scripts.backfill_crop_context --apply
```

### Rollback considerations

- Schema rollback: `alembic downgrade a9c8d7e6f5b4` drops only the objects this
  migration introduced (`crop_definitions`, `crop_varieties`, `plantings`,
  `work_orders.planting_id`). No legacy data is affected.
- Data rollback (after `--apply`): backfilled plantings carry
  `created_by='backfill'` and `PL-LEGACY-LOT-*` codes, so they are identifiable
  and removable if ever needed. Because `Lot.crop_type` was never touched, the
  legacy source of truth is intact.

## Migration

- Revision `b7d4e9f10a23`, down_revision `a9c8d7e6f5b4`. Fully additive; works
  on PostgreSQL and SQLite (batch_alter for the SQLite ADD COLUMN + FK).

## Deliberately deferred to later phases

- Generic `ManagementUnit` replacing `AgavePassport`.
- Crop-specific activity packs and dynamic forms.
- Generalizing `FieldObservation`, `Task`, `Alert` away from `AgavePassport`.
- Crop-specific AI prompts / diagnosis; maize agronomic recommendations.
- Changing or removing `Lot.crop_type`'s default.
- OpenRoots outbox/events wiring for crop entities and a crop-pack manifest.
- Repository extraction or application-wide rebranding.
