"""Phase 1 tenancy: org/user-management isolation between two tenants.

Covers the pinned user-management API (POST /api/org/users, .../deactivate,
.../force-logout) plus the org roster/invitation endpoints: list isolation,
cross-org ids answering 404 (never 403), creations landing in the caller's
org, and the machine-auth header contract.
"""
from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.models.operations import AppUser, Invitation, OrganizationMember
from app.services import auth_service, rbac_service


def _client():
    from app.main import app
    return TestClient(app)


def _new_user_payload(username: str) -> dict:
    return {"username": username, "password": "pw-123456789",
            "full_name": username.title(), "role": "worker"}


# --------------------------------------------------------------------------- #
# (d) creations land in the caller's org
# --------------------------------------------------------------------------- #
def test_created_user_lands_in_callers_org(db, org_a, org_b):
    c = _client()
    r = c.post("/api/org/users", json=_new_user_payload("worker_a1"), headers=org_a.headers)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["username"] == "worker_a1" and body["role"] == "worker"

    member = db.get(OrganizationMember, body["member_id"])
    user = db.get(AppUser, body["user_id"])
    # the org comes from the resolved context, NEVER from the client
    assert member.organization_id == org_a.org_id
    assert user.organization_id == org_a.org_id
    assert member.organization_id != org_b.org_id


def test_client_supplied_org_id_is_ignored_on_create(db, org_a, org_b):
    c = _client()
    payload = {**_new_user_payload("worker_a2"), "organization_id": org_b.org_id}
    r = c.post("/api/org/users", json=payload, headers=org_a.headers)
    assert r.status_code == 201, r.text
    member = db.get(OrganizationMember, r.json()["member_id"])
    assert member.organization_id == org_a.org_id  # body org id was not honoured


# --------------------------------------------------------------------------- #
# (a) list isolation
# --------------------------------------------------------------------------- #
def test_member_roster_is_isolated_per_org(db, org_a, org_b):
    c = _client()
    assert c.post("/api/org/users", json=_new_user_payload("worker_a3"),
                  headers=org_a.headers).status_code == 201
    a_rows = c.get("/api/org/members", headers=org_a.headers).json()
    b_rows = c.get("/api/org/members", headers=org_b.headers).json()
    a_names = {m["username"] for m in a_rows}
    b_names = {m["username"] for m in b_rows}
    assert "worker_a3" in a_names and org_a.username in a_names
    assert "worker_a3" not in b_names
    assert a_names.isdisjoint(b_names)


def test_invitations_list_is_isolated_per_org(db, org_a, org_b):
    c = _client()
    r = c.post("/api/org/invitations", json={"invited_role": "worker"}, headers=org_a.headers)
    assert r.status_code == 201
    inv_id = r.json()["id"]
    a_ids = {i["id"] for i in c.get("/api/org/invitations", headers=org_a.headers).json()}
    b_ids = {i["id"] for i in c.get("/api/org/invitations", headers=org_b.headers).json()}
    assert inv_id in a_ids and inv_id not in b_ids


# --------------------------------------------------------------------------- #
# (b)+(c) cross-org detail/mutation -> 404 (cross-org ids must look nonexistent)
# --------------------------------------------------------------------------- #
def test_cross_org_user_management_is_404(db, org_a, org_b):
    c = _client()
    # org B admin's AppUser id, targeted by an org A admin
    for action in ("deactivate", "force-logout"):
        r = c.post(f"/api/org/users/{org_b.user_id}/{action}", headers=org_a.headers)
        assert r.status_code == 404, f"{action}: {r.status_code}"
    # the org B account is untouched and still logged in
    user = db.get(AppUser, org_b.user_id)
    assert user.is_active is True
    assert c.get("/api/org/context", headers=org_b.headers).status_code == 200


