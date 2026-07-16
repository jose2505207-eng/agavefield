"""Phase 2: DB-backed rate limiting, login throttle, upload hardening, and the
serverless-safety guarantees (multi-instance + prod config refusal).
"""
from __future__ import annotations

import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.config import settings
from app.db import SessionLocal
from app.models.operations import RateLimitEvent
from app.services import auth_service, rate_limit_service


def _client():
    from app.main import app

    return TestClient(app)


def _img(fmt="JPEG", size=(4, 4)):
    buf = io.BytesIO()
    Image.new("RGB", size, (100, 150, 90)).save(buf, format=fmt)
    return buf.getvalue()


# --------------------------------------------------------------------------- #
# Sliding-window limiter primitives
# --------------------------------------------------------------------------- #
def test_check_and_record_enforces_limit_and_window(db):
    for i in range(3):
        r = rate_limit_service.check_and_record(db, "b", limit=3, window_seconds=60)
        assert r.allowed and r.remaining == 2 - i
    blocked = rate_limit_service.check_and_record(db, "b", limit=3, window_seconds=60)
    assert not blocked.allowed and blocked.retry_after >= 1
    # A different bucket is independent.
    assert rate_limit_service.check_and_record(db, "other", limit=3, window_seconds=60).allowed


def test_denied_hit_is_not_recorded(db):
    for _ in range(2):
        rate_limit_service.check_and_record(db, "k", limit=2, window_seconds=60)
    rate_limit_service.check_and_record(db, "k", limit=2, window_seconds=60)  # denied
    # Still exactly 2 recorded (a denial must not inflate the count further).
    assert rate_limit_service.count_recent(db, "k", 60) == 2


def test_clear_resets_bucket(db):
    rate_limit_service.record_hit(db, "z")
    rate_limit_service.record_hit(db, "z")
    assert rate_limit_service.count_recent(db, "z", 60) == 2
    rate_limit_service.clear(db, "z")
    assert rate_limit_service.count_recent(db, "z", 60) == 0


# --------------------------------------------------------------------------- #
# Login throttle (DB-backed) — behavior contract preserved from Phase 1
# --------------------------------------------------------------------------- #
def _make_admin(db):
    auth_service._ensure_user(db, "boss", "s3cret-pw", role="admin", is_demo=False)


def test_login_lockout_holds_across_two_app_instances(db, monkeypatch):
    """Simulated multi-instance: two independent TestClients (fresh app state)
    share ONE database. Failures on 'instance A' must lock out 'instance B'."""
    _make_admin(db)
    monkeypatch.setattr(settings, "login_max_failures", 3)

    a = _client()
    b = _client()
    bad = {"username": "boss", "password": "wrong"}
    # 3 failures spread across BOTH instances.
    assert a.post("/api/auth/login", json=bad).status_code == 401
    assert b.post("/api/auth/login", json=bad).status_code == 401
    assert a.post("/api/auth/login", json=bad).status_code == 401
    # The 4th attempt on the OTHER instance is locked out (shared DB counter),
    # even with the correct password.
    locked = b.post("/api/auth/login", json={"username": "boss", "password": "s3cret-pw"})
    assert locked.status_code == 429
    assert "Retry-After" in locked.headers


# --------------------------------------------------------------------------- #
# Public-endpoint rate limits (multi-instance)
# --------------------------------------------------------------------------- #
def test_register_endpoint_rate_limited_across_instances(db, monkeypatch):
    monkeypatch.setattr(settings, "register_rate_limit", 2)
    a, b = _client(), _client()
    body = lambda n: {"organization_name": f"Org {n}", "username": f"u{n}",
                      "password": "password123"}
    assert a.post("/api/auth/register", json=body(1)).status_code == 201
    assert b.post("/api/auth/register", json=body(2)).status_code == 201
    # Third registration from the same IP (default testclient host) is throttled
    # regardless of which instance serves it.
    r = a.post("/api/auth/register", json=body(3))
    assert r.status_code == 429 and "Retry-After" in r.headers


def test_spoofed_forwarded_for_does_not_mint_fresh_buckets(db, monkeypatch):
    """The leftmost X-Forwarded-For is client-supplied; rotating it must NOT
    bypass the limit. We key off un-spoofable platform headers / the rightmost
    hop instead."""
    monkeypatch.setattr(settings, "register_rate_limit", 2)
    c = _client()
    body = lambda n: {"organization_name": f"O{n}", "username": f"z{n}",
                      "password": "password123"}
    # Same real edge IP (rightmost), attacker rotates the leftmost spoofed hop.
    def hdr(spoof):
        return {"X-Forwarded-For": f"{spoof}, 203.0.113.9"}
    assert c.post("/api/auth/register", json=body(1), headers=hdr("1.1.1.1")).status_code == 201
    assert c.post("/api/auth/register", json=body(2), headers=hdr("2.2.2.2")).status_code == 201
    # Third attempt with yet another spoofed leftmost value is still throttled.
    r = c.post("/api/auth/register", json=body(3), headers=hdr("3.3.3.3"))
    assert r.status_code == 429
    # The bucket is keyed on the trusted rightmost hop, not the spoofed value.
    assert rate_limit_service.count_recent(db, "register:203.0.113.9", 60) >= 2


