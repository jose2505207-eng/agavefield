"""Work-order lifecycle: create (with locked carbon snapshots) and secure send.

Carbon factors are copied onto each WorkOrderItem at creation time as an
immutable snapshot — later catalog changes never mutate existing work orders.
Sending generates a random token, stores only its SHA-256 hash, and emails the
assignee a tokenized completion link. Every action is audit-logged.

Tenancy (Phase 1): every admin-side function takes a required keyword-only
``organization_id`` — reads filter by it, inserts set it, and by-id lookups
return ``None`` on a cross-org id so the API answers 404 (cross-org rows must
look nonexistent, never 403). Worker token flows inherit the org from the
parent WorkOrder row.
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
    WorkOrderAssignee,
    WorkOrderItem,
)
from app.services import audit_service, carbon_service, work_order_state

logger = logging.getLogger("agave.workorder")


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def generate_work_order_code(db: Session) -> str:
    # Codes are globally unique (DB constraint), so the counter stays global.
    year = datetime.utcnow().year
    count = db.scalar(
        select(func.count(WorkOrder.id)).where(WorkOrder.work_order_code.like(f"WO-{year}-%"))
    ) or 0
    return f"WO-{year}-{count + 1:04d}"


def _get_scoped(db: Session, model, pk: int, organization_id: int):
    """Fetch by pk, then verify tenant. Cross-org ids look nonexistent (None)."""
    obj = db.get(model, pk)
    if obj is None or obj.organization_id != organization_id:
        return None
    return obj


def _snapshot_item_carbon(db: Session, item_data: dict, *, organization_id: int) -> dict:
    """Compute planned carbon + factor snapshot for one work-order item.

    Catalog rows from another tenant are treated as absent — a crafted
    cross-org activity/product id never leaks another org's factors.
    """
    activity = _get_scoped(db, Activity, item_data["activity_id"], organization_id)
    product = (
        _get_scoped(db, Product, item_data["product_id"], organization_id)
        if item_data.get("product_id") else None
    )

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


def _resolve_recipients(
    db: Session, assignee_ids: list[int], *, organization_id: int
) -> list[tuple[Optional[int], str, Optional[str]]]:
    """Map assignee ids to (assignee_id, email, full_name), skipping unknown/empty.

    Cross-org assignee ids are skipped like unknown ids.
    """
    out: list[tuple[Optional[int], str, Optional[str]]] = []
    seen: set[str] = set()
    for aid in assignee_ids:
        a = _get_scoped(db, Assignee, aid, organization_id)
        if not a or not a.email or a.email in seen:
            continue
        seen.add(a.email)
        out.append((a.id, a.email, a.full_name))
    return out


def sync_assignees(db: Session, wo: WorkOrder, assignee_ids: Optional[list[int]]) -> None:
    """Replace a work order's recipient set from a list of assignee ids.

    Also mirrors the first recipient onto the legacy ``assigned_to_id`` /
    ``assigned_to_email`` columns so existing send/completion logic keeps working.
    Passing None leaves recipients untouched; passing [] clears them.
    """
    if assignee_ids is None:
        return
    # Drop existing rows, then re-add (small sets; simplest correct approach).
    for existing in db.execute(
        select(WorkOrderAssignee).where(WorkOrderAssignee.work_order_id == wo.id)
    ).scalars().all():
        db.delete(existing)
    db.flush()
    recipients = _resolve_recipients(db, assignee_ids, organization_id=wo.organization_id)
    for aid, email, _name in recipients:
        db.add(WorkOrderAssignee(work_order_id=wo.id, assignee_id=aid, email=email))
    # Mirror the primary (first) recipient onto the legacy single columns.
    if recipients:
        wo.assigned_to_id = recipients[0][0]
        wo.assigned_to_email = recipients[0][1]
    else:
        wo.assigned_to_id = None
        wo.assigned_to_email = None
    db.flush()


def get_assignees(db: Session, work_order_id: int, *, organization_id: int) -> list[dict]:
    """Return all recipients of a work order as {assignee_id, email, full_name}.

    Falls back to the legacy single column for orders created before multi-assignee
    support so older rows still render a recipient.
    """
    wo = _get_scoped(db, WorkOrder, work_order_id, organization_id)
    if not wo:
        return []
    rows = db.execute(
        select(WorkOrderAssignee).where(WorkOrderAssignee.work_order_id == wo.id)
    ).scalars().all()
    if rows:
        result = []
        for r in rows:
            name = None
            if r.assignee_id:
                a = db.get(Assignee, r.assignee_id)
                name = a.full_name if a else None
            result.append({"assignee_id": r.assignee_id, "email": r.email, "full_name": name})
        return result
    if wo.assigned_to_email:
        name = None
        if wo.assigned_to_id:
            a = db.get(Assignee, wo.assigned_to_id)
            name = a.full_name if a else None
        return [{"assignee_id": wo.assigned_to_id, "email": wo.assigned_to_email, "full_name": name}]
    return []


class WorkOrderValidationError(Exception):
    """Client-fixable problem with a work-order payload (route answers 400)."""


def _apply_planting_context(db: Session, data: dict, *, organization_id: int) -> None:
    """Validate ``planting_id`` and reconcile location fields against it.

    Rules (multi-crop Phase 1):
    - The planting must exist, belong to the caller's org, and be planned/active.
    - If the payload supplies a lot/field/season that CONFLICTS with the
      planting's, reject (400) — silent overwrites hide data-entry mistakes.
    - Any location field the payload omits is DERIVED from the planting.
    Crop identity is never taken from AgavePassport for this path.
    """
    planting_id = data.get("planting_id")
    if planting_id is None:
        return
    from app.services import planting_service

    try:
        planting = planting_service.resolve_for_work_order(
            db, planting_id, organization_id=organization_id
        )
    except planting_service.PlantingError as exc:
        raise WorkOrderValidationError(str(exc))

    # (payload key on WorkOrder) -> planting attribute
    for wo_key, planting_attr in (("lot_id", "lot_id"), ("field_id", "farm_id"),
                                  ("season_id", "season_id")):
        planting_value = getattr(planting, planting_attr)
        supplied = data.get(wo_key)
        if supplied is not None and planting_value is not None and supplied != planting_value:
            raise WorkOrderValidationError(
                f"{wo_key}={supplied} conflicts with the selected planting "
                f"({wo_key}={planting_value}); leave it blank to inherit from the planting"
            )
        if supplied is None and planting_value is not None:
            data[wo_key] = planting_value


def _validate_location_refs(db: Session, data: dict, *, organization_id: int) -> None:
    """Drop location/season FKs that don't belong to the caller's org.

    A planted cross-org id (field/lot/zone/passport/season) must behave exactly
    like a nonexistent one — otherwise downstream label lookups (carbon
    by-lot/by-field, passports) could disclose another tenant's names.
    """
    from app.models.database import AgavePassport, Farm, FieldZone, Lot
    from app.models.operations import Season

    for key, model in (
        ("field_id", Farm),
        ("lot_id", Lot),
        ("zone_id", FieldZone),
        ("agave_passport_id", AgavePassport),
        ("season_id", Season),
    ):
        ref_id = data.get(key)
        if ref_id is None:
            continue
        row = db.get(model, ref_id)
        if row is None or row.organization_id != organization_id:
            data[key] = None


def create_work_order(
    db: Session, data: dict, items: list[dict], actor: Optional[str] = None,
    *, organization_id: int, actor_user_id: Optional[int] = None,
    validate_planting: bool = True,
) -> WorkOrder:
    assignee_ids = data.pop("assignee_ids", None)
    outcome_data = data.pop("outcome", None)  # optional Field Outcomes spec
    data.pop("organization_id", None)  # never trust client-supplied org
    if validate_planting:
        _apply_planting_context(db, data, organization_id=organization_id)
    _validate_location_refs(db, data, organization_id=organization_id)
    wo = WorkOrder(
        work_order_code=generate_work_order_code(db),
        status="draft",
        created_by=actor or data.get("created_by"),
        organization_id=organization_id,
        **{k: v for k, v in data.items() if v is not None and k != "created_by"},
    )
    db.add(wo)
    db.flush()
    sync_assignees(db, wo, assignee_ids)

    for item_data in items:
        carbon = _snapshot_item_carbon(db, item_data, organization_id=organization_id)
        item = WorkOrderItem(
            work_order_id=wo.id,
            organization_id=organization_id,
            **{k: v for k, v in item_data.items() if v is not None},
            **carbon,
        )
        db.add(item)
    db.flush()

    if outcome_data:
        from app.services import outcome_service

        outcome_service.create_spec(
            db, wo.id, dict(outcome_data), organization_id=organization_id,
            actor=actor, actor_user_id=actor_user_id,
        )
    audit_service.log(db, entity_type="work_order", entity_id=wo.id, action="create",
                      new_values={"code": wo.work_order_code, "title": wo.title,
                                  "items": len(items)},
                      organization_id=organization_id, changed_by=actor,
                      changed_by_user_id=actor_user_id)
    if wo.field_id or wo.lot_id:
        _timeline(db, wo, "work_order_created", f"Work order {wo.work_order_code} created", actor)
    db.flush()
    logger.info("Created work order %s with %d item(s)", wo.work_order_code, len(items))
    return wo


def duplicate_work_order(
    db: Session, source_id: int, actor: Optional[str] = None,
    *, organization_id: int, actor_user_id: Optional[int] = None,
) -> Optional[WorkOrder]:
    """Clone a work order into a fresh draft. Carbon factors are RE-SNAPSHOT from
    the current catalog (a new plan), not copied from the source's locked values."""
    src = _get_scoped(db, WorkOrder, source_id, organization_id)
    if not src:
        return None
    # Carry over all recipients (association rows), not just the legacy primary.
    src_assignee_ids = [
        a["assignee_id"]
        for a in get_assignees(db, source_id, organization_id=organization_id)
        if a["assignee_id"]
    ]
    data = {
        "title": f"{src.title} (copy)", "description": src.description,
        "field_id": src.field_id, "lot_id": src.lot_id, "zone_id": src.zone_id,
        "agave_passport_id": src.agave_passport_id, "season_id": src.season_id,
        "planting_id": src.planting_id,
        "assigned_to_id": src.assigned_to_id, "assigned_to_email": src.assigned_to_email,
        "assignee_ids": src_assignee_ids or None,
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
    } for it in get_items(db, source_id, organization_id=organization_id)]
    # A copy carries the source's planting_id verbatim; skip open-status
    # re-validation so a WO can still be duplicated after its planting closed.
    return create_work_order(db, data, items, actor=actor,
                             organization_id=organization_id, actor_user_id=actor_user_id,
                             validate_planting=False)


