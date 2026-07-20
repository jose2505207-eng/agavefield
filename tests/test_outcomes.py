"""Field Outcomes & Learning: spec definition, auto follow-up on approval,
measurement recording + comparison, overdue detection, tenant isolation."""
from __future__ import annotations

from datetime import datetime, timedelta

from app.services import outcome_service


def _activity(db, org_id):
    from app.models.operations import Activity

    act = Activity(activity_name="Irrigation", activity_category="water",
                   organization_id=org_id, requires_photo_evidence=False,
                   default_required_photo_count=0, requires_geolocation=False,
                   requires_weather_snapshot=False)
    db.add(act)
    db.commit()
    return act.id


def _create_wo(client, headers, act_id, *, outcome=None):
    body = {"title": "Irrigation WO",
            "items": [{"activity_id": act_id, "required_photo_count": 0}]}
    if outcome is not None:
        body["outcome"] = outcome
    return client.post("/api/work-orders", json=body, headers=headers)


# --------------------------------------------------------------------------- #
# Comparison logic (pure)
# --------------------------------------------------------------------------- #
def test_evaluate_within_range_is_met():
    delta, result = outcome_service.evaluate(30.0, baseline=20.0,
                                             acceptable_min=25.0, acceptable_max=40.0)
    assert delta == 10.0 and result == "met"


def test_evaluate_outside_range_is_not_met():
    _, result = outcome_service.evaluate(10.0, baseline=20.0,
                                         acceptable_min=25.0, acceptable_max=None)
    assert result == "not_met"


def test_evaluate_no_range_is_inconclusive():
    delta, result = outcome_service.evaluate(30.0, baseline=None,
                                             acceptable_min=None, acceptable_max=None)
    assert delta is None and result == "inconclusive"


# --------------------------------------------------------------------------- #
# Spec on a work order
# --------------------------------------------------------------------------- #
def test_create_work_order_with_inline_outcome_spec(client, db, org_a):
    act = _activity(db, org_a.org_id)
    r = _create_wo(client, org_a.headers, act, outcome={
        "metric": "soil_moisture", "unit": "%", "baseline_value": 18.0,
        "expected_value": 30.0, "acceptable_min": 25.0, "acceptable_max": 40.0,
        "measurement_method": "TDR probe 20cm",
        "follow_up_date": (datetime.utcnow() + timedelta(days=7)).isoformat(),
        "responsible_person": "Agronomist",
    })
    assert r.status_code == 201, r.text
    wo_id = r.json()["id"]
    spec = client.get(f"/api/work-orders/{wo_id}/outcome-spec", headers=org_a.headers)
    assert spec.status_code == 200
    assert spec.json()["metric"] == "soil_moisture"
    assert spec.json()["baseline_value"] == 18.0


def test_spec_crud_and_duplicate_rejected(client, db, org_a):
    act = _activity(db, org_a.org_id)
    wo_id = _create_wo(client, org_a.headers, act).json()["id"]
    r = client.post(f"/api/work-orders/{wo_id}/outcome-spec",
                    json={"metric": "infiltration_rate", "unit": "mm/h", "baseline_value": 5.0},
                    headers=org_a.headers)
    assert r.status_code == 201
    dup = client.post(f"/api/work-orders/{wo_id}/outcome-spec",
                      json={"metric": "x"}, headers=org_a.headers)
    assert dup.status_code == 400
    upd = client.patch(f"/api/work-orders/{wo_id}/outcome-spec",
                       json={"acceptable_min": 8.0}, headers=org_a.headers)
    assert upd.status_code == 200 and upd.json()["acceptable_min"] == 8.0


def test_invalid_range_rejected(client, db, org_a):
    act = _activity(db, org_a.org_id)
    wo_id = _create_wo(client, org_a.headers, act).json()["id"]
    r = client.post(f"/api/work-orders/{wo_id}/outcome-spec",
                    json={"metric": "m", "acceptable_min": 40, "acceptable_max": 10},
                    headers=org_a.headers)
    assert r.status_code == 400
    assert "greater than" in r.json()["detail"]


def test_spec_on_missing_work_order_404(client, org_a):
    r = client.post("/api/work-orders/999999/outcome-spec",
                    json={"metric": "m"}, headers=org_a.headers)
    assert r.status_code == 404


# --------------------------------------------------------------------------- #
# The learning loop: approve -> auto follow-up -> record -> compare
# --------------------------------------------------------------------------- #
def _submit_and_get_execution(client, db, org_a, wo_id):
    """Drive a WO through link -> worker submit so an execution exists to approve."""
    from app.services import work_order_service

    link = work_order_service.generate_link(db, wo_id, organization_id=org_a.org_id)
    db.commit()
    token = link["token"]
    item_id = work_order_service.get_items(db, wo_id, organization_id=org_a.org_id)[0].id
    r = client.post(f"/api/work-orders/complete/{token}/submit", json={
        "submitted_by_name": "Crew",
        "items": [{"work_order_item_id": item_id, "manual_note": "done",
                   "evidence_photo_ids": []}],
    })
    assert r.status_code == 200, r.text
    return r.json()["executions"][0]["execution_record_id"]


