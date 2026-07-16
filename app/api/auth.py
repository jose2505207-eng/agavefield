"""Machine-to-machine authentication via ``X-API-Key`` (demoted in Phase 1).

API keys are for scripts, CI seeding, and trusted integrations ONLY. Humans
authenticate exclusively with per-user sessions (``app/api/rbac.py``); the old
role keys (agronomist/reviewer) and the open mode ("no keys configured →
everyone passes") are REMOVED.

A machine caller must send BOTH headers:
- ``X-API-Key``: the configured ``MACHINE_API_KEY`` (or its legacy alias
  ``ADMIN_API_KEY``);
- ``X-Organization-Id``: the tenant the call acts on — explicit and audited,
  because a machine key is not bound to any organization by itself.

Route dependencies live in ``app/api/rbac.py`` (:func:`tenant_context`), which
accepts either a session or this machine path. This module only validates keys.
"""
from __future__ import annotations

from typing import Optional

from app.services.tenancy import machine_key_valid

__all__ = ["machine_key_valid", "machine_auth_enabled"]


def machine_auth_enabled() -> bool:
    from app.config import settings

    return bool(settings.machine_api_key or settings.admin_api_key)


def resolve_machine_org(x_api_key: Optional[str], x_organization_id: Optional[str]) -> Optional[int]:
    """The org id a valid machine caller acts on, or ``None`` if not a machine call.

    Raises ``ValueError`` when the key is valid but the org header is missing
    or malformed, so callers can turn it into a 400 instead of a silent 401.
    """
    if not machine_key_valid(x_api_key):
        return None
    if not x_organization_id or not x_organization_id.strip().isdigit():
        raise ValueError("Machine calls must send X-Organization-Id: <org id>")
    return int(x_organization_id.strip())