def list_work_orders(
    db: Session, status: Optional[str] = None, limit: int = 200,
    *, organization_id: int,
) -> list[WorkOrder]:
    stmt = select(WorkOrder).where(
        WorkOrder.deleted_at.is_(None),
        WorkOrder.organization_id == organization_id,
    )
    if status:
        stmt = stmt.where(WorkOrder.status == status)
    return list(db.execute(stmt.order_by(WorkOrder.created_at.desc()).limit(limit)).scalars().all())


def get_work_order(db: Session, work_order_id: int, *, organization_id: int) -> Optional[WorkOrder]:
    return _get_scoped(db, WorkOrder, work_order_id, organization_id)


def get_items(db: Session, work_order_id: int, *, organization_id: int) -> list[WorkOrderItem]:
    return list(
        db.execute(
            select(WorkOrderItem).where(
                WorkOrderItem.work_order_id == work_order_id,
                WorkOrderItem.organization_id == organization_id,
            )
        )
        .scalars()
        .all()
    )


def update_work_order(
    db: Session, work_order_id: int, data: dict, actor: Optional[str] = None,
    *, organization_id: int, actor_user_id: Optional[int] = None,
) -> Optional[WorkOrder]:
    wo = _get_scoped(db, WorkOrder, work_order_id, organization_id)
    if not wo:
        return None
    assignee_ids = data.pop("assignee_ids", None)
    data.pop("organization_id", None)  # tenant is immutable
    _apply_planting_context(db, data, organization_id=organization_id)
    _validate_location_refs(db, data, organization_id=organization_id)
    old = {k: getattr(wo, k) for k in data if hasattr(wo, k)}
    for k, v in data.items():
        if v is not None and hasattr(wo, k):
            setattr(wo, k, v)
    # sync_assignees also mirrors the primary onto assigned_to_* — do it after the
    # direct field copy so an explicit assignee list wins over a stale single value.
    sync_assignees(db, wo, assignee_ids)
    db.flush()
    audit_service.log(db, entity_type="work_order", entity_id=wo.id, action="update",
                      old_values=old, new_values=data,
                      organization_id=organization_id, changed_by=actor,
                      changed_by_user_id=actor_user_id)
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


