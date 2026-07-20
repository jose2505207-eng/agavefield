"""Legacy crop-context backfill: dry-run by default, idempotent with --apply."""
from __future__ import annotations

from sqlalchemy import select

from app.models.crops import CropDefinition, CropVariety, Planting
from scripts import backfill_crop_context as backfill
from tests.conftest import make_tenant


def _lot(db, org_id, code, crop_type="agave_azul"):
    from app.models.database import Farm, Lot

    farm = Farm(name="Rancho", organization_id=org_id)
    db.add(farm)
    db.flush()
    lot = Lot(farm_id=farm.id, lot_code=code, crop_type=crop_type, organization_id=org_id)
    db.add(lot)
    db.commit()
    return lot.id


def test_dry_run_writes_nothing(db):
    t = make_tenant(db, name="Org", username="bf_admin")
    _lot(db, t.org_id, "L1", "agave_azul")

    totals = backfill.run(apply=False)
    assert totals.inspected == 1
    assert totals.proposed == 1
    assert totals.created == 0  # dry run creates nothing
    # DB is untouched.
    assert db.scalar(select(CropDefinition)) is None
    assert db.scalar(select(Planting)) is None


def test_apply_creates_crop_variety_and_planting(db):
    t = make_tenant(db, name="Org", username="bf_admin2")
    lot_id = _lot(db, t.org_id, "L1", "agave_azul")

    totals = backfill.run(apply=True)
    assert totals.created == 1
    db.expire_all()
    crop = db.execute(select(CropDefinition).where(CropDefinition.code == "agave")).scalars().one()
    assert crop.scientific_name == "Agave tequilana"
    variety = db.execute(select(CropVariety).where(CropVariety.code == "azul")).scalars().one()
    assert variety.crop_id == crop.id
    planting = db.execute(select(Planting).where(Planting.lot_id == lot_id)).scalars().one()
    assert planting.crop_id == crop.id and planting.variety_id == variety.id
    assert planting.planting_code == f"PL-LEGACY-LOT-{lot_id}"

    # Lot.crop_type is never altered.
    from app.models.database import Lot

    assert db.get(Lot, lot_id).crop_type == "agave_azul"


def test_apply_is_idempotent(db):
    t = make_tenant(db, name="Org", username="bf_admin3")
    _lot(db, t.org_id, "L1", "agave_azul")

    first = backfill.run(apply=True)
    assert first.created == 1
    second = backfill.run(apply=True)
    assert second.created == 0  # no duplicates on re-run
    assert second.skipped == 1
    db.expire_all()
    assert len(db.execute(select(Planting)).scalars().all()) == 1
    assert len(db.execute(select(CropDefinition)).scalars().all()) == 1


def test_unknown_crop_type_no_invented_scientific_name(db):
    t = make_tenant(db, name="Org", username="bf_admin4")
    _lot(db, t.org_id, "L1", "maize")

    totals = backfill.run(apply=True)
    assert totals.created == 1
    db.expire_all()
    crop = db.execute(select(CropDefinition).where(CropDefinition.code == "maize")).scalars().one()
    assert crop.scientific_name is None  # never guessed for unknown crops
    # No variety invented for an unknown crop.
    assert db.execute(select(CropVariety).where(CropVariety.crop_id == crop.id)).scalars().first() is None


def test_blank_crop_type_skipped(db):
    t = make_tenant(db, name="Org", username="bf_admin5")
    _lot(db, t.org_id, "L1", "")

    totals = backfill.run(apply=True)
    assert totals.skipped == 1
    assert totals.created == 0
