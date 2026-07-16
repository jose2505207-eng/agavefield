"""Increment ⑤: carbon reporting from stored snapshots (planned vs actual,
breakdowns, per-hectare, missing-data).

Phase 1 (tenancy): rows are seeded directly with an ``organization_id`` and the
endpoints are called as an authenticated org member — the report service only
ever reads STORED carbon values, so direct rows exercise exactly the same
aggregation paths as API-submitted ones.
"""
from __future__ import annotations

from datetime import datetime

from app.models.operations import (
    Activity,
    ExecutionRecord,
    Product,
    WorkOrder,
    WorkOrderItem,
)

_CODE_SEQ = iter(range(1, 10_000))


def _seed(db, org_id, *, planned=280.0, actual=400.0, surface=3.0, lot_id=1,
          with_product=True, carbon_status="calculated"):
    """One work order + item + execution with stored carbon snapshots.

    Defaults mirror the legacy API-driven fixture: planned 100*2 + 2*40 = 280,
    actual 100*3 + 2*50 = 400 over 3 ha."""
    activity = Activity(activity_name="Fertilization", organization_id=org_id,
                        carbon_factor_value=100.0, carbon_factor_unit="kgCO2e_per_ha")
    db.add(activity)
    product = None
    if with_product:
        product = Product(product_name="Urea", organization_id=org_id,
                          carbon_factor_value=2.0,
                          carbon_factor_unit="kgCO2e_per_kg_product")
        db.add(product)
    db.flush()
    wo = WorkOrder(work_order_code=f"WO-CR-{next(_CODE_SEQ)}", title="WO",
                   status="submitted", organization_id=org_id, lot_id=lot_id,
                   assigned_to_email="w@x.com")
    db.add(wo)
    db.flush()
    item = WorkOrderItem(work_order_id=wo.id, activity_id=activity.id,
                         product_id=product.id if product else None,
                         organization_id=org_id, required_photo_count=0,
                         planned_surface_area_value=2.0,
                         planned_surface_area_unit="ha",
                         planned_carbon_kgco2e=planned)
    db.add(item)
    db.flush()
    er = ExecutionRecord(work_order_id=wo.id, work_order_item_id=item.id,
                         activity_id=activity.id,
                         product_id=product.id if product else None,
                         organization_id=org_id,
                         actual_surface_area_value=surface,
                         actual_surface_area_unit="ha",
                         actual_carbon_kgco2e=actual,
                         carbon_calculation_status=carbon_status,
                         compliance_status="pending_review",
                         submitted_at=datetime.utcnow())
    db.add(er)
    db.commit()
    return wo


def test_carbon_summary_planned_vs_actual(db, client, org_a):
    _seed(db, org_a.org_id)  # planned 280 ; actual 400 over 3 ha
    s = client.get("/api/carbon/summary", headers=org_a.headers).json()
    assert s["total_planned_kgco2e"] == 280.0
    assert s["total_actual_kgco2e"] == 400.0
    assert s["planned_vs_actual_kgco2e"] == 120.0
    assert s["kgco2e_per_hectare"] == round(400.0 / 3.0, 4)  # actual 400 over 3 ha
    assert s["records_missing_carbon_data"] == 0


def test_carbon_breakdowns(db, client, org_a):
    _seed(db, org_a.org_id, lot_id=1)
    assert client.get("/api/carbon/by-activity", headers=org_a.headers).json()[0]["kgco2e"] == 400.0
    assert client.get("/api/carbon/by-product", headers=org_a.headers).json()[0]["kgco2e"] == 400.0
    lot = client.get("/api/carbon/by-lot", headers=org_a.headers).json()
    assert lot[0]["lot_id"] == 1 and lot[0]["kgco2e"] == 400.0


def test_missing_carbon_data_flagged(db, client, org_a):
    # No factors at all → no stored carbon, status flags missing data.
    _seed(db, org_a.org_id, planned=None, actual=None, with_product=False,
          carbon_status="no_factor")
    s = client.get("/api/carbon/summary", headers=org_a.headers).json()
    assert s["records_missing_carbon_data"] >= 1
    assert len(client.get("/api/carbon/missing-data", headers=org_a.headers).json()) >= 1


def test_carbon_endpoints_require_auth(db, client):
    assert client.get("/api/carbon/summary").status_code == 401