def generate_link(
    db: Session, work_order_id: int, actor: Optional[str] = None,
    *, organization_id: int, actor_user_id: Optional[int] = None,
) -> Optional[dict]:
    """Generate (or refresh) a secure completion link WITHOUT sending email.

    For manual sharing (WhatsApp, QR, printed sheet). The link opens the mobile
    completion page, which shows the work order's checklist tasks and photo-upload
    fields. Generating a new link rotates the token (the previous one stops
    working). Marks the order `sent` if it was still a draft; audit-logged.
    """
    wo = _get_scoped(db, WorkOrder, work_order_id, organization_id)
    if not wo:
        return None
    minted = _mint_link(wo)
    if wo.status == "draft":
        work_order_state.record(db, wo, "sent", actor=actor, source="standalone")
        wo.sent_at = datetime.utcnow()
    db.flush()
    audit_service.log(db, entity_type="work_order", entity_id=wo.id, action="generate_link",
                      new_values={"expires_at": minted["expires_at"].isoformat(),
                                  "delivery": "manual"},
                      organization_id=organization_id, changed_by=actor,
                      changed_by_user_id=actor_user_id)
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
    *, organization_id: int, actor_user_id: Optional[int] = None,
) -> Optional[dict]:
    """Re-notify the assignee that a correction is required, with a FRESH link.

    Mints a new token (rotating any prior link) and emails the assignee a
    correction message including the reviewer's notes, so the worker can reopen
    the mobile completion page and resubmit. Audit-logged + timelined. Returns a
    result dict, ``{"error": "no_recipient"}``, or ``None`` if the order is gone.
    """
    wo = _get_scoped(db, WorkOrder, work_order_id, organization_id)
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
                                  "delivered": delivered},
                      organization_id=organization_id, changed_by=actor,
                      changed_by_user_id=actor_user_id, reason=reviewer_notes)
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


