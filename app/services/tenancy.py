"""Request-scoped tenant context (Phase 1, PRODUCTION_MES_PLAN.md).

``TenantContext`` is the single carrier of "who is acting, for which
organization, with which scope". It is resolved once per request by the
FastAPI dependency :func:`app.api.rbac.tenant_context` and passed down into
services, which MUST apply ``organization_id == ctx.organization_id`` to every
tenant-scoped query. Client-supplied organization ids are never trusted — the
org always comes from the session membership (humans) or from a validated
machine key + explicit ``X-Organization-Id`` header (scripts/CI).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.models.operations import Organization, OrganizationMember

MACHINE_USERNAME = "machine"


@dataclass(frozen=True)
class TenantContext:
    """Resolved caller identity + tenant. Immutable for the request."""

    organization_id: int
    user_id: Optional[int]  # None for machine callers
    username: str  # audit attribution; MACHINE_USERNAME for machine callers
    role: str  # org role (worker/supervisor/engineer/admin/auditor) or "machine"
    data_scope: str  # self | team | ranch | organization
    member: Optional[OrganizationMember] = None
    permissions: dict = field(default_factory=dict)
    is_demo: bool = False
    is_machine: bool = False

    def has_permission(self, perm: str) -> bool:
        if self.is_machine:
            return True
        return bool(self.permissions.get(perm, False))


def machine_key_valid(key: Optional[str]) -> bool:
    """Whether ``key`` is the configured machine-to-machine API key.

    ``MACHINE_API_KEY`` is preferred; ``ADMIN_API_KEY`` is honoured as its
    legacy alias so existing seed scripts keep working. An empty configuration
    means NO machine access (there is no open mode anymore).
    """
    if not key:
        return False
    configured = settings.machine_api_key or settings.admin_api_key
    return bool(configured) and key == configured


def get_organization(db: Session, organization_id: int) -> Optional[Organization]:
    org = db.get(Organization, organization_id)
    if org is None or not org.is_active:
        return None
    return org


def default_org_id(db: Session) -> Optional[int]:
    """The oldest organization — owner of legacy single-tenant data.

    Used only for machine-side intake (Telegram/WhatsApp webhooks) when
    ``INTAKE_ORGANIZATION_ID`` is not configured. Never used to resolve a
    human's tenant (that always comes from their membership).
    """
    return db.execute(
        select(Organization.id)
        .where(Organization.is_active.is_(True))
        .order_by(Organization.id.asc())
        .limit(1)
    ).scalar_one_or_none()


def intake_org_id(db: Session) -> Optional[int]:
    """The organization that owns webhook-ingested records (Telegram/WhatsApp)."""
    if settings.intake_organization_id:
        return settings.intake_organization_id
    return default_org_id(db)


def machine_context(organization_id: int) -> TenantContext:
    return TenantContext(
        organization_id=organization_id,
        user_id=None,
        username=MACHINE_USERNAME,
        role="machine",
        data_scope="organization",
        member=None,
        permissions={},
        is_demo=False,
        is_machine=True,
    )