def test_approval_auto_creates_followup_then_record(client, db, org_a):
    act = _activity(db, org_a.org_id)
    wo_id = _create_wo(client, org_a.headers, act, outcome={
        "metric": "soil_moisture", "unit": "%", "baseline_value": 18.0,
        "acceptable_min": 25.0, "acceptable_max": 40.0,
    }).json()["id"]
    er_id = _submit_and_get_execution(client, db, org_a, wo_id)

    # Before approval: no observation.
    assert client.get(f"/api/outcomes?work_order_id={wo_id}", headers=org_a.headers).json() == []

    # Approve -> follow-up observation auto-created.
    appr = client.post(f"/api/review/{er_id}/approve", json={"reviewer_name": "Agr"},
                       headers=org_a.headers)
    assert appr.status_code == 200, appr.text
    obs_list = client.get(f"/api/outcomes?work_order_id={wo_id}", headers=org_a.headers).json()
    assert len(obs_list) == 1
    obs = obs_list[0]
    assert obs["status"] == "scheduled"
    assert obs["baseline_value"] == 18.0  # snapshotted from spec
    obs_id = obs["id"]

    # Record the measured result -> compared to baseline + range.
    rec = client.post(f"/api/outcomes/{obs_id}/record",
                      json={"measured_value": 32.0, "recorded_by": "Agr"},
                      headers=org_a.headers)
    assert rec.status_code == 200, rec.text
    body = rec.json()
    assert body["status"] == "recorded"
    assert body["measured_value"] == 32.0
    assert body["delta_vs_baseline"] == 14.0
    assert body["result"] == "met"


def test_measured_outside_threshold_is_not_met(client, db, org_a):
    act = _activity(db, org_a.org_id)
    wo_id = _create_wo(client, org_a.headers, act, outcome={
        "metric": "pest_incidence", "unit": "%", "baseline_value": 40.0,
        "acceptable_max": 10.0,
    }).json()["id"]
    er_id = _submit_and_get_execution(client, db, org_a, wo_id)
    client.post(f"/api/review/{er_id}/approve", json={}, headers=org_a.headers)
    obs_id = client.get(f"/api/outcomes?work_order_id={wo_id}", headers=org_a.headers).json()[0]["id"]
    rec = client.post(f"/api/outcomes/{obs_id}/record", json={"measured_value": 25.0},
                      headers=org_a.headers)
    assert rec.json()["result"] == "not_met"
    assert rec.json()["delta_vs_baseline"] == -15.0


def test_approval_without_spec_creates_no_observation(client, db, org_a):
    act = _activity(db, org_a.org_id)
    wo_id = _create_wo(client, org_a.headers, act).json()["id"]  # no outcome
    er_id = _submit_and_get_execution(client, db, org_a, wo_id)
    appr = client.post(f"/api/review/{er_id}/approve", json={}, headers=org_a.headers)
    assert appr.status_code == 200
    assert client.get(f"/api/outcomes?work_order_id={wo_id}", headers=org_a.headers).json() == []


def test_approval_is_idempotent_for_outcomes(client, db, org_a):
    """Re-approving (or approving multiple executions) yields ONE observation."""
    act = _activity(db, org_a.org_id)
    wo_id = _create_wo(client, org_a.headers, act, outcome={"metric": "m"}).json()["id"]
    er_id = _submit_and_get_execution(client, db, org_a, wo_id)
    client.post(f"/api/review/{er_id}/approve", json={}, headers=org_a.headers)
    client.post(f"/api/review/{er_id}/approve", json={}, headers=org_a.headers)
    obs = client.get(f"/api/outcomes?work_order_id={wo_id}", headers=org_a.headers).json()
    assert len(obs) == 1


def test_overdue_detection(client, db, org_a):
    from app.models.outcomes import OutcomeObservation, WorkOrderOutcomeSpec

    act = _activity(db, org_a.org_id)
    wo_id = _create_wo(client, org_a.headers, act, outcome={"metric": "m"}).json()["id"]
    spec = db.query(WorkOrderOutcomeSpec).filter_by(work_order_id=wo_id).one()
    # Directly schedule an observation due in the past.
    obs = OutcomeObservation(outcome_spec_id=spec.id, work_order_id=wo_id,
                             organization_id=org_a.org_id, status="scheduled", metric="m",
                             due_date=datetime.utcnow() - timedelta(days=1))
    db.add(obs)
    db.commit()
    overdue = client.get("/api/outcomes/overdue", headers=org_a.headers).json()
    assert len(overdue) == 1 and overdue[0]["is_overdue"] is True
    # Once recorded, it's no longer overdue.
    client.post(f"/api/outcomes/{obs.id}/record", json={"measured_value": 1.0},
                headers=org_a.headers)
    assert client.get("/api/outcomes/overdue", headers=org_a.headers).json() == []


def test_outcome_tenant_isolation(client, db, org_a, org_b):
    act = _activity(db, org_a.org_id)
    wo_id = _create_wo(client, org_a.headers, act, outcome={"metric": "m"}).json()["id"]
    er_id = _submit_and_get_execution(client, db, org_a, wo_id)
    client.post(f"/api/review/{er_id}/approve", json={}, headers=org_a.headers)
    obs_id = client.get(f"/api/outcomes?work_order_id={wo_id}", headers=org_a.headers).json()[0]["id"]
    # Org B sees nothing and cannot fetch or record org A's outcome.
    assert client.get("/api/outcomes", headers=org_b.headers).json() == []
    assert client.get(f"/api/outcomes/{obs_id}", headers=org_b.headers).status_code == 404
    assert client.post(f"/api/outcomes/{obs_id}/record", json={"measured_value": 1.0},
                       headers=org_b.headers).status_code == 404
