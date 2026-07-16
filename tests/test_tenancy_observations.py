"""Org isolation for the observation/intake layer (Phase 1 tenancy).

Covers: list isolation, cross-org detail -> 404, cross-org mutation -> 404,
creations landing in the caller's org, and webhook (machine) intake resolving
the owning organization server-side.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.models.database import Alert, FieldObservation, Task, User


def _create_observation(client, headers, note="registro de campo"):
    r = client.post(
        "/observations",
        headers=headers,
        json={"manual_note": note, "event_type": "observation"},
    )
    assert r.status_code == 201, r.text
    return r.json()


# --------------------------------------------------------------------------- #
# (a) list isolation
# --------------------------------------------------------------------------- #
def test_observation_list_isolated_per_org(client, db, org_a, org_b):
    obs_a = _create_observation(client, org_a.headers, note="solo org A")
    obs_b = _create_observation(client, org_b.headers, note="solo org B")

    ids_a = {o["id"] for o in client.get("/observations", headers=org_a.headers).json()}
    ids_b = {o["id"] for o in client.get("/observations", headers=org_b.headers).json()}
    assert obs_a["id"] in ids_a and obs_a["id"] not in ids_b
    assert obs_b["id"] in ids_b and obs_b["id"] not in ids_a


def test_task_list_isolated_per_org(client, db, org_a, org_b):
    r = client.post("/api/tasks", headers=org_a.headers, json={"title": "Tarea A"})
    assert r.status_code == 201, r.text
    task_a = r.json()

    ids_b = {t["id"] for t in client.get("/api/tasks", headers=org_b.headers).json()}
    ids_a = {t["id"] for t in client.get("/api/tasks", headers=org_a.headers).json()}
    assert task_a["id"] in ids_a
    assert task_a["id"] not in ids_b


def test_alert_list_isolated_per_org(client, db, org_a, org_b):
    r = client.post(
        "/api/alerts/escalate",
        headers=org_a.headers,
        json={"title": "Alerta A", "message": "solo A", "channel": "dashboard"},
    )
    assert r.status_code == 201, r.text
    alert_a = r.json()

    ids_b = {a["id"] for a in client.get("/api/alerts", headers=org_b.headers).json()}
    ids_a = {a["id"] for a in client.get("/api/alerts", headers=org_a.headers).json()}
    assert alert_a["id"] in ids_a
    assert alert_a["id"] not in ids_b


# --------------------------------------------------------------------------- #
# (b) cross-org detail-by-id -> 404 (never 403)
# --------------------------------------------------------------------------- #
def test_cross_org_observation_detail_is_404(client, db, org_a, org_b):
    obs_a = _create_observation(client, org_a.headers)
    r = client.get(f"/observations/{obs_a['id']}", headers=org_b.headers)
    assert r.status_code == 404
    # The owner still sees it.
    assert client.get(f"/observations/{obs_a['id']}", headers=org_a.headers).status_code == 200


# --------------------------------------------------------------------------- #
# (c) cross-org mutation -> 404
# --------------------------------------------------------------------------- #
def test_cross_org_observation_review_is_404(client, db, org_a, org_b):
    obs_a = _create_observation(client, org_a.headers)
    r = client.patch(
        f"/observations/{obs_a['id']}/review",
        headers=org_b.headers,
        json={"approved": True, "reviewed_by": "intruder"},
    )
    assert r.status_code == 404
    # Untouched: still pending for org A.
    row = db.get(FieldObservation, obs_a["id"])
    db.refresh(row)
    assert row.review_status == "pending_review"


def test_cross_org_task_update_is_404(client, db, org_a, org_b):
    r = client.post("/api/tasks", headers=org_a.headers, json={"title": "Tarea A"})
    task_a = r.json()
    r = client.patch(
        f"/api/tasks/{task_a['id']}", headers=org_b.headers, json={"status": "done"}
    )
    assert r.status_code == 404
    row = db.get(Task, task_a["id"])
    db.refresh(row)
    assert row.status == "open"


def test_cross_org_alert_mark_read_is_404(client, db, org_a, org_b):
    r = client.post(
        "/api/alerts/escalate",
        headers=org_a.headers,
        json={"title": "Alerta A", "message": "m", "channel": "dashboard"},
    )
    alert_a = r.json()
    r = client.patch(f"/api/alerts/{alert_a['id']}/read", headers=org_b.headers)
    assert r.status_code == 404
    row = db.get(Alert, alert_a["id"])
    db.refresh(row)
    assert row.read is False


def test_escalate_referencing_cross_org_observation_is_404(client, db, org_a, org_b):
    obs_a = _create_observation(client, org_a.headers)
    r = client.post(
        "/api/alerts/escalate",
        headers=org_b.headers,
        json={"observation_id": obs_a["id"], "channel": "dashboard"},
    )
    assert r.status_code == 404


# --------------------------------------------------------------------------- #
# (d) creations land in the caller's org
# --------------------------------------------------------------------------- #
def test_creations_land_in_callers_org(client, db, org_a, org_b):
    obs_a = _create_observation(client, org_a.headers)
    obs_b = _create_observation(client, org_b.headers)
    assert db.get(FieldObservation, obs_a["id"]).organization_id == org_a.org_id
    assert db.get(FieldObservation, obs_b["id"]).organization_id == org_b.org_id

    task = client.post("/api/tasks", headers=org_b.headers, json={"title": "T"}).json()
    assert db.get(Task, task["id"]).organization_id == org_b.org_id

    alert = client.post(
        "/api/alerts/escalate",
        headers=org_a.headers,
        json={"title": "A", "message": "m", "channel": "dashboard"},
    ).json()
    assert db.get(Alert, alert["id"]).organization_id == org_a.org_id


# --------------------------------------------------------------------------- #
# Webhook (machine) intake: org resolved server-side, never from the payload
# --------------------------------------------------------------------------- #
def _telegram_photo_update(user_id=42):
    return {
        "message": {
            "message_id": 1,
            "date": 1718000000,
            "chat": {"id": user_id},
            "from": {"id": user_id, "first_name": "Campo"},
            "photo": [{"file_id": "f1", "file_size": 100, "width": 90}],
            "caption": "hoja con manchas",
        }
    }


@pytest.fixture
def _telegram_offline(monkeypatch):
    import app.api.telegram_routes as tr

    monkeypatch.setattr(tr.telegram_client, "send_message", lambda *a, **k: None)
    monkeypatch.setattr(tr.telegram_client, "get_file_url", lambda fid: "http://x/f.jpg")
    monkeypatch.setattr(tr.telegram_client, "build_record_keyboard", lambda oid: None)
    monkeypatch.setattr(
        tr.image_service,
        "store_image_from_url",
        lambda url: SimpleNamespace(image_url="http://x/f.jpg", thumbnail_url=None),
    )


def test_telegram_intake_lands_in_intake_org(client, db, org_a, org_b, _telegram_offline):
    """With no INTAKE_ORGANIZATION_ID, webhook rows belong to the oldest org."""
    r = client.post("/webhooks/telegram", json=_telegram_photo_update(user_id=4242))
    assert r.status_code == 200

    from app.db import SessionLocal

    fresh = SessionLocal()
    try:
        obs = (
            fresh.query(FieldObservation)
            .filter(FieldObservation.source_channel == "telegram")
            .order_by(FieldObservation.id.desc())
            .first()
        )
        assert obs is not None
        assert obs.organization_id == org_a.org_id  # oldest active org
        user = fresh.get(User, obs.user_id)
        assert user.organization_id == org_a.org_id
    finally:
        fresh.close()


def test_telegram_webhook_without_any_org_is_acked_and_dropped(client, db, _telegram_offline):
    """No organization at all: webhook must not 500 and must create nothing."""
    r = client.post("/webhooks/telegram", json=_telegram_photo_update(user_id=77))
    assert r.status_code == 200
    assert r.json() == {"ok": True}
    assert db.query(FieldObservation).count() == 0
    assert db.query(User).count() == 0


def test_whatsapp_webhook_without_any_org_is_acked_and_dropped(client, db):
    r = client.post("/webhooks/whatsapp", json={"entry": []})
    assert r.status_code == 200
    assert r.json() == {"status": "received"}
