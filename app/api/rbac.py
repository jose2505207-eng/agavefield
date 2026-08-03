"""FastAPI dependencies for organization RBAC and tenant resolution.

Since Phase 1 (PRODUCTION_MES_PLAN.md) this is THE auth layer for every
tenant-scoped endpoint:

- Humans authenticate with a per-user session Bearer token; their tenant is
  their ``OrganizationMember``'s organization — never a client-supplied id.
- Machines (seed scripts, CI) authenticate with ``X-API-Key`` (the machine
  key) plus an explicit ``X-Organization-Id`` header (``app/api/auth.py``).
- There is no open mode: a request with neither credential is a 401.

:func:`tenant_context` resolves a request-scoped
:class:`~app.services.tenancy.TenantContext`; services take it and apply the
mandatory ``organization_id`` filter server-side.
"""
from __future__ import annotations

from typing import Optional

from fastapi import Depends, Header, HTTPException
from sqlalchemy.orm import Session

from app.api.auth import resolve_machine_org
from app.db import get_db
from app.models.operations import AppUser, OrganizationMember
from app.services import auth_service, rbac_service
from app.services.tenancy import TenantContext, get_organization, machine_context


def bearer_token(authorization: Optional[str] = Header(default=None)) -> Optional[str]:
    if not authorization:
        return None
    scheme, _, token = authorization.partition(" ")
    return token.strip() if scheme.lower() == "bearer" and token else None


def current_user(
    token: Optional[str] = Depends(bearer_token),
    db: Session = Depends(get_db),
) -> AppUser:
    user = auth_service.user_from_token(db, token)
    if not user:
        raise HTTPException(401, "Not authenticated")
    return user


def optional_user(
    token: Optional[str] = Depends(bearer_token),
    db: Session = Depends(get_db),
) -> Optional[AppUser]:
    return auth_service.user_from_token(db, token)


def current_membership(
    user: AppUser = Depends(current_user),
    db: Session = Depends(get_db),
) -> OrganizationMember:
    member = rbac_service.get_current_membership(db, user)
    if not member:
        raise HTTPException(403, "No active organization membership")
    return member


def optional_membership(
    token: Optional[str] = Depends(bearer_token),
    db: Session = Depends(get_db),
) -> Optional[OrganizationMember]:
    """Resolve the caller's membership if they carry a valid session, else None.

    Used by list endpoints to apply data-scope filtering. Returning None (no
    session / no membership) preserves the open / API-key behaviour, so existing
    flows and tests are unaffected.
    """
    return rbac_service.membership_from_token(db, token)


def scope_context(
    token: Optional[str] = Depends(bearer_token),
    db: Session = Depends(get_db),
) -> dict:
    """``{"member": OrganizationMember|None, "is_demo": bool}`` for row filtering."""
    user = auth_service.user_from_token(db, token)
    member = rbac_service.get_current_membership(db, user)
    return {"member": member, "is_demo": bool(user and user.is_demo)}


def require_permission(permission: str):
    """Dependency factory: 403 unless the caller's membership grants `permission`."""

    def _dep(member: OrganizationMember = Depends(current_membership)) -> OrganizationMember:
        if not rbac_service.has_permission(member, permission):
            raise HTTPException(403, f"Missing permission: {permission}")
        return member

    return _dep


# --------------------------------------------------------------------------- #
# Tenant context (Phase 1) — the single auth + tenancy resolution for every
# tenant-scoped endpoint. FastAPI caches it per request, so using it both as a
# router-level guard and a handler parameter costs one resolution.
# --------------------------------------------------------------------------- #
def tenant_context(
    token: Optional[str] = Depends(bearer_token),
    x_api_key: Optional[str] = Header(default=None),
    x_organization_id: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
) -> TenantContext:
    # 1) Machine path: valid machine key + explicit org header.
    try:
        machine_org = resolve_machine_org(x_api_key, x_organization_id)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    if machine_org is not None:
        if get_organization(db, machine_org) is None:
            raise HTTPException(400, f"Unknown or inactive organization {machine_org}")
        return machine_context(machine_org)
    if x_api_key:
        # A key was presented but is not the machine key: reject explicitly so
        # retired role keys (agronomist/reviewer) fail loudly, not as "no auth".
        raise HTTPException(401, "Invalid API key (role keys were retired; humans log in)")

    # 2) Human path: per-user session → membership → tenant.
    user = auth_service.user_from_token(db, token)
    if user is None:
        raise HTTPException(401, "Not authenticated")
    member = rbac_service.get_current_membership(db, user)
    if member is not None:
        return TenantContext(
            organization_id=member.organization_id,
            user_id=user.id,
            username=user.username,
            role=member.role,
            data_scope=member.data_scope,
            member=member,
            permissions=rbac_service.permission_dict(member),
            is_demo=bool(user.is_demo),
        )
    # Legacy fallback: a pre-RBAC AppUser (e.g. the seeded AUTH_ADMIN) with a
    # home org but NO membership row EVER keeps working with role-template
    # permissions until formally added as a member. A user whose memberships
    # were deactivated must NOT fall back — that would re-grant (and for
    # workers, escalate) permissions after an admin revoked them.
    from sqlalchemy import select as _select

    has_any_membership = (
        db.execute(
            _select(OrganizationMember.id)
            .where(OrganizationMember.app_user_id == user.id)
            .limit(1)
        ).scalar_one_or_none()
        is not None
    )
    if not has_any_membership and user.organization_id is not None:
        role = rbac_service.fallback_role_for_user(user)
        return TenantContext(
            organization_id=user.organization_id,
            user_id=user.id,
            username=user.username,
            role=role,
            data_scope="organization",
            member=None,
            permissions=rbac_service.resolve_permissions(role),
            is_demo=bool(user.is_demo),
        )
    raise HTTPException(403, "No active organization membership")


# Router-level guard alias: mount tenant routers with
# ``dependencies=[Depends(require_tenant)]``.
require_tenant = tenant_context


def require_ctx_permission(permission: str):
    """Dependency factory over :func:`tenant_context`.

    403 unless the caller holds ``permission``. Machine callers pass (they act
    with the full authority of the machine key, already org-pinned)."""

    def _dep(ctx: TenantContext = Depends(tenant_context)) -> TenantContext:
        if not ctx.has_permission(permission):
            raise HTTPException(403, f"Missing permission: {permission}")
        return ctx

    return _dep


def require_ctx_any_permission(*permissions: str):
    """Like :func:`require_ctx_permission` but any ONE of the listed
    permissions is enough (mirrors the ``any`` rule in the nav catalogue)."""

    def _dep(ctx: TenantContext = Depends(tenant_context)) -> TenantContext:
        if not any(ctx.has_permission(p) for p in permissions):
            raise HTTPException(403, f"Missing permission: {' or '.join(permissions)}")
        return ctx

    return _dep
