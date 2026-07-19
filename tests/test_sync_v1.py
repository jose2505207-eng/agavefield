"""Offline device sync: pull, push, exactly-once mutations, partial success,
conflicts, and the full offline vertical slice (intervention -> offline field
execution -> sync -> completion event correlation)."""
from __future__ import annotations

import pytest

from app.models.integration import EventOutbox, SyncMutation
from app.models.operations import ExecutionRecord, WorkOrder
from app.services import module_auth, work_order_service

DEVICE = "device-abc-123"

EXT_ORG = "aaaaaaaa-0000-0000-0000-000000000001"
EXT_FIELD = "aaaaaaaa-0000-0000-0000-000000000002"
EXT_WORKFLOW = "aaaaaaaa-0000-0000-0000-000000000003"
SECRET = "test-open-roots-secret"


@pytest.fixture
def module_enabled(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "open_roots_client_secret", SECRET)
    return SECRET


def _mk_activity(db, org_id):
    from app.models.operations import Activity

    act = Activity(activity_name="Swale digging", activity_category="earthworks",
                   organization_id=org_id, requires_photo_evidence=False,
                   default_required_photo_count=0, requires_geolocation=False,
                   requires_weather_snapshot=False)
    db.add(act)
    db.flush()
    return act


def _wo_with_link(db, org_id, *, with_item: bool = True):
    items = []
    if with_item:
        act = _mk_activity(db, org_id)
        items = [{"activity_id": act.id, "required_photo_count": 0,
                  "requires_geolocation": False, "requires_weather_snapshot": False,
                  "requires_manual_note": False}]
    wo = work_order_service.create_work_order(
        db, {"title": "Offline slice"}, items, actor="admin", organization_id=org_id)
    link = work_order_service.generate_link(db, wo.id, organization_id=org_id)
    db.commit()
    return wo, link["token"]


def _mutation(mid, token, op, payload=None, base_version=None):
    return {"mutation_id": mid, "token": token, "operation": op,
            "payload": payload or {}, "base_version": base_version}


def test_pull_returns_snapshot_and_flags_bad_tokens(client, db, org_a):
    wo, token = _wo_with_link(db, org_a.org_id)
    r = client.post("/sync/v1/pull", json={"device_id": DEVICE,
                                           "tokens": [token, "bogus-token-xyz"]})
    assert r.status_code == 200
    body = r.json()
    assert len(body["work_orders"]) == 1
    snap = body["work_orders"][0]
    assert snap["work_order_id"] == wo.id
    assert snap["status"] == "sent"
    assert snap["sync_version"] >= 2  # bumped by draft->sent
    assert len(snap["items"]) == 1
    assert body["errors"][0]["error"] == "invalid_or_expired_token"


def test_push_offline_batch_start_observe_complete(client, db, org_a):
    wo, token = _wo_with_link(db, org_a.org_id)
    item_id = work_order_service.get_items(db, wo.id, organization_id=org_a.org_id)[0].id
    mutations = [
        _mutation("m-start-1", token, "work_order.start",
                  {"gps_latitude": 20.88, "gps_longitude": -103.83}),
        _mutation("m-obs-00001", token, "observation.create", {
            "submitted_by_name": "Field crew",
            "gps_latitude": 20.881, "gps_longitude": -103.831, "gps_accuracy": 8.0,
            "items": [{"work_order_item_id": item_id,
                       "manual_note": "Swale dug to spec", "evidence_photo_ids": []}],
        }),
        _mutation("m-done-1", token, "work_order.complete",
                  {"completion_summary": "All tasks done"}),
    ]
    r = client.post("/sync/v1/push", json={"device_id": DEVICE, "mutations": mutations})
    assert r.status_code == 200, r.text
    results = {x["mutation_id"]: x for x in r.json()["results"]}
    assert all(x["status"] == "applied" for x in results.values()), results

    db.expire_all()
    wo = db.get(WorkOrder, wo.id)
    assert wo.status == "completed"
    assert wo.started_at is not None and wo.completed_at is not None
    assert db.query(ExecutionRecord).filter_by(work_order_id=wo.id).count() == 1
    # Transition history captured device + GPS at execution time.
    from app.services import work_order_state

    history = work_order_state.transitions_for(db, wo.id, organization_id=org_a.org_id)
    started = [t for t in history if t.to_status == "in_progress"][0]
    assert started.device_id == DEVICE and started.gps_latitude == pytest.approx(20.88)


def test_duplicate_mutation_returns_original_result(client, db, org_a):
    wo, token = _wo_with_link(db, org_a.org_id, with_item=False)
    m = _mutation("m-dup-00001", token, "work_order.start")
    r1 = client.post("/sync/v1/push", json={"device_id": DEVICE, "mutations": [m]})
    assert r1.json()["results"][0]["status"] == "applied"
    # Replay after connectivity loss: same mutation_id -> no re-apply.
    r2 = client.post("/sync/v1/push", json={"device_id": DEVICE, "mutations": [m]})
    assert r2.json()["results"][0]["status"] == "duplicate"
    db.expire_all()
    assert db.query(SyncMutation).filter_by(mutation_id="m-dup-00001").count() == 1
    from app.services import work_order_state

    history = work_order_state.transitions_for(db, wo.id, organization_id=org_a.org_id)
    assert len([t for t in history if t.to_status == "in_progress"]) == 1


