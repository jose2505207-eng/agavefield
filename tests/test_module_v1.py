"""Open Roots module surface: manifest, service tokens, idempotent mapping +
interventions, tenant isolation, webhook dedup."""
from __future__ import annotations

import json

import pytest

from app.models.integration import EventOutbox, ExternalReference
from app.models.operations import Organization, WorkOrder
from app.services import event_outbox_service, module_auth, module_manifest

EXT_ORG = "11111111-1111-1111-1111-111111111111"
EXT_ORG_B = "22222222-2222-2222-2222-222222222222"
EXT_FIELD = "33333333-3333-3333-3333-333333333333"
EXT_WORKFLOW = "44444444-4444-4444-4444-444444444444"

SECRET = "test-open-roots-secret"


@pytest.fixture
def module_enabled(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "open_roots_client_secret", SECRET)
    return SECRET


def _token(external_org_id=EXT_ORG, **kwargs):
    return module_auth.mint_service_token(external_org_id=external_org_id, **kwargs)


def _headers(external_org_id=EXT_ORG, **kwargs):
    return {"Authorization": f"Bearer {_token(external_org_id, **kwargs)}"}


def _intervention(**overrides):
    body = {
        "source_module": "keyline-studio",
        "source_resource_type": "recommendation",
        "source_resource_id": "rec-001",
        "external_workflow_id": EXT_WORKFLOW,
        "external_organization_id": EXT_ORG,
        "external_field_id": EXT_FIELD,
        "title": "Contour swale installation — north slope",
        "description": "Approved keyline intervention",
        "intervention_type": "earthworks",
        "priority": "high",
        "warnings": ["steep section near marker 4"],
    }
    body.update(overrides)
    return body


# --------------------------------------------------------------------------- #
# Manifest + discovery
# --------------------------------------------------------------------------- #
def test_manifest_file_is_valid():
    manifest = module_manifest.load_manifest()
    assert manifest["module_id"] == "agave-field"
    assert module_manifest.validate_manifest(manifest) == []


def test_manifest_validator_catches_problems():
    problems = module_manifest.validate_manifest({"module_id": 42})
    assert any("module_id" in p for p in problems)
    assert any("missing required key" in p for p in problems)


def test_discovery_endpoints_public(client):
    assert client.get("/module/v1/manifest").status_code == 200
    health = client.get("/module/v1/health")
    assert health.status_code == 200 and health.json()["database"] == "ok"
    ready = client.get("/module/v1/readiness")
    assert ready.status_code == 200 and ready.json()["ready"] is True
    caps = client.get("/module/v1/capabilities")
    assert "work-orders" in caps.json()["capabilities"]


# --------------------------------------------------------------------------- #
# Service-token auth
# --------------------------------------------------------------------------- #
def test_module_disabled_without_secret(client):
    r = client.post("/module/v1/workspaces",
                    json={"external_organization_id": EXT_ORG, "name": "X"})
    assert r.status_code == 503


def test_missing_token_401(client, module_enabled):
    r = client.post("/module/v1/workspaces",
                    json={"external_organization_id": EXT_ORG, "name": "X"})
    assert r.status_code == 401


