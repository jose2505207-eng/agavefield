"""Work-order lifecycle: create (with locked carbon snapshots) and secure send.

Carbon factors are copied onto each WorkOrderItem at creation time as an
immutable snapshot — later catalog changes never mutate existing work orders.
Sending generates a random token, stores only its SHA-256 hash, and emails the
assignee a tokenized completion link. Every action is audit-logged.
"""
from __future__ import annotations

import hashlib
import logging
import secrets
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import settings
from app.integrations import email_client
from app.models.operations import (
    Activity,
    Assignee,
    Product,
    TimelineEvent,
    WorkOrder,
    WorkOrderItem,
)
from app.services import audit_service, carbon_service

logger = logging.getLogger("agave.workorder")


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def generate_work_order_code(db: Session) -> str:
    year = datetime.utcnow().year
    count = db.scalar(
        select(func.count(WorkOrder.id)).where(WorkOrder.work_order_code.like(f"WO-{year}-%"))
    ) or 0
    return f"WO-{year}-{count + 1:04d}"


def _snapshot_item_carbon(db: Session, item_data: dict) -> dict:
    """Compute planned carbon + factor snapshot for one work-order item."""
    activity = db.get(Activity, item_data["activity_id"])
    product = db.get(Product, item_data["product_id"]) if item_data.get("product_id") else None

    total, status, snapshot = carbon_service.compute_carbon(
        activity_factor_value=activity.carbon_factor_value if activity else None,
        activity_factor_unit=activity.carbon_factor_unit if activity else None,
        product_factor_value=product.carbon_factor_value if product else None,
        product_factor_unit=product.carbon_factor_unit if product else None,
        surface_value=item_data.get("planned_surface_area_value"),
        surface_unit=item_data.get("planned_surface_area_unit"),
        total_product_value=item_data.get("planned_total_product_value"),
        total_product_unit=item_data.get("planned_total_product_unit"),
    )
    snapshot["carbon_status"] = status
    snapshot["activity_id"] = activity.id if activity else None
    snapshot["product_id"] = product.id if product else None
    return {
        "planned_carbon_factor_value": activity.carbon_factor_value if activity else None,
        "planned_carbon_factor_unit": activity.carbon_factor_unit if activity else None,
        "planned_carbon_kgco2e": total,
        "carbon_factor_snapshot": snapshot,
    }


def create_work_order(
    db: Session, data: dict, items: list[dict], actor: Optional[str] = None
) -> WorkOrder:
    wo = WorkOrder(
        work_order_code=generate_work_order_code(db),
        status="draft",
        created_by=actor or data.get("created_by"),
        **{k: v for k, v in data.items() if v is not None and k != "created_by"},
    )
    db.add(wo)
    db.flush()

    for item_data in items:
        carbon = _snapshot_item_carbon(db, item_data)
        item = WorkOrderItem(
            work_order_id=wo.id,
            **{k: v for k, v in item_data.items() if v is not None},
            **carbon,
        )
        db.add(item)
    db.flush()

    audit_service.log(db, entity_type="work_order", entity_id=wo.id, action="create",
                      new_values={"code": wo.work_order_code, "title": wo.title,
                                  "items": len(items)}, changed_by=actor)
    if wo.field_id or wo.lot_id:
        _timeline(db, wo, "work_order_created", f"Work order {wo.work_order_code} created", actor)
    db.flush()
    logger.info("Created work order %s with %d item(s)", wo.work_order_code, len(items))
    return wo


def duplicate_work_order(db: Session, source_id: int, actor: Optional[str] = None) -> Optional[WorkOrder]:
    """Clone a work order into a fresh draft. Carbon factors are RE-SNAPSHOT from
    the current catalog (a new plan), not copied from the source's locked values."""
    src = db.get(WorkOrder, source_id)
    if not src:
        return None
    data = {
        "title": f"{src.title} (copy)", "description": src.description,
        "field_id": src.field_id, "lot_id": src.lot_id, "zone_id": src.zone_id,
        "agave_passport_id": src.agave_passport_id, "season_id": src.season_id,
        "assigned_to_id": src.assigned_to_id, "assigned_to_email": src.assigned_to_email,
        "required_photo_evidence_count": src.required_photo_evidence_count,
        "geolocation_required": src.geolocation_required,
        "manual_note_required": src.manual_note_required,
        "weather_capture_required": src.weather_capture_required,
        "review_required": src.review_required,
    }
    items = [{
        "activity_id": it.activity_id, "product_id": it.product_id, "instructions": it.instructions,
        "planned_surface_area_value": it.planned_surface_area_value,
        "planned_surface_area_unit": it.planned_surface_area_unit,
        "planned_dose_value": it.planned_dose_value, "planned_dose_unit": it.planned_dose_unit,
        "planned_total_product_value": it.planned_total_product_value,
        "planned_total_product_unit": it.planned_total_product_unit,
        "required_photo_count": it.required_photo_count,
        "requires_geolocation": it.requires_geolocation,
        "requires_weather_snapshot": it.requires_weather_snapshot,
        "requires_manual_note": it.requires_manual_note,
    } for it in get_items(db, source_id)]
    return create_work_order(db, data, items, actor=actor)