def test_cross_org_member_patch_and_deactivate_are_404(db, org_a, org_b):
    c = _client()
    b_member = db.execute(
        select(OrganizationMember).where(OrganizationMember.organization_id == org_b.org_id)
    ).scalars().first()
    assert c.patch(f"/api/org/members/{b_member.id}", json={"role": "worker"},
                   headers=org_a.headers).status_code == 404
    assert c.post(f"/api/org/members/{b_member.id}/deactivate",
                  headers=org_a.headers).status_code == 404
    db.refresh(b_member)
    assert b_member.is_active is True and b_member.role == "admin"


def test_cross_org_invitation_revoke_is_404(db, org_a, org_b):
    c = _client()
    inv_id = c.post("/api/org/invitations", json={"invited_role": "worker"},
                    headers=org_b.headers).json()["id"]
    assert c.post(f"/api/org/invitations/{inv_id}/revoke",
                  headers=org_a.headers).status_code == 404
    assert db.get(Invitation, inv_id).status == "pending"


# --------------------------------------------------------------------------- #
# same-org lifecycle still works (deactivate revokes sessions; force-logout)
# --------------------------------------------------------------------------- #
def test_deactivate_own_org_user_revokes_sessions(db, org_a):
    c = _client()
    created = c.post("/api/org/users", json=_new_user_payload("worker_a4"),
                     headers=org_a.headers).json()
    # give the new user a live session
    user = db.get(AppUser, created["user_id"])
    token, _ = auth_service.create_session(db, user)
    db.commit()
    hdr = {"Authorization": f"Bearer {token}"}
    assert c.get("/api/org/context", headers=hdr).status_code == 200

    r = c.post(f"/api/org/users/{created['user_id']}/deactivate", headers=org_a.headers)
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True and body["revoked_sessions"] >= 1
    db.expire_all()
    assert db.get(AppUser, created["user_id"]).is_active is False
    assert db.get(OrganizationMember, created["member_id"]).is_active is False
    # the revoked session no longer authenticates
    assert c.get("/api/org/context", headers=hdr).status_code == 401


def test_force_logout_keeps_account_active(db, org_a):
    c = _client()
    created = c.post("/api/org/users", json=_new_user_payload("worker_a5"),
                     headers=org_a.headers).json()
    user = db.get(AppUser, created["user_id"])
    token, _ = auth_service.create_session(db, user)
    db.commit()
    hdr = {"Authorization": f"Bearer {token}"}

    r = c.post(f"/api/org/users/{created['user_id']}/force-logout", headers=org_a.headers)
    assert r.status_code == 200 and r.json()["ok"] is True
    assert c.get("/api/org/context", headers=hdr).status_code == 401  # session gone
    db.expire_all()
    assert db.get(AppUser, created["user_id"]).is_active is True  # account intact


def test_user_management_requires_can_manage_members(db, org_a):
    c = _client()
    # a supervisor (can_invite_members but NOT can_manage_members) is refused
    res = rbac_service.create_org_user(
        db, organization_id=org_a.org_id, username="sup_a1",
        password="pw-123456789", role="supervisor", actor="test",
    )
    db.commit()
    assert res["ok"] is True
    sup = auth_service.get_user(db, "sup_a1")
    token, _ = auth_service.create_session(db, sup)
    db.commit()
    hdr = {"Authorization": f"Bearer {token}"}
    assert c.post("/api/org/users", json=_new_user_payload("nope1"),
                  headers=hdr).status_code == 403


# --------------------------------------------------------------------------- #
# machine auth header contract
# --------------------------------------------------------------------------- #
def test_machine_key_without_org_header_is_400(db, org_a, machine_key):
    c = _client()
    r = c.get("/api/work-orders", headers={"X-API-Key": machine_key})
    assert r.status_code == 400
    assert "X-Organization-Id" in r.json()["detail"]


def test_machine_key_with_unknown_org_is_400(db, org_a, machine_key):
    c = _client()
    r = c.get("/api/work-orders", headers={
        "X-API-Key": machine_key, "X-Organization-Id": "999999",
    })
    assert r.status_code == 400
    # ...while a real org resolves fine
    ok = c.get("/api/work-orders", headers={
        "X-API-Key": machine_key, "X-Organization-Id": str(org_a.org_id),
    })
    assert ok.status_code == 200
