"""Phase 1 tenancy: cross-entity aggregates are hard-isolated per organization.

Carbon report, audit history, and system-status counts must compute over ONLY
the caller's organization — a member of org A gets identical numbers whether
org B holds zero rows or hundreds.
"""
from __future__ import annotations

from datetime import datetime

from app.models.operations import Activity, ExecutionRecord, Product, WorkOrder
from app.services import audit_service

_SEQ = iter(range(1, 100_000))


def _wo_with_execution(db, org_id, *, carbon, surface=None, lot_id=None):
    wo = WorkOrder(work_order_code=f"WO-T-{next(_SEQ)}", title="T", status="submitted",
                   organization_id=org_id, lot_id=lot_id, assigned_to_email="w@x.com")
    db.add(wo)
    db.flush()
    er = ExecutionRecord(
        work_order_id=wo.id,
        work_order_item_id=1,  # FK not enforced on SQLite
        organization_id=org_id,
        actual_carbon_kgco2e=carbon,
        actual_surface_area_value=surface,
        actual_surface_area_unit="ha" if surface is not None else None,
        carbon_calculation_status="calculated",
        compliance_status="pending_review",
        submitted_at=datetime.utcnow(),
    )
    db.add(er)
    db.commit()
    return wo


# --------------------------------------------------------------------------- #
# (a) aggregate isolation — org B's volume never moves org A's numbers
# --------------------------------------------------------------------------- #
def test_carbon_summary_identical_regardless_of_other_org_volume(db, client, org_a, org_b):
    _wo_with_execution(db, org_a.org_id, carbon=100.0, surface=2.0)

    before = client.get("/api/carbon/summary", headers=org_a.headers).json()
    assert before["total_actual_kgco2e"] == 100.0

    # Flood org B with rows; org A's aggregate must not move by a single gram.
    for _ in range(25):
        _wo_with_execution(db, org_b.org_id, carbon=999.0, surface=50.0)

    after = client.get("/api/carbon/summary", headers=org_a.headers).json()
    assert after == before

    # And org B sees only its own total.
    b = client.get("/api/carbon/summary", headers=org_b.headers).json()
    assert b["total_actual_kgco2e"] == 999.0 * 25


def test_carbon_breakdowns_are_org_isolated(db, client, org_a, org_b):
    act_b = Activity(activity_name="B-only spraying", organization_id=org_b.org_id)
    prod_b = Product(product_name="B-only urea", organization_id=org_b.org_id)
    db.add_all([act_b, prod_b])
    db.flush()
    wo_b = _wo_with_execution(db, org_b.org_id, carbon=500.0, lot_id=77)
    er_b = db.query(ExecutionRecord).filter_by(work_order_id=wo_b.id).one()
    er_b.activity_id = act_b.id
    er_b.product_id = prod_b.id
    db.commit()

    _wo_with_execution(db, org_a.org_id, carbon=10.0, lot_id=1)

    by_lot = client.get("/api/carbon/by-lot", headers=org_a.headers).json()
    assert {r["lot_id"] for r in by_lot} == {1}
    by_act = client.get("/api/carbon/by-activity", headers=org_a.headers).json()
    assert all(r["activity_name"] != "B-only spraying" for r in by_act)
    by_prod = client.get("/api/carbon/by-product", headers=org_a.headers).json()
    assert all(r["product_name"] != "B-only urea" for r in by_prod)


def test_system_status_counts_are_org_isolated(db, client, org_a, org_b):
    db.add_all([
        Product(product_name="A prod", organization_id=org_a.org_id),
        Activity(activity_name="A act", organization_id=org_a.org_id),
    ])
    db.commit()
    _wo_with_execution(db, org_a.org_id, carbon=1.0)

    before = client.get("/api/system/status", headers=org_a.headers).json()["counts"]
    assert before["work_orders"] == 1 and before["executions"] == 1
    assert before["products"] == 1 and before["activities"] == 1

    for _ in range(10):
        _wo_with_execution(db, org_b.org_id, carbon=1.0)
    db.add_all([
        Product(product_name="B prod", organization_id=org_b.org_id),
        Activity(activity_name="B act", organization_id=org_b.org_id),
    ])
    db.commit()

    after = client.get("/api/system/status", headers=org_a.headers).json()["counts"]
    assert after == before


# --------------------------------------------------------------------------- #
# (b) cross-org detail-by-id — audit history of another org's entity is empty,
#     indistinguishable from a nonexistent entity
# --------------------------------------------------------------------------- #
def test_audit_history_cross_org_entity_is_empty(db, client, org_a, org_b):
    wo_b = _wo_with_execution(db, org_b.org_id, carbon=5.0)
    audit_service.log(db, entity_type="work_order", entity_id=wo_b.id, action="create",
                      organization_id=org_b.org_id, changed_by=org_b.username,
                      changed_by_user_id=org_b.user_id)
    db.commit()

    # Owner org sees the trail; the other org sees nothing.
    own = client.get(f"/api/audit/work_order/{wo_b.id}", headers=org_b.headers).json()
    assert len(own) == 1 and own[0]["changed_by"] == org_b.username
    cross = client.get(f"/api/audit/work_order/{wo_b.id}", headers=org_a.headers).json()
    assert cross == []


# --------------------------------------------------------------------------- #
# (c) no mutations exist on aggregate endpoints; auth is still mandatory
# --------------------------------------------------------------------------- #
def test_aggregates_reject_unauthenticated(db, client):
    for path in ("/api/carbon/summary", "/api/carbon/by-lot",
                 "/api/system/status", "/api/audit/work_order/1"):
        assert client.get(path).status_code == 401, path


# --------------------------------------------------------------------------- #
# (d) machine callers are pinned to the org they present — not global
# --------------------------------------------------------------------------- #
def test_machine_caller_is_org_pinned(db, client, org_a, org_b, machine_key):
    _wo_with_execution(db, org_a.org_id, carbon=100.0)
    _wo_with_execution(db, org_b.org_id, carbon=500.0)
    headers = {"X-API-Key": machine_key, "X-Organization-Id": str(org_a.org_id)}
    s = client.get("/api/carbon/summary", headers=headers).json()
    assert s["total_actual_kgco2e"] == 100.0
    counts = client.get("/api/system/status", headers=headers).json()["counts"]
    assert counts["work_orders"] == 1 and counts["executions"] == 1
