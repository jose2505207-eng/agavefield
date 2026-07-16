"""Work-order creation (carbon snapshot) + secure email send."""
from __future__ import annotations

import pytest

from app.models.operations import WorkOrder
from app.services import audit_service, catalog_service, work_order_service


@pytest.fixture
def org(org_a):
    return org_a


def _activity(db, org, **kw):
    data = {"activity_name": "Fertilize", "carbon_factor_value": 100.0,
            "carbon_factor_unit": "kgCO2e_per_ha"}
    data.update(kw)
    a = catalog_service.create_activity(db, data, organization_id=org.org_id)
    db.flush()
    return a


def _product(db, org, **kw):
    data = {"product_name": "Urea", "carbon_factor_value": 2.0,
            "carbon_factor_unit": "kgCO2e_per_kg_product"}
    data.update(kw)
    p = catalog_service.create_product(db, data, organization_id=org.org_id)
    db.flush()
    return p


def test_create_work_order_snapshots_and_computes_carbon(db, org):
    a = _activity(db, org)
    p = _product(db, org)
    wo = work_order_service.create_work_order(
        db,
        {"title": "Fertilize Lot A", "field_id": 1, "lot_id": 1},
        [{"activity_id": a.id, "product_id": p.id,
          "planned_surface_area_value": 2.0, "planned_surface_area_unit": "ha",
          "planned_total_product_value": 50.0, "planned_total_product_unit": "kg"}],
        actor="agronomist",
        organization_id=org.org_id,
    )
    db.commit()
    items = work_order_service.get_items(db, wo.id, organization_id=org.org_id)
    assert len(items) == 1
    # activity 100*2ha = 200; product 2*50kg = 100; total 300
    assert items[0].planned_carbon_kgco2e == 300.0
    assert items[0].carbon_factor_snapshot["carbon_status"] == "calculated"
    assert wo.work_order_code.startswith("WO-")
    assert wo.organization_id == org.org_id  # creation lands in the caller's org
    assert [l.action for l in audit_service.history(db, "work_order", wo.id,
                                                    organization_id=org.org_id)] == ["create"]


def test_work_order_code_is_unique(db, org):
    a = _activity(db, org)
    w1 = work_order_service.create_work_order(db, {"title": "A"}, [{"activity_id": a.id}],
                                              organization_id=org.org_id)
    w2 = work_order_service.create_work_order(db, {"title": "B"}, [{"activity_id": a.id}],
                                              organization_id=org.org_id)
    db.commit()
    assert w1.work_order_code != w2.work_order_code


def test_carbon_snapshot_immutable_when_catalog_changes(db, org):
    a = _activity(db, org)
    wo = work_order_service.create_work_order(
        db, {"title": "X"},
        [{"activity_id": a.id, "planned_surface_area_value": 1.0, "planned_surface_area_unit": "ha"}],
        organization_id=org.org_id,
    )
    db.commit()
    original = work_order_service.get_items(db, wo.id, organization_id=org.org_id)[0].planned_carbon_kgco2e
    assert original == 100.0
    # Change the catalog factor afterwards.
    catalog_service.update_activity(db, a.id, {"carbon_factor_value": 999.0},
                                    organization_id=org.org_id)
    db.commit()
    # Existing work-order item carbon is unchanged (locked snapshot).
    assert work_order_service.get_items(db, wo.id, organization_id=org.org_id)[0].planned_carbon_kgco2e == 100.0


def test_send_work_order_hashes_token_and_marks_sent(db, org):
    a = _activity(db, org)
    wo = work_order_service.create_work_order(
        db, {"title": "Send me", "assigned_to_email": "worker@example.com"},
        [{"activity_id": a.id}],
        organization_id=org.org_id,
    )
    db.commit()
    result = work_order_service.send_work_order(db, wo.id, actor="agronomist",
                                                organization_id=org.org_id)
    db.commit()
    assert result["delivered"] is True and result["recipient"] == "worker@example.com"
    refreshed = db.get(WorkOrder, wo.id)
    assert refreshed.status == "sent" and refreshed.sent_at is not None
    # Only the hash is stored, never the raw token.
    assert refreshed.secure_access_token_hash and refreshed.secure_access_token_hash != result["token"]
    # The raw token resolves back to the work order (used by the mobile page later).
    assert work_order_service.find_by_token(db, result["token"]).id == wo.id
    assert work_order_service.find_by_token(db, "wrong-token") is None
    assert "send_email" in [l.action for l in audit_service.history(db, "work_order", wo.id,
                                                                    organization_id=org.org_id)]


def test_send_without_recipient_returns_error(db, org):
    a = _activity(db, org)
    wo = work_order_service.create_work_order(db, {"title": "No email"}, [{"activity_id": a.id}],
                                              organization_id=org.org_id)
    db.commit()
    assert work_order_service.send_work_order(db, wo.id, organization_id=org.org_id) == {"error": "no_recipient"}


