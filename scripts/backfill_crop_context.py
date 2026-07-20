"""Controlled legacy → multi-crop backfill.

Creates crop identity + one legacy planting per lot from the deprecated
``Lot.crop_type`` free-form string, WITHOUT touching any legacy data.

Safety contract:
- DRY-RUN BY DEFAULT. Writes only with an explicit ``--apply`` flag.
- Idempotent: re-running creates no duplicates (stable planting codes + a
  code-based crop/variety lookup).
- Never runs at application startup — this is an operator tool.
- Never alters or clears ``Lot.crop_type`` (it stays as a compatibility field).
- ``crop_type=agave_azul`` maps to a known crop+variety; any OTHER non-empty
  ``crop_type`` is reported with a PROPOSED normalized mapping only — we never
  invent a scientific name or variety we don't actually know.

Usage:
    python -m scripts.backfill_crop_context               # dry run (default)
    python -m scripts.backfill_crop_context --apply        # write changes
    python -m scripts.backfill_crop_context --organization 3   # limit to one org
"""
from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

from sqlalchemy import select

from app.db import SessionLocal
# Register every model module so all FK target tables (e.g. ``seasons`` behind
# Planting.season_id) are present in the shared metadata before any ORM flush —
# this script runs standalone, without conftest's model imports.
from app.models import database as _database  # noqa: F401
from app.models import integration as _integration  # noqa: F401
from app.models import operations as _operations  # noqa: F401
from app.models.crops import CropDefinition, CropVariety, Planting
from app.models.database import Lot

# Known, curated mapping. Only agave_azul is fully known (name + variety).
KNOWN_CROPS = {
    "agave_azul": {
        "crop_code": "agave",
        "crop_common_name": "Agave",
        "scientific_name": "Agave tequilana",
        "variety_code": "azul",
        "variety_name": "Blue Agave / Agave Azul",
    },
}


@dataclass
class Totals:
    inspected: int = 0
    proposed: int = 0
    created: int = 0
    skipped: int = 0
    conflicted: int = 0
    notes: list[str] = field(default_factory=list)


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", value.strip().lower()).strip("_") or "unknown"


def _planting_code_for_lot(lot_id: int) -> str:
    """Stable, collision-free legacy code so re-runs are idempotent."""
    return f"PL-LEGACY-LOT-{lot_id}"


def _proposed_mapping(crop_type: str) -> dict:
    """Mapping for a non-empty crop_type. Known values are curated; unknown
    values get a slug-based crop code and NO invented scientific name/variety."""
    key = crop_type.strip().lower()
    if key in KNOWN_CROPS:
        return dict(KNOWN_CROPS[key])
    return {
        "crop_code": _slug(key),
        "crop_common_name": crop_type.strip().title(),
        "scientific_name": None,   # never guessed
        "variety_code": None,
        "variety_name": None,
    }


def _get_or_create_crop(db, mapping: dict, *, apply: bool, totals: Totals) -> Optional[CropDefinition]:
    crop = db.execute(
        select(CropDefinition).where(CropDefinition.code == mapping["crop_code"])
    ).scalars().first()
    if crop is not None:
        return crop
    if not apply:
        return None
    crop = CropDefinition(
        code=mapping["crop_code"], common_name=mapping["crop_common_name"],
        scientific_name=mapping.get("scientific_name"), created_by="backfill",
        default_tracking_level="lot",
    )
    db.add(crop)
    db.flush()
    totals.notes.append(f"created crop '{crop.code}'")
    return crop


def _get_or_create_variety(db, crop: CropDefinition, mapping: dict, *,
                           apply: bool) -> Optional[CropVariety]:
    if not mapping.get("variety_code"):
        return None
    variety = db.execute(
        select(CropVariety).where(CropVariety.crop_id == crop.id,
                                  CropVariety.code == mapping["variety_code"])
    ).scalars().first()
    if variety is not None:
        return variety
    if not apply:
        return None
    variety = CropVariety(crop_id=crop.id, code=mapping["variety_code"],
                          name=mapping["variety_name"])
    db.add(variety)
    db.flush()
    return variety


def run(*, apply: bool = False, organization_id: Optional[int] = None) -> Totals:
    totals = Totals()
    db = SessionLocal()
    try:
        stmt = select(Lot)
        if organization_id is not None:
            stmt = stmt.where(Lot.organization_id == organization_id)
        lots = list(db.execute(stmt.order_by(Lot.id)).scalars().all())

        for lot in lots:
            totals.inspected += 1
            crop_type = (lot.crop_type or "").strip()
            if not crop_type:
                totals.skipped += 1
                totals.notes.append(f"lot {lot.id}: blank crop_type -> skipped")
                continue

            code = _planting_code_for_lot(lot.id)
            existing = db.execute(
                select(Planting).where(Planting.planting_code == code)
            ).scalars().first()
            if existing is not None:
                totals.skipped += 1  # idempotent: already backfilled
                continue

            mapping = _proposed_mapping(crop_type)
            totals.proposed += 1
            label = (f"lot {lot.id} (org {lot.organization_id}): crop_type='{crop_type}' -> "
                     f"crop '{mapping['crop_code']}'"
                     + (f", variety '{mapping['variety_code']}'" if mapping.get("variety_code")
                        else " (no known variety)")
                     + (" [scientific name unknown]" if mapping.get("scientific_name") is None
                        else ""))
            totals.notes.append(("APPLY " if apply else "DRY-RUN ") + label)

            crop = _get_or_create_crop(db, mapping, apply=apply, totals=totals)
            variety = _get_or_create_variety(db, crop, mapping, apply=apply) if crop else None

            if not apply:
                continue

            planting = Planting(
                planting_code=code,
                organization_id=lot.organization_id,
                farm_id=lot.farm_id,
                lot_id=lot.id,
                crop_id=crop.id,
                variety_id=variety.id if variety else None,
                planted_at=lot.planted_at,
                estimated_age_months=lot.estimated_age_months,
                status="active",
                tracking_level="lot",
                notes=f"Backfilled from Lot.crop_type='{crop_type}'",
                created_by="backfill",
            )
            db.add(planting)
            db.flush()
            totals.created += 1

        if apply:
            db.commit()
        else:
            db.rollback()
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        totals.conflicted += 1
        totals.notes.append(f"ERROR: {exc}")
    finally:
        db.close()
    return totals


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Backfill multi-crop context from Lot.crop_type")
    parser.add_argument("--apply", action="store_true",
                        help="Write changes. Without this flag the script is a dry run.")
    parser.add_argument("--organization", type=int, default=None,
                        help="Limit to a single organization id.")
    args = parser.parse_args(argv)

    mode = "APPLY (writing)" if args.apply else "DRY RUN (no writes)"
    print(f"[backfill_crop_context] {mode} — {datetime.utcnow().isoformat()}Z")
    totals = run(apply=args.apply, organization_id=args.organization)
    for note in totals.notes:
        print("  " + note)
    print("-" * 60)
    print(f"inspected={totals.inspected} proposed={totals.proposed} "
          f"created={totals.created} skipped={totals.skipped} "
          f"conflicted={totals.conflicted}")
    if not args.apply:
        print("DRY RUN complete — re-run with --apply to write these changes.")
    return 1 if totals.conflicted else 0


if __name__ == "__main__":
    sys.exit(main())