def list_work_orders(db: Session, status: Optional[str] = None, limit: int = 200) -> list[WorkOrder]:
    stmt = select(WorkOrder).where(WorkOrder.deleted_at.is_(None))
    if status:
        stmt = stmt.where(WorkOrder.status == status)
    return list(db.execute(stmt.order_by(WorkOrder.created_at.desc()).limit(limit)).scalars().all())


def get_work_order(db: Session, work_order_id: int) -> Optional[WorkOrder]:
    return db.get(WorkOrder, work_order_id)


def get_items(db: Session, work_order_id: int) -> list[WorkOrderItem]:
    return list(
        db.execute(select(WorkOrderItem).where(WorkOrderItem.work_order_id == work_order_id))
        .scalars()
        .all()
    )


def update_work_order(db: Session, work_order_id: int, data: dict, actor: Optional[str] = None) -> Optional[WorkOrder]:
    wo = db.get(WorkOrder, work_order_id)
    if not wo:
        return None
    old = {k: getattr(wo, k) for k in data if hasattr(wo, k)}
    for k, v in data.items():
        if v is not None and hasattr(wo, k):
            setattr(wo, k, v)
    db.flush()
    audit_service.log(db, entity_type="work_order", entity_id=wo.id, action="update",
                      old_values=old, new_values=data, changed_by=actor)
    return wo


def _mint_link(wo: WorkOrder) -> dict:
    """Mint a fresh completion token for `wo`: store ONLY its SHA-256 hash + an
    expiry on the work order, and return the raw token + shareable link. The raw
    token is never persisted — the caller decides how to deliver it."""
    raw_token = secrets.token_urlsafe(32)
    wo.secure_access_token_hash = hash_token(raw_token)
    wo.secure_link_expires_at = datetime.utcnow() + timedelta(days=settings.work_order_link_expiry_days)
    link = _completion_link(raw_token)
    return {"token": raw_token, "link": link, "expires_at": wo.secure_link_expires_at}


def _completion_link(raw_token: str) -> str:
    """Build the worker completion URL for a raw token.

    Prefer the Next.js `web/` worker page when a frontend URL is configured
    (`{web_app_base_url}/complete/{token}`); otherwise fall back to the backend's
    self-contained mobile page (`{app_base_url}/work-orders/complete/{token}`),
    which works standalone with no frontend deploy.
    """
    web_base = (settings.web_app_base_url or "").rstrip("/")
    if web_base:
        return f"{web_base}/complete/{raw_token}"
    return f"{settings.app_base_url.rstrip('/')}/work-orders/complete/{raw_token}"


def generate_link(db: Session, work_order_id: int, actor: Optional[str] = None) -> Optional[dict]:
    """Generate (or refresh) a secure completion link WITHOUT sending email.

    For manual sharing (WhatsApp, QR, printed sheet). The link opens the mobile
    completion page, which shows the work order's checklist tasks and photo-upload
    fields. Generating a new link rotates the token (the previous one stops
    working). Marks the order `sent` if it was still a draft; audit-logged.
    """
    wo = db.get(WorkOrder, work_order_id)
    if not wo:
        return None
    minted = _mint_link(wo)
    if wo.status == "draft":
        wo.status = "sent"
        wo.sent_at = datetime.utcnow()
    db.flush()
    audit_service.log(db, entity_type="work_order", entity_id=wo.id, action="generate_link",
                      new_values={"expires_at": minted["expires_at"].isoformat(),
                                  "delivery": "manual"}, changed_by=actor)
    _timeline(db, wo, "work_order_link_generated",
              f"Completion link generated for {wo.work_order_code}", actor)
    db.flush()
    return {
        "work_order_id": wo.id,
        "work_order_code": wo.work_order_code,
        "link": minted["link"],
        "token": minted["token"],
        "expires_at": minted["expires_at"],
    }


def notify_correction(
    db: Session, work_order_id: int, reviewer_notes: Optional[str] = None,
    actor: Optional[str] = None,
) -> Optional[dict]:
    """Re-notify the assignee that a correction is required, with a FRESH link.

    Mints a new token (rotating any prior link) and emails the assignee a
    correction message including the reviewer's notes, so the worker can reopen
    the mobile completion page and resubmit. Audit-logged + timelined. Returns a
    result dict, ``{"error": "no_recipient"}``, or ``None`` if the order is gone.
    """
    wo = db.get(WorkOrder, work_order_id)
    if not wo:
        return None
    recipient = wo.assigned_to_email
    if not recipient and wo.assigned_to_id:
        assignee = db.get(Assignee, wo.assigned_to_id)
        recipient = assignee.email if assignee else None
    if not recipient:
        return {"error": "no_recipient"}

    minted = _mint_link(wo)
    location = " / ".join(str(x) for x in (wo.field_id, wo.lot_id, wo.zone_id) if x) or "n/a"
    subject = "Agave Field Work Order — Correction Requested"
    body = (
        "A reviewer has requested a correction on your work order.\n\n"
        f"Title: {wo.title}\n"
        f"Field / Lot / Zone: {location}\n"
        + (f"Reviewer notes: {reviewer_notes}\n" if reviewer_notes else "")
        + f"\nPlease review and resubmit:\n{minted['link']}\n"
    )
    delivered, provider = email_client.send_email(recipient, subject, body)
    db.flush()
    audit_service.log(db, entity_type="work_order", entity_id=wo.id, action="notify_correction",
                      new_values={"recipient": recipient, "provider": provider,
                                  "delivered": delivered}, changed_by=actor, reason=reviewer_notes)
    _timeline(db, wo, "correction_link_sent", f"Correction link sent to {recipient}", actor)
    db.flush()
    return {
        "work_order_id": wo.id,
        "recipient": recipient,
        "provider": provider,
        "delivered": delivered,
        "link": minted["link"],
        "token": minted["token"],
        "expires_at": minted["expires_at"],
    }