def test_generate_link_mints_shareable_token_without_email(db, org):
    a = _activity(db, org)
    # No assignee email needed — the link is for manual sharing (WhatsApp/QR).
    wo = work_order_service.create_work_order(db, {"title": "Share me"}, [{"activity_id": a.id}],
                                              organization_id=org.org_id)
    db.commit()
    result = work_order_service.generate_link(db, wo.id, actor="agronomist",
                                              organization_id=org.org_id)
    db.commit()
    assert "/work-orders/complete/" in result["link"]
    assert result["link"].endswith(result["token"])
    refreshed = db.get(WorkOrder, wo.id)
    # Only the hash is persisted; status advances out of draft.
    assert refreshed.status == "sent" and refreshed.secure_access_token_hash
    assert refreshed.secure_access_token_hash != result["token"]
    # The token resolves to the work order (used by the mobile completion page).
    assert work_order_service.find_by_token(db, result["token"]).id == wo.id
    assert "generate_link" in [l.action for l in audit_service.history(db, "work_order", wo.id,
                                                                       organization_id=org.org_id)]


def test_generate_link_rotates_token(db, org):
    a = _activity(db, org)
    wo = work_order_service.create_work_order(db, {"title": "Rotate"}, [{"activity_id": a.id}],
                                              organization_id=org.org_id)
    db.commit()
    first = work_order_service.generate_link(db, wo.id, organization_id=org.org_id)
    db.commit()
    second = work_order_service.generate_link(db, wo.id, organization_id=org.org_id)
    db.commit()
    # Re-generating rotates the token: the old link stops working.
    assert work_order_service.find_by_token(db, first["token"]) is None
    assert work_order_service.find_by_token(db, second["token"]).id == wo.id


def test_cancel_work_order_sets_status_and_kills_link(db, org):
    a = _activity(db, org)
    wo = work_order_service.create_work_order(db, {"title": "Cancel me"}, [{"activity_id": a.id}],
                                              organization_id=org.org_id)
    db.commit()
    minted = work_order_service.generate_link(db, wo.id, organization_id=org.org_id)
    db.commit()
    # Live link resolves before cancellation.
    assert work_order_service.find_by_token(db, minted["token"]).id == wo.id
    result = work_order_service.cancel_work_order(db, wo.id, actor="admin",
                                                  organization_id=org.org_id)
    db.commit()
    assert result["status"] == "cancelled"
    refreshed = db.get(WorkOrder, wo.id)
    assert refreshed.status == "cancelled"
    # Outstanding completion link is invalidated so a worker can't submit.
    assert work_order_service.find_by_token(db, minted["token"]) is None
    assert "cancel" in [l.action for l in audit_service.history(db, "work_order", wo.id,
                                                                organization_id=org.org_id)]


def test_cannot_cancel_terminal_work_order(db, org):
    a = _activity(db, org)
    wo = work_order_service.create_work_order(db, {"title": "Done"}, [{"activity_id": a.id}],
                                              organization_id=org.org_id)
    wo.status = "completed"
    db.commit()
    result = work_order_service.cancel_work_order(db, wo.id, organization_id=org.org_id)
    assert result == {"error": "not_cancellable", "status": "completed"}
    assert db.get(WorkOrder, wo.id).status == "completed"


def _assignee(db, org, name, email):
    a = catalog_service.create_assignee(db, {"full_name": name, "email": email},
                                        organization_id=org.org_id)
    db.flush()
    return a


def test_work_order_multiple_assignees_and_send(db, org):
    a = _activity(db, org)
    w1 = _assignee(db, org, "Worker One", "one@ranch.mx")
    w2 = _assignee(db, org, "Worker Two", "two@ranch.mx")
    wo = work_order_service.create_work_order(
        db, {"title": "Team job", "assignee_ids": [w1.id, w2.id]},
        [{"activity_id": a.id}],
        organization_id=org.org_id,
    )
    db.commit()
    recips = work_order_service.get_assignees(db, wo.id, organization_id=org.org_id)
    assert {r["email"] for r in recips} == {"one@ranch.mx", "two@ranch.mx"}
    # Legacy single column mirrors the first assignee for backward compatibility.
    assert wo.assigned_to_email == "one@ranch.mx"
    # Send emails every recipient and reports per-recipient delivery.
    result = work_order_service.send_work_order(db, wo.id, organization_id=org.org_id)
    db.commit()
    assert {r["email"] for r in result["recipients"]} == {"one@ranch.mx", "two@ranch.mx"}
    assert "link" in result and result["all_delivered"] is True


def test_update_work_order_replaces_assignees(db, org):
    a = _activity(db, org)
    w1 = _assignee(db, org, "One", "one@ranch.mx")
    w2 = _assignee(db, org, "Two", "two@ranch.mx")
    wo = work_order_service.create_work_order(
        db, {"title": "Reassign", "assignee_ids": [w1.id]}, [{"activity_id": a.id}],
        organization_id=org.org_id)
    db.commit()
    work_order_service.update_work_order(db, wo.id, {"assignee_ids": [w2.id]},
                                         organization_id=org.org_id)
    db.commit()
    recips = work_order_service.get_assignees(db, wo.id, organization_id=org.org_id)
    assert [r["email"] for r in recips] == ["two@ranch.mx"]
    assert db.get(WorkOrder, wo.id).assigned_to_email == "two@ranch.mx"
