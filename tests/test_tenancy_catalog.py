"""Tenant isolation for the catalog directories (products / activities /
assignees / seasons).

Exercises org_a vs org_b through the HTTP API:
- list endpoints only return the caller's org rows,
- cross-org detail-by-id looks nonexistent (404, never 403),
- cross-org mutations look nonexistent (404),
- creations land in the caller's org (organization_id set on the row).
"""
from __future__ import annotations

import pytest

from app.models.operations import Activity, Assignee, Product, Season

_KINDS = [
    # (list/create path, model, create payload, name attr)
    ("/api/products", Product, {"product_name": "Urea A", "carbon_factor_value": 2.0,
                                "carbon_factor_unit": "kgCO2e_per_kg_product"}, "product_name"),
    ("/api/activities", Activity, {"activity_name": "Weeding A"}, "activity_name"),
    ("/api/assignees", Assignee, {"full_name": "Ana A", "email": "ana@a.com"}, "full_name"),
    ("/api/seasons", Season, {"name": "2026 A"}, "name"),
]


def _detail_path(base: str, obj_id: int) -> str:
    return f"{base}/{obj_id}"


@pytest.mark.parametrize("base,model,payload,name_attr", _KINDS)
def test_creation_lands_in_callers_org(db, client, org_a, base, model, payload, name_attr):
    r = client.post(base, json=payload, headers=org_a.headers)
    assert r.status_code == 201, r.text
    row = db.get(model, r.json()["id"])
    assert row is not None
    assert row.organization_id == org_a.org_id


@pytest.mark.parametrize("base,model,payload,name_attr", _KINDS)
def test_list_isolation(db, client, org_a, org_b, base, model, payload, name_attr):
    # One row per org (distinct names so leakage is visible).
    a_payload = dict(payload)
    b_payload = {**payload, name_attr: payload[name_attr].replace(" A", " B")}
    assert client.post(base, json=a_payload, headers=org_a.headers).status_code == 201
    assert client.post(base, json=b_payload, headers=org_b.headers).status_code == 201

    names_a = {row[name_attr] for row in client.get(base, headers=org_a.headers).json()}
    names_b = {row[name_attr] for row in client.get(base, headers=org_b.headers).json()}
    assert names_a == {a_payload[name_attr]}
    assert names_b == {b_payload[name_attr]}


@pytest.mark.parametrize("base,model,payload,name_attr", _KINDS)
def test_cross_org_mutation_is_404_not_403(db, client, org_a, org_b, base, model, payload, name_attr):
    created = client.post(base, json=payload, headers=org_a.headers)
    assert created.status_code == 201
    obj_id = created.json()["id"]
    detail = _detail_path(base, obj_id)

    # Cross-org PATCH: the row must look nonexistent, never forbidden.
    r = client.patch(detail, json={name_attr: "hijacked"}, headers=org_b.headers)
    assert r.status_code == 404, r.text
    # Cross-org DELETE: same.
    r = client.delete(detail, headers=org_b.headers)
    assert r.status_code == 404, r.text

    # The row is untouched and still owned by org_a.
    row = db.get(model, obj_id)
    assert row is not None
    assert getattr(row, name_attr) == payload[name_attr]
    assert row.organization_id == org_a.org_id

    # Sanity: the owner can still mutate it.
    r = client.patch(detail, json={name_attr: "renamed by owner"}, headers=org_a.headers)
    assert r.status_code == 200, r.text


def test_csv_import_lands_in_callers_org(db, client, org_a, org_b):
    import io

    csv_text = ("product_name,product_type,carbon_factor_value,carbon_factor_unit\n"
                "Compost X,fertilizer,0.5,kgCO2e_per_kg_product\n")
    files = {"file": ("p.csv", io.BytesIO(csv_text.encode()), "text/csv")}
    r = client.post("/api/catalog/import?kind=products", files=files, headers=org_b.headers)
    assert r.status_code == 200, r.text
    assert r.json()["imported"] == 1

    # Imported row belongs to org_b and is invisible to org_a.
    names_b = {p["product_name"] for p in client.get("/api/products", headers=org_b.headers).json()}
    names_a = {p["product_name"] for p in client.get("/api/products", headers=org_a.headers).json()}
    assert "Compost X" in names_b
    assert "Compost X" not in names_a


def test_unauthenticated_catalog_access_is_rejected(client):
    assert client.get("/api/products").status_code == 401
    assert client.post("/api/seasons", json={"name": "nope"}).status_code == 401