def test_bad_signature_401(client, module_enabled):
    token = module_auth.mint_service_token(external_org_id=EXT_ORG, secret="wrong-secret")
    r = client.post("/module/v1/workspaces",
                    json={"external_organization_id": EXT_ORG, "name": "X"},
                    headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401


def test_expired_token_401(client, module_enabled):
    token = module_auth.mint_service_token(external_org_id=EXT_ORG, ttl_seconds=-10)
    r = client.post("/module/v1/workspaces",
                    json={"external_organization_id": EXT_ORG, "name": "X"},
                    headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401
    assert "expired" in r.json()["detail"].lower()


def test_unknown_issuer_401(client, module_enabled):
    token = module_auth.mint_service_token(external_org_id=EXT_ORG, issuer="someone-else")
    r = client.post("/module/v1/workspaces",
                    json={"external_organization_id": EXT_ORG, "name": "X"},
                    headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401


# --------------------------------------------------------------------------- #
# Idempotent context mapping
# --------------------------------------------------------------------------- #
def test_workspace_mapping_idempotent(client, db, module_enabled):
    r1 = client.post("/module/v1/workspaces",
                     json={"external_organization_id": EXT_ORG, "name": "Rancho Norte"},
                     headers=_headers())
    assert r1.status_code == 201 and r1.json()["created"] is True
    r2 = client.post("/module/v1/workspaces",
                     json={"external_organization_id": EXT_ORG, "name": "Rancho Norte"},
                     headers=_headers())
    assert r2.json()["created"] is False
    assert r2.json()["workspace_id"] == r1.json()["workspace_id"]
    assert db.query(Organization).filter(Organization.name == "Rancho Norte").count() == 1


def test_workspace_token_scope_mismatch_403(client, module_enabled):
    r = client.post("/module/v1/workspaces",
                    json={"external_organization_id": EXT_ORG_B, "name": "X"},
                    headers=_headers(EXT_ORG))
    assert r.status_code == 403


def test_field_mapping_idempotent_and_org_scoped(client, db, module_enabled):
    client.post("/module/v1/workspaces",
                json={"external_organization_id": EXT_ORG, "name": "WS"}, headers=_headers())
    r1 = client.post("/module/v1/fields",
                     json={"external_field_id": EXT_FIELD,
                           "external_organization_id": EXT_ORG, "name": "North slope"},
                     headers=_headers())
    assert r1.status_code == 201 and r1.json()["created"] is True
    r2 = client.post("/module/v1/fields",
                     json={"external_field_id": EXT_FIELD,
                           "external_organization_id": EXT_ORG, "name": "North slope v2"},
                     headers=_headers())
    assert r2.json()["created"] is False
    assert r2.json()["field_id"] == r1.json()["field_id"]
    assert r2.json()["name"] == "North slope v2"  # projection refreshed


def test_unmapped_org_404(client, module_enabled):
    r = client.post("/module/v1/projects",
                    json={"external_project_id": "p1",
                          "external_organization_id": EXT_ORG, "name": "P"},
                    headers=_headers())
    assert r.status_code == 404
    assert "not mapped" in r.json()["detail"]


# --------------------------------------------------------------------------- #
# Approved intervention -> exactly one work order
# --------------------------------------------------------------------------- #
def _bootstrap_workspace(client):
    client.post("/module/v1/workspaces",
                json={"external_organization_id": EXT_ORG, "name": "WS"}, headers=_headers())
    client.post("/module/v1/fields",
                json={"external_field_id": EXT_FIELD,
                      "external_organization_id": EXT_ORG, "name": "North"},
                headers=_headers())


def test_intervention_creates_exactly_one_work_order(client, db, module_enabled):
    _bootstrap_workspace(client)
    r1 = client.post("/module/v1/work-orders", json=_intervention(), headers=_headers())
    assert r1.status_code == 201, r1.text
    body = r1.json()
    assert body["status"] == "approved"
    assert body["source"] == "open_roots"
    assert body["external_workflow_id"] == EXT_WORKFLOW
    assert body["idempotent_replay"] is False

    r2 = client.post("/module/v1/work-orders", json=_intervention(), headers=_headers())
    assert r2.status_code == 201
    assert r2.json()["work_order_id"] == body["work_order_id"]
    assert r2.json()["idempotent_replay"] is True

    assert db.query(WorkOrder).filter(
        WorkOrder.external_workflow_id == EXT_WORKFLOW
    ).count() == 1

    created = db.query(EventOutbox).filter_by(event_type="agave.work_order.created").all()
    assert len(created) == 1  # replay publishes nothing
    assert created[0].payload_json["data"]["external_workflow_id"] == EXT_WORKFLOW


def test_intervention_source_warnings_preserved(client, db, module_enabled):
    _bootstrap_workspace(client)
    client.post("/module/v1/work-orders", json=_intervention(), headers=_headers())
    wo = db.query(WorkOrder).filter_by(external_workflow_id=EXT_WORKFLOW).one()
    assert "steep section near marker 4" in (wo.description or "")
    assert wo.source_module == "keyline-studio"
    assert wo.source_resource_id == "rec-001"


def test_module_transitions_and_invalid_409(client, module_enabled):
    _bootstrap_workspace(client)
    wo_id = client.post("/module/v1/work-orders", json=_intervention(),
                        headers=_headers()).json()["work_order_id"]
    r = client.post(f"/module/v1/work-orders/{wo_id}/start", json={}, headers=_headers())
    assert r.status_code == 200 and r.json()["status"] == "in_progress"
    r = client.post(f"/module/v1/work-orders/{wo_id}/complete", json={}, headers=_headers())
    assert r.status_code == 200 and r.json()["status"] == "completed"
    # completed is terminal
    r = client.post(f"/module/v1/work-orders/{wo_id}/start", json={}, headers=_headers())
    assert r.status_code == 409

    transitions = client.get(f"/module/v1/work-orders/{wo_id}/transitions",
                             headers=_headers()).json()["transitions"]
    assert [t["to_status"] for t in transitions] == ["approved", "in_progress", "completed"]


def test_tenant_isolation_across_module_orgs(client, module_enabled):
    _bootstrap_workspace(client)
    wo_id = client.post("/module/v1/work-orders", json=_intervention(),
                        headers=_headers()).json()["work_order_id"]
    # Map a second workspace; its token must not see org 1's work order.
    client.post("/module/v1/workspaces",
                json={"external_organization_id": EXT_ORG_B, "name": "WS-B"},
                headers=_headers(EXT_ORG_B))
    r = client.get(f"/module/v1/work-orders/{wo_id}", headers=_headers(EXT_ORG_B))
    assert r.status_code == 404
    listing = client.get("/module/v1/work-orders", headers=_headers(EXT_ORG_B)).json()
    assert listing["work_orders"] == []


def test_standalone_org_invisible_to_module(client, org_a, module_enabled, db):
    """A module token can never reach a standalone (unmapped) tenant's data."""
    from app.services import work_order_service

    wo = work_order_service.create_work_order(
        db, {"title": "standalone"}, [], organization_id=org_a.org_id)
    db.commit()
    client.post("/module/v1/workspaces",
                json={"external_organization_id": EXT_ORG, "name": "WS"}, headers=_headers())
    assert client.get(f"/module/v1/work-orders/{wo.id}",
                      headers=_headers()).status_code == 404


# --------------------------------------------------------------------------- #
# Inbound webhook: signature + duplicate/out-of-order safety
# --------------------------------------------------------------------------- #
def _signed(body: dict) -> tuple[bytes, dict]:
    raw = json.dumps(body).encode()
    sig = event_outbox_service.sign_payload(raw, SECRET)
    return raw, {"X-Open-Roots-Signature": sig, "Content-Type": "application/json"}


def test_webhook_rejects_bad_signature(client, module_enabled):
    raw, _ = _signed({"event_id": "e1", "event_type": "openroots.module.enabled"})
    r = client.post("/module/v1/webhooks/open-roots", content=raw,
                    headers={"X-Open-Roots-Signature": "sha256=bad",
                             "Content-Type": "application/json"})
    assert r.status_code == 401


def test_webhook_duplicate_events_acked_once(client, db, module_enabled):
    _bootstrap_workspace(client)
    event = {
        "event_id": "evt-100",
        "event_type": "openroots.intervention.approved",
        "data": _intervention(),
    }
    raw, headers = _signed(event)
    r1 = client.post("/module/v1/webhooks/open-roots", content=raw, headers=headers)
    assert r1.status_code == 202 and r1.json()["status"] == "accepted"
    r2 = client.post("/module/v1/webhooks/open-roots", content=raw, headers=headers)
    assert r2.status_code == 202 and r2.json()["status"] == "duplicate"
    assert db.query(WorkOrder).filter_by(external_workflow_id=EXT_WORKFLOW).count() == 1


def test_webhook_out_of_order_unknown_event_acked(client, db, module_enabled):
    raw, headers = _signed({"event_id": "evt-200",
                            "event_type": "openroots.field.boundary.updated",
                            "data": {}})
    r = client.post("/module/v1/webhooks/open-roots", content=raw, headers=headers)
    assert r.status_code == 202
    ref = db.query(ExternalReference).filter_by(
        resource_type="processed_event", external_id="evt-200").one()
    assert ref.metadata_json["event_type"] == "openroots.field.boundary.updated"
