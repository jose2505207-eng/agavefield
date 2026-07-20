"""Crop definitions + varieties: creation, duplicate-code rejection, cross-crop
variety rejection."""
from __future__ import annotations


def _crop(client, headers, code="agave", common_name="Agave", **extra):
    body = {"code": code, "common_name": common_name, **extra}
    return client.post("/api/crops", json=body, headers=headers)


def test_create_agave_and_maize(client, auth_headers):
    r1 = _crop(client, auth_headers, code="agave", common_name="Agave",
               scientific_name="Agave tequilana")
    assert r1.status_code == 201, r1.text
    assert r1.json()["code"] == "agave"
    r2 = _crop(client, auth_headers, code="maize", common_name="Maize",
               scientific_name="Zea mays", default_tracking_level="row")
    assert r2.status_code == 201
    assert r2.json()["default_tracking_level"] == "row"

    listing = client.get("/api/crops", headers=auth_headers).json()
    assert {c["code"] for c in listing} >= {"agave", "maize"}


def test_crop_code_is_lowercased_and_unique(client, auth_headers):
    assert _crop(client, auth_headers, code="Agave").status_code == 201
    # Same code (case-insensitive) is rejected.
    dup = _crop(client, auth_headers, code="AGAVE")
    assert dup.status_code == 409
    assert "already exists" in dup.json()["detail"]


def test_crops_are_shared_across_orgs(client, org_a, org_b):
    """Crop definitions are shared identity, not tenant data — org B sees org A's."""
    assert _crop(client, org_a.headers, code="maize", common_name="Maize").status_code == 201
    b_list = client.get("/api/crops", headers=org_b.headers).json()
    assert any(c["code"] == "maize" for c in b_list)


def test_create_variety_under_crop(client, auth_headers):
    crop_id = _crop(client, auth_headers, code="agave", common_name="Agave").json()["id"]
    r = client.post(f"/api/crops/{crop_id}/varieties",
                    json={"code": "azul", "name": "Blue Agave"}, headers=auth_headers)
    assert r.status_code == 201
    assert r.json()["crop_id"] == crop_id
    varieties = client.get(f"/api/crops/{crop_id}/varieties", headers=auth_headers).json()
    assert [v["code"] for v in varieties] == ["azul"]


def test_duplicate_variety_code_rejected(client, auth_headers):
    crop_id = _crop(client, auth_headers, code="agave", common_name="Agave").json()["id"]
    client.post(f"/api/crops/{crop_id}/varieties",
                json={"code": "azul", "name": "Blue Agave"}, headers=auth_headers)
    dup = client.post(f"/api/crops/{crop_id}/varieties",
                      json={"code": "azul", "name": "Blue Agave 2"}, headers=auth_headers)
    assert dup.status_code == 409


def test_same_variety_code_ok_under_different_crop(client, auth_headers):
    agave = _crop(client, auth_headers, code="agave", common_name="Agave").json()["id"]
    maize = _crop(client, auth_headers, code="maize", common_name="Maize").json()["id"]
    r1 = client.post(f"/api/crops/{agave}/varieties",
                     json={"code": "std", "name": "Standard"}, headers=auth_headers)
    r2 = client.post(f"/api/crops/{maize}/varieties",
                     json={"code": "std", "name": "Standard"}, headers=auth_headers)
    assert r1.status_code == 201 and r2.status_code == 201


def test_deactivate_crop_via_patch(client, auth_headers):
    crop_id = _crop(client, auth_headers, code="agave", common_name="Agave").json()["id"]
    r = client.patch(f"/api/crops/{crop_id}", json={"active": False}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["active"] is False
