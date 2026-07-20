"""Work Order API routes (create, list, update, send). Mobile completion +
submission are token-authorized and live in ``completion_routes``.

Tenancy: every handler resolves the caller's :class:`TenantContext` and passes
``ctx.organization_id`` into the service — cross-org ids come back ``None``
from the service and answer 404 here. Data-scope filtering (``data_scope``)
stays on top of the mandatory org filter for list reads.
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.rbac import tenant_context
from app.db import get_db
from app.models.ops_schemas import (
    WorkOrderAssigneeRead,
    WorkOrderCreate,
    WorkOrderDetail,
    WorkOrderItemRead,
    WorkOrderRead,
    WorkOrderUpdate,
)
from app.services import rbac_service, work_order_service
from app.services.tenancy import TenantContext

router = APIRouter(prefix="/api/work-orders", tags=["work-orders"])


def _require_any_permission(*perms: str):
    """403 unless the caller holds at least one of ``perms`` (machines pass)."""

    def _dep(ctx: TenantContext = Depends(tenant_context)) -> TenantContext:
        if not any(ctx.has_permission(p) for p in perms):
            raise HTTPException(403, f"Missing permission: one of {', '.join(perms)}")
        return ctx

    return _dep


# Creating/sending/cancelling a work order is a planner action.
_can_manage_wo = Depends(
    _require_any_permission("can_create_work_orders", "can_assign_work_orders")
)


def _read(db: Session, wo, organization_id: int) -> WorkOrderRead:
    d = WorkOrderRead.model_validate(wo)
    d.assignees = [
        WorkOrderAssigneeRead(**a)
        for a in work_order_service.get_assignees(db, wo.id, organization_id=organization_id)
    ]
    return d


def _detail(db: Session, wo, organization_id: int) -> WorkOrderDetail:
    d = WorkOrderDetail.model_validate(wo)
    d.assignees = [
        WorkOrderAssigneeRead(**a)
        for a in work_order_service.get_assignees(db, wo.id, organization_id=organization_id)
    ]
    d.items = [
        WorkOrderItemRead.model_validate(i)
        for i in work_order_service.get_items(db, wo.id, organization_id=organization_id)
    ]
    return d


@router.get("", response_model=list[WorkOrderRead])
def list_work_orders(status: Optional[str] = None, limit: int = Query(200, le=500),
                     db: Session = Depends(get_db),
                     ctx: TenantContext = Depends(tenant_context)):
    rows = work_order_service.list_work_orders(
        db, status=status, limit=limit, organization_id=ctx.organization_id
    )
    # Data-scope filter ON TOP of the mandatory org filter: a member only ever
    # receives rows their data_scope allows (machine callers have no member).
    visible = rbac_service.filter_work_orders_by_scope(ctx.member, rows, is_demo=ctx.is_demo)
    return [_read(db, wo, ctx.organization_id) for wo in visible]


@router.get("/{work_order_id}", response_model=WorkOrderDetail)
def get_work_order(work_order_id: int, db: Session = Depends(get_db),
                   ctx: TenantContext = Depends(tenant_context)):
    wo = work_order_service.get_work_order(db, work_order_id,
                                           organization_id=ctx.organization_id)
    if not wo or wo.deleted_at is not None:
        raise HTTPException(404, "Work order not found")
    return _detail(db, wo, ctx.organization_id)


@router.post("", response_model=WorkOrderDetail, status_code=201)
def create_work_order(payload: WorkOrderCreate, db: Session = Depends(get_db),
                      ctx: TenantContext = _can_manage_wo):
    data = payload.model_dump(exclude={"items"}, exclude_none=True)
    items = [i.model_dump() for i in payload.items]
    if not items:
        raise HTTPException(400, "A work order needs at least one checklist item")
    try:
        wo = work_order_service.create_work_order(
            db, data, items, actor=ctx.username,
            organization_id=ctx.organization_id, actor_user_id=ctx.user_id,
        )
    except work_order_service.WorkOrderValidationError as exc:
        raise HTTPException(400, str(exc))
    db.commit()
    db.refresh(wo)
    return _detail(db, wo, ctx.organization_id)


@router.patch("/{work_order_id}", response_model=WorkOrderRead)
def update_work_order(work_order_id: int, payload: WorkOrderUpdate,
                      db: Session = Depends(get_db),
                      ctx: TenantContext = _can_manage_wo):
    existing = work_order_service.get_work_order(db, work_order_id,
                                                 organization_id=ctx.organization_id)
    if not existing or existing.deleted_at is not None:
        raise HTTPException(404, "Work order not found")
    # Integrity: a submitted/approved/completed/cancelled order is closed history
    # and must not be silently edited. Use cancel/duplicate instead.
    if existing.status in work_order_service._TERMINAL_STATUSES:
        raise HTTPException(409, f"Cannot edit a {existing.status} work order")
    try:
        wo = work_order_service.update_work_order(
            db, work_order_id, payload.model_dump(exclude_none=True), actor=ctx.username,
            organization_id=ctx.organization_id, actor_user_id=ctx.user_id,
        )
    except work_order_service.WorkOrderValidationError as exc:
        raise HTTPException(400, str(exc))
    db.commit()
    db.refresh(wo)
    return _read(db, wo, ctx.organization_id)


@router.post("/{work_order_id}/cancel", response_model=WorkOrderRead)
def cancel_work_order(work_order_id: int, db: Session = Depends(get_db),
                      ctx: TenantContext = _can_manage_wo):
    """Cancel an open work order and invalidate any outstanding completion link."""
    result = work_order_service.cancel_work_order(
        db, work_order_id, actor=ctx.username,
        organization_id=ctx.organization_id, actor_user_id=ctx.user_id,
    )
    if result is None:
        raise HTTPException(404, "Work order not found")
    if result.get("error") == "not_cancellable":
        raise HTTPException(409, f"Cannot cancel a {result['status']} work order")
    db.commit()
    wo = work_order_service.get_work_order(db, work_order_id,
                                           organization_id=ctx.organization_id)
    return _read(db, wo, ctx.organization_id)


@router.post("/{work_order_id}/duplicate", response_model=WorkOrderDetail, status_code=201)
def duplicate_work_order(work_order_id: int, db: Session = Depends(get_db),
                         ctx: TenantContext = _can_manage_wo):
    wo = work_order_service.duplicate_work_order(
        db, work_order_id, actor=ctx.username,
        organization_id=ctx.organization_id, actor_user_id=ctx.user_id,
    )
    if not wo:
        raise HTTPException(404, "Work order not found")
    db.commit()
    db.refresh(wo)
    return _detail(db, wo, ctx.organization_id)


@router.post("/{work_order_id}/link")
def generate_work_order_link(work_order_id: int, db: Session = Depends(get_db),
                             ctx: TenantContext = _can_manage_wo):
    """Generate (or refresh) a shareable completion link without sending email.

    Use for manual delivery (WhatsApp, QR, printout). The link opens the mobile
    completion page with the work order's checklist tasks and photo-upload fields.
    Rotates the token, so any previously issued link stops working.
    """
    result = work_order_service.generate_link(
        db, work_order_id, actor=ctx.username,
        organization_id=ctx.organization_id, actor_user_id=ctx.user_id,
    )
    if result is None:
        raise HTTPException(404, "Work order not found")
    db.commit()
    return result


@router.post("/{work_order_id}/send")
def send_work_order(work_order_id: int, db: Session = Depends(get_db),
                    ctx: TenantContext = _can_manage_wo):
    result = work_order_service.send_work_order(
        db, work_order_id, actor=ctx.username,
        organization_id=ctx.organization_id, actor_user_id=ctx.user_id,
    )
    if result is None:
        raise HTTPException(404, "Work order not found")
    if result.get("error") == "no_recipient":
        raise HTTPException(400, "Work order has no assignee — add one before sending")
    db.commit()
    from app.config import settings

    # Never expose the raw token, but DO return the completion link: it lets an
    # authenticated admin share the checklist manually when email delivery fails
    # (e.g. an unverified sender domain). Same link the "Get link" action returns.
    safe = {k: v for k, v in result.items() if k != "token"}
    if settings.email_provider.lower() == "console":
        safe["dev_link"] = result["link"]  # dev convenience (also used by tests)
    return safe