def test_get_completion_endpoint_rate_limit_persists(db, monkeypatch):
    """A GET endpoint never commits its own work — the recorded hit must still
    survive (regression: enforce() commits the hit so the limit engages)."""
    monkeypatch.setattr(settings, "completion_rate_limit", 3)
    monkeypatch.setattr(settings, "rate_limit_window_seconds", 60)
    c = _client()
    # Unknown token still counts (the limit gates before token resolution).
    for _ in range(3):
        r = c.get("/api/work-orders/complete/faketok/data")
        assert r.status_code in (404, 200)
    blocked = c.get("/api/work-orders/complete/faketok/data")
    assert blocked.status_code == 429 and "Retry-After" in blocked.headers
    # And the hits were actually persisted to the shared table (keyed by IP only,
    # NOT the token — so different guessed tokens still accumulate).
    assert rate_limit_service.count_recent(db, "completion:testclient", 60) >= 3


# --------------------------------------------------------------------------- #
# Upload hardening
# --------------------------------------------------------------------------- #
def test_sanitize_image_reencodes_and_strips(db):
    from app.services import image_service

    clean = image_service.sanitize_image(_img("PNG"))
    # Re-encoded to JPEG (magic bytes ff d8), regardless of input format.
    assert clean[:2] == b"\xff\xd8"


def test_sanitize_image_rejects_non_image(db):
    from app.services import image_service

    with pytest.raises(image_service.InvalidImageError):
        image_service.sanitize_image(b"not an image at all")


def test_upload_rejects_bad_type_size_and_bytes(db, org_a, monkeypatch):
    from app.services import image_service, work_order_service

    # A sent work order with a valid token.
    from app.models.database import Farm, Lot

    farm = Farm(name="R", state="Jalisco", organization_id=org_a.org_id)
    db.add(farm)
    db.flush()
    lot = Lot(lot_code="L1", farm_id=farm.id, organization_id=org_a.org_id)
    db.add(lot)
    db.commit()
    a = _make_activity_via_api(org_a)
    c = _client()
    wo = c.post("/api/work-orders", json={
        "title": "WO", "lot_id": lot.id, "assigned_to_email": "w@x.com",
        "items": [{"activity_id": a, "planned_surface_area_value": 1.0,
                   "planned_surface_area_unit": "ha"}],
    }, headers=org_a.headers).json()
    token = c.post(f"/api/work-orders/{wo['id']}/send",
                   headers=org_a.headers).json()["dev_link"].rsplit("/", 1)[-1]

    monkeypatch.setattr(
        image_service, "store_image_bytes",
        lambda data, ext="jpg": image_service.StoredImage("u", "t"),
    )
    # Disallowed content type -> 415.
    r = c.post("/api/photos/upload", data={"token": token},
               files={"file": ("x.gif", _img(), "image/gif")})
    assert r.status_code == 415
    # Oversized -> 413.
    monkeypatch.setattr(settings, "max_upload_bytes", 10)
    r = c.post("/api/photos/upload", data={"token": token},
               files={"file": ("x.jpg", _img(size=(64, 64)), "image/jpeg")})
    assert r.status_code == 413
    monkeypatch.setattr(settings, "max_upload_bytes", 10 * 1024 * 1024)
    # Non-image bytes with an image content type -> 400.
    r = c.post("/api/photos/upload", data={"token": token},
               files={"file": ("x.jpg", b"deadbeef", "image/jpeg")})
    assert r.status_code == 400
    # A real image -> 201.
    r = c.post("/api/photos/upload", data={"token": token},
               files={"file": ("x.jpg", _img(), "image/jpeg")})
    assert r.status_code == 201


def _make_activity_via_api(org):
    c = _client()
    return c.post("/api/activities", json={"activity_name": "Fert",
                  "carbon_factor_value": 1.0, "carbon_factor_unit": "kgCO2e_per_ha"},
                  headers=org.headers).json()["id"]


# --------------------------------------------------------------------------- #
# Serverless-safety: prod refuses ephemeral local storage
# --------------------------------------------------------------------------- #
def test_prod_refuses_local_storage():
    from app.config import Settings, validate_runtime

    prod_local = Settings(
        app_env="production", secret_key="a-strong-secret-value-32chars-long!!",
        storage_provider="local",
    )
    with pytest.raises(RuntimeError, match="STORAGE_PROVIDER"):
        validate_runtime(prod_local)

    # s3 + a bucket is accepted (no storage-related RuntimeError).
    prod_s3 = Settings(
        app_env="production", secret_key="a-strong-secret-value-32chars-long!!",
        storage_provider="s3", storage_bucket="agave-evidence",
    )
    validate_runtime(prod_s3)  # must not raise


# --------------------------------------------------------------------------- #
# Serverless-safety: no in-process throttle state remains
# --------------------------------------------------------------------------- #
def test_no_in_process_login_state(db):
    # The old dict/threading throttle is gone — state lives in the DB table.
    assert not hasattr(auth_service, "_login_failures")
    assert not hasattr(auth_service, "_login_lock")
    # Recording a failure writes a row.
    auth_service.register_login_failure(db, "1.2.3.4:x")
    assert db.query(RateLimitEvent).filter(
        RateLimitEvent.bucket == "login_fail:1.2.3.4:x").count() == 1