def test_partial_success_one_bad_mutation_does_not_reject_batch(client, db, org_a):
    wo, token = _wo_with_link(db, org_a.org_id, with_item=False)
    mutations = [
        _mutation("m-bad-op", token, "definitely.unsupported"),
        _mutation("m-good-start", token, "work_order.start"),
    ]
    r = client.post("/sync/v1/push", json={"device_id": DEVICE, "mutations": mutations})
    results = {x["mutation_id"]: x for x in r.json()["results"]}
    assert results["m-bad-op"]["status"] == "error"
    assert results["m-good-start"]["status"] == "applied"
    db.expire_all()
    assert db.get(WorkOrder, wo.id).status == "in_progress"


def test_conflict_on_invalid_transition_is_visible_not_destructive(client, db, org_a):
    wo, token = _wo_with_link(db, org_a.org_id, with_item=False)
    client.post("/sync/v1/push", json={"device_id": DEVICE, "mutations": [
        _mutation("m-s1-000001", token, "work_order.start"),
        _mutation("m-c1-000001", token, "work_order.complete"),
    ]})
    # Another device queued a pause offline; the order completed meanwhile.
    r = client.post("/sync/v1/push", json={"device_id": "device-two", "mutations": [
        {"mutation_id": "m-pause-late", "token": token, "operation": "work_order.start",
         "payload": {}, "base_version": 1},
    ]})
    res = r.json()["results"][0]
    # start-after-complete is an invalid transition -> visible conflict carrying
    # the canonical server state; the completed order is never mutated.
    assert res["status"] == "conflict"
    assert res["conflict"]["server_status"] == "completed"
    db.expire_all()
    assert db.get(WorkOrder, wo.id).status == "completed"


def test_expired_token_fails_gracefully(client, db, org_a):
    wo, token = _wo_with_link(db, org_a.org_id, with_item=False)
    work_order_service.cancel_work_order(db, wo.id, organization_id=org_a.org_id)
    db.commit()
    r = client.post("/sync/v1/push", json={"device_id": DEVICE, "mutations": [
        _mutation("m-late-1", token, "observation.create", {"items": []}),
    ]})
    res = r.json()["results"][0]
    assert res["status"] == "error"
    assert res["error"] == "invalid_or_expired_token"


def test_sync_status_reports_device_ledger(client, db, org_a):
    wo, token = _wo_with_link(db, org_a.org_id, with_item=False)
    client.post("/sync/v1/push", json={"device_id": DEVICE, "mutations": [
        _mutation("m-st-000001", token, "work_order.start"),
    ]})
    r = client.get(f"/sync/v1/status?device_id={DEVICE}")
    assert r.status_code == 200
    assert r.json()["mutations"].get("applied", 0) >= 1


# --------------------------------------------------------------------------- #
# The full first vertical slice (Definition of Done items 5-13)
# --------------------------------------------------------------------------- #
def test_vertical_slice_intervention_to_completion_event(client, db, module_enabled):
    headers = {"Authorization":
               f"Bearer {module_auth.mint_service_token(external_org_id=EXT_ORG)}"}
    # 1-2. Open Roots authenticates and maps org/field context.
    ws = client.post("/module/v1/workspaces",
                     json={"external_organization_id": EXT_ORG, "name": "Rancho OR"},
                     headers=headers).json()
    client.post("/module/v1/fields",
                json={"external_field_id": EXT_FIELD,
                      "external_organization_id": EXT_ORG, "name": "North"},
                headers=headers)
    # 3-4. One approved intervention -> one idempotent work order.
    intervention = {
        "source_module": "keyline-studio", "source_resource_type": "recommendation",
        "source_resource_id": "rec-77", "external_workflow_id": EXT_WORKFLOW,
        "external_organization_id": EXT_ORG, "external_field_id": EXT_FIELD,
        "title": "Keyline ripping — paddock 3",
    }
    wo_id = client.post("/module/v1/work-orders", json=intervention,
                        headers=headers).json()["work_order_id"]
    client.post("/module/v1/work-orders", json=intervention, headers=headers)  # replay
    db.expire_all()
    assert db.query(WorkOrder).filter_by(external_workflow_id=EXT_WORKFLOW).count() == 1

    # 5. A field user gets the assignment link (admin side).
    org_id = ws["workspace_id"]
    link = work_order_service.generate_link(db, wo_id, organization_id=org_id)
    db.commit()
    token = link["token"]
    pull = client.post("/sync/v1/pull", json={"device_id": DEVICE, "tokens": [token]}).json()
    assert pull["work_orders"][0]["work_order_id"] == wo_id

    # 6-10. Offline execution queued client-side, then 11-12. reconnect + sync.
    r = client.post("/sync/v1/push", json={"device_id": DEVICE, "mutations": [
        _mutation("slice-start", token, "work_order.start",
                  {"gps_latitude": 20.9, "gps_longitude": -103.8}),
        _mutation("slice-obs", token, "observation.create", {
            "submitted_by_name": "Crew A",
            "gps_latitude": 20.9, "gps_longitude": -103.8, "gps_accuracy": 5.0,
            "items": [],
        }),
        _mutation("slice-done", token, "work_order.complete",
                  {"completion_summary": "Ripping complete"}),
    ]})
    assert all(x["status"] == "applied" for x in r.json()["results"])
    db.expire_all()
    assert db.get(WorkOrder, wo_id).status == "completed"

    # 13-14. Completion event exists, versioned + correlated to the workflow.
    completed = db.query(EventOutbox).filter_by(
        event_type="agave.work_order.completed").all()
    assert len(completed) == 1
    env = completed[0].payload_json
    assert env["event_version"] == "1.0"
    assert env["source"] == "agave-field"
    assert env["organization_id"] == EXT_ORG  # external id, not the local PK
    assert env["data"]["external_workflow_id"] == EXT_WORKFLOW
    assert env["data"]["work_order_id"] == wo_id