def send_work_order(db: Session, work_order_id: int, actor: Optional[str] = None) -> Optional[dict]:
    """Generate token, email the assignee, mark sent. Returns a result dict or None."""
    wo = db.get(WorkOrder, work_order_id)
    if not wo:
        return None

    recipient = wo.assigned_to_email
    if not recipient and wo.assigned_to_id:
        assignee = db.get(Assignee, wo.assigned_to_id)
        recipient = assignee.email if assignee else None
    if not recipient:
        return {"error": "no_recipient"}

    minted = _mint_link(wo)
    raw_token = minted["token"]
    link = minted["link"]

    location = " / ".join(str(x) for x in (wo.field_id, wo.lot_id, wo.zone_id) if x) or "n/a"
    subject = "New Agave Field Work Order Assigned"
    body = (
        "You have been assigned a new Agave Field work order.\n\n"
        f"Title: {wo.title}\n"
        f"Field / Lot / Zone: {location}\n"
        f"Due date: {wo.due_date or 'n/a'}\n\n"
        f"Open checklist:\n{link}\n"
    )
    delivered, provider = email_client.send_email(recipient, subject, body)

    wo.sent_at = datetime.utcnow()
    wo.status = "sent"
    db.flush()
    audit_service.log(db, entity_type="work_order", entity_id=wo.id, action="send_email",
                      new_values={"recipient": recipient, "provider": provider,
                                  "delivered": delivered}, changed_by=actor)
    _timeline(db, wo, "work_order_sent", f"Work order {wo.work_order_code} sent to {recipient}", actor)
    db.flush()
    return {
        "work_order_id": wo.id,
        "recipient": recipient,
        "provider": provider,
        "delivered": delivered,
        "link": link,            # returned for dev/console; not stored in plaintext
        "token": raw_token,      # caller decides exposure; only the hash is persisted
        "expires_at": wo.secure_link_expires_at,
    }


# Statuses past the point of no return: work is already submitted/closed, so the
# order can no longer be cancelled (audit integrity — history is preserved).
_TERMINAL_STATUSES = {"submitted", "approved", "completed", "cancelled"}


def cancel_work_order(db: Session, work_order_id: int, actor: Optional[str] = None) -> Optional[dict]:
    """Cancel an open work order and invalidate any outstanding completion link.

    Allowed while the order is still open (draft/scheduled/sent/in_progress).
    Refused once it has been submitted or closed. Returns a small result dict,
    ``{"error": "not_cancellable"}`` for a terminal order, or None when missing.
    """
    wo = db.get(WorkOrder, work_order_id)
    if not wo or wo.deleted_at is not None:
        return None
    if wo.status in _TERMINAL_STATUSES:
        return {"error": "not_cancellable", "status": wo.status}
    old_status = wo.status
    wo.status = "cancelled"
    # Kill any live completion link so a worker can't submit against a dead order.
    wo.secure_access_token_hash = None
    wo.secure_link_expires_at = None
    db.flush()
    audit_service.log(db, entity_type="work_order", entity_id=wo.id, action="cancel",
                      old_values={"status": old_status}, new_values={"status": "cancelled"},
                      changed_by=actor)
    _timeline(db, wo, "work_order_cancelled", f"Work order {wo.work_order_code} cancelled", actor)
    db.flush()
    return {"work_order_id": wo.id, "status": "cancelled"}


def find_by_token(db: Session, raw_token: str) -> Optional[WorkOrder]:
    """Resolve a (still-valid) work order from a raw completion token."""
    th = hash_token(raw_token)
    wo = db.execute(
        select(WorkOrder).where(WorkOrder.secure_access_token_hash == th)
    ).scalars().first()
    if not wo:
        return None
    if wo.secure_link_expires_at and wo.secure_link_expires_at < datetime.utcnow():
        return None
    return wo


def _timeline(db: Session, wo: WorkOrder, event_type: str, title: str, actor: Optional[str]) -> None:
    entity_type = "lot" if wo.lot_id else "field"
    entity_id = wo.lot_id or wo.field_id
    if not entity_id:
        return
    db.add(TimelineEvent(
        entity_type=entity_type, entity_id=entity_id, event_type=event_type,
        title=title, event_datetime=datetime.utcnow(), related_work_order_id=wo.id,
        created_by=actor,
    ))