def send_work_order(
    db: Session, work_order_id: int, actor: Optional[str] = None,
    *, organization_id: int, actor_user_id: Optional[int] = None,
) -> Optional[dict]:
    """Mint one shared completion link and email it to every recipient.

    Marks the order ``sent``. The result reports per-recipient delivery so the
    caller can surface partial/failed delivery (e.g. an unverified email domain)
    and always includes the link so the admin can share it manually as a fallback.
    """
    wo = _get_scoped(db, WorkOrder, work_order_id, organization_id)
    if not wo:
        return None

    recipients = [r["email"] for r in get_assignees(db, wo.id, organization_id=organization_id)]
    if not recipients:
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

    results: list[dict] = []
    provider = None
    for recipient in recipients:
        delivered, provider = email_client.send_email(recipient, subject, body)
        results.append({"email": recipient, "delivered": bool(delivered)})

    wo.sent_at = datetime.utcnow()
    work_order_state.record(db, wo, "sent", actor=actor, source="standalone")
    db.flush()
    audit_service.log(db, entity_type="work_order", entity_id=wo.id, action="send_email",
                      new_values={"recipients": results, "provider": provider},
                      organization_id=organization_id, changed_by=actor,
                      changed_by_user_id=actor_user_id)
    delivered_to = [r["email"] for r in results if r["delivered"]]
    _timeline(db, wo, "work_order_sent",
              f"Work order {wo.work_order_code} sent to {', '.join(recipients)}"
              + ("" if len(delivered_to) == len(recipients)
                 else f" (delivered to {len(delivered_to)}/{len(recipients)})"), actor)
    db.flush()
    return {
        "work_order_id": wo.id,
        "recipients": results,
        "recipient": recipients[0],  # legacy single field (first recipient)
        "provider": provider,
        "delivered": bool(delivered_to),          # true if at least one delivered
        "all_delivered": len(delivered_to) == len(recipients),
        "link": link,            # always returned so the admin can share manually
        "token": raw_token,      # only the hash is persisted
        "expires_at": wo.secure_link_expires_at,
    }


# Statuses past the point of no return: work is already submitted/closed, so the
# order can no longer be cancelled (audit integrity — history is preserved).
_TERMINAL_STATUSES = {"submitted", "approved", "completed", "cancelled"}


def cancel_work_order(
    db: Session, work_order_id: int, actor: Optional[str] = None,
    *, organization_id: int, actor_user_id: Optional[int] = None,
) -> Optional[dict]:
    """Cancel an open work order and invalidate any outstanding completion link.

    Allowed while the order is still open (draft/scheduled/sent/in_progress).
    Refused once it has been submitted or closed. Returns a small result dict,
    ``{"error": "not_cancellable"}`` for a terminal order, or None when missing.
    """
    wo = _get_scoped(db, WorkOrder, work_order_id, organization_id)
    if not wo or wo.deleted_at is not None:
        return None
    if wo.status in _TERMINAL_STATUSES:
        return {"error": "not_cancellable", "status": wo.status}
    old_status = wo.status
    work_order_state.record(db, wo, "cancelled", actor=actor, source="standalone")
    # Kill any live completion link so a worker can't submit against a dead order.
    wo.secure_access_token_hash = None
    wo.secure_link_expires_at = None
    db.flush()
    audit_service.log(db, entity_type="work_order", entity_id=wo.id, action="cancel",
                      old_values={"status": old_status}, new_values={"status": "cancelled"},
                      organization_id=organization_id, changed_by=actor,
                      changed_by_user_id=actor_user_id)
    _timeline(db, wo, "work_order_cancelled", f"Work order {wo.work_order_code} cancelled", actor)
    db.flush()
    return {"work_order_id": wo.id, "status": "cancelled"}


def find_by_token(db: Session, raw_token: str) -> Optional[WorkOrder]:
    """Resolve a (still-valid) work order from a raw completion token.

    Token-authorized (public worker flow): the returned row carries the
    ``organization_id`` that all records created from it must inherit.
    """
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
        organization_id=wo.organization_id,
        created_by=actor,
    ))
