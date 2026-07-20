"""Test fixtures.

Forces a file-based SQLite DB and a credential-free environment BEFORE any app
module is imported, so the suite runs offline with the stub vision client.
"""
from __future__ import annotations

import os
import tempfile

# --- must run before importing app.* ---
# Per-process DB file so parallel pytest invocations never clobber each other.
_TMP_DB = os.path.join(tempfile.gettempdir(), f"agave_test_{os.getpid()}.db")
if os.path.exists(_TMP_DB):
    os.remove(_TMP_DB)
os.environ["DATABASE_URL"] = f"sqlite:///{_TMP_DB}"
os.environ["VISION_PROVIDER"] = "openai_compatible"
os.environ["VISION_API_KEY"] = ""  # -> stub analyzer
os.environ["TELEGRAM_BOT_TOKEN"] = ""
os.environ["TELEGRAM_WEBHOOK_SECRET"] = ""  # don't inherit a real .env secret
os.environ["WHATSAPP_ACCESS_TOKEN"] = ""

import pytest  # noqa: E402

from app.db import Base, SessionLocal, engine  # noqa: E402
from app.models import database as _models  # noqa: E402,F401
from app.models import crops as _crops  # noqa: E402,F401
from app.models import integration as _integration  # noqa: E402,F401
from app.models import operations as _ops  # noqa: E402,F401
from app.models import outcomes as _outcomes  # noqa: E402,F401


@pytest.fixture(autouse=True)
def _schema():
    Base.metadata.create_all(bind=engine)
    yield
    Base.metadata.drop_all(bind=engine)


@pytest.fixture
def db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


# --------------------------------------------------------------------------- #
# Tenancy fixtures (Phase 1). Every tenant-scoped endpoint requires an
# authenticated TenantContext, so tests act as an org admin by default.
# ``org_a`` / ``org_b`` are two independent tenants for cross-tenant tests.
# --------------------------------------------------------------------------- #
from types import SimpleNamespace  # noqa: E402


def make_tenant(db_session, *, name: str, username: str, password: str = "pass12345!") -> SimpleNamespace:
    """Create an organization + admin user + live session. Returns
    ``SimpleNamespace(org_id, user_id, username, token, headers)``."""
    from app.services import auth_service, rbac_service

    res = rbac_service.register_new_tenant(
        db_session,
        organization_name=name,
        username=username,
        password=password,
    )
    assert res.get("ok"), f"tenant bootstrap failed: {res}"
    user = auth_service.get_user(db_session, username)
    token, _ = auth_service.create_session(db_session, user)
    db_session.commit()
    return SimpleNamespace(
        org_id=res["organization_id"],
        user_id=user.id,
        username=username,
        token=token,
        headers={"Authorization": f"Bearer {token}"},
    )


@pytest.fixture
def org_a(db):
    return make_tenant(db, name="Rancho Alpha", username="admin_a")


@pytest.fixture
def org_b(db):
    return make_tenant(db, name="Rancho Beta", username="admin_b")


@pytest.fixture
def auth_headers(org_a):
    """Default authenticated headers (org A admin) for single-tenant tests."""
    return org_a.headers


@pytest.fixture
def client():
    """TestClient for the app (no lifespan side effects)."""
    from fastapi.testclient import TestClient

    from app.main import app

    return TestClient(app)


def tiny_jpeg_bytes() -> bytes:
    """A real, decodable 4x4 JPEG for upload tests (the photo endpoint now
    re-encodes and rejects non-image bytes as part of Phase 2 hardening)."""
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (4, 4), (120, 180, 90)).save(buf, format="JPEG")
    return buf.getvalue()


@pytest.fixture
def machine_key(monkeypatch):
    """Enable the machine-to-machine key for a test and return it."""
    from app.config import settings as _settings

    monkeypatch.setattr(_settings, "machine_api_key", "test-machine-key")
    return "test-machine-key"
