"""Photo evidence upload + listing. Photos are stored in real object storage
(S3/Supabase) via the existing image_service; only metadata lives in the DB."""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.rate_limit import enforce as rate_enforce
from app.api.rbac import require_tenant, tenant_context
from app.config import settings
from app.db import get_db
from app.models.operations import PhotoEvidence, WorkOrderItem
from app.services import image_service, work_order_service
from app.services.tenancy import TenantContext

logger = logging.getLogger("agave.api.photos")
router = APIRouter(prefix="/api/photos", tags=["photos"])


@router.post("/upload", status_code=201)
async def upload_photo(
    request: Request,
    token: str = Form(...),
    file: UploadFile = File(...),
    work_order_item_id: Optional[int] = Form(None),
    gps_latitude: Optional[float] = Form(None),
    gps_longitude: Optional[float] = Form(None),
    gps_accuracy: Optional[float] = Form(None),
    gps_source: str = Form("device"),
    captured_at: Optional[str] = Form(None),
    manual_note: Optional[str] = Form(None),
    db: Session = Depends(get_db),
):
    """Worker uploads a photo from the mobile page using their work-order token."""
    # Keyed by IP only (not the token) so per-IP upload floods are capped
    # regardless of which token(s) the abuser presents.
    rate_enforce(
        db, request, scope="photo_upload",
        limit=settings.photo_upload_rate_limit,
        window_seconds=settings.rate_limit_window_seconds,
    )
    wo = work_order_service.find_by_token(db, token)
    if not wo:
        raise HTTPException(403, "Invalid or expired link")

    # Upload hardening (Phase 2): content-type allowlist, size cap, and a
    # decode → strip-metadata → re-encode pass so stored evidence can never be
    # a polyglot/malicious file and never carries EXIF GPS.
    if (file.content_type or "").lower() not in image_service.ALLOWED_UPLOAD_TYPES:
        raise HTTPException(415, "Unsupported image type")
    # Fast reject via Content-Length before buffering the body (cheap DoS guard;
    # the post-read length check below is the authoritative one).
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > settings.max_upload_bytes:
        raise HTTPException(413, "Image too large")
    data = await file.read()
    if not data:
        raise HTTPException(400, "Empty file")
    if len(data) > settings.max_upload_bytes:
        raise HTTPException(413, "Image too large")
    try:
        data = image_service.sanitize_image(data)
    except image_service.InvalidImageError:
        raise HTTPException(400, "File is not a valid image")
    stored = image_service.store_image_bytes(data, ext="jpg")

    if not gps_latitude:
        gps_source = "unavailable"
    captured = None
    if captured_at:
        try:
            captured = datetime.fromisoformat(captured_at.replace("Z", "+00:00"))
        except ValueError:
            captured = None

    # A client-supplied item id must belong to THIS work order (data integrity;
    # cross-WO/cross-org references are dropped, not stored).
    if work_order_item_id is not None:
        item = db.get(WorkOrderItem, work_order_item_id)
        if item is None or item.work_order_id != wo.id:
            work_order_item_id = None

    photo = PhotoEvidence(
        file_url=stored.image_url, thumbnail_url=stored.thumbnail_url,
        organization_id=wo.organization_id,  # token flow inherits the WO's tenant
        work_order_id=wo.id, work_order_item_id=work_order_item_id,
        field_id=wo.field_id, lot_id=wo.lot_id, zone_id=wo.zone_id,
        agave_passport_id=wo.agave_passport_id,
        gps_latitude=gps_latitude, gps_longitude=gps_longitude, gps_accuracy=gps_accuracy,
        gps_source=gps_source, captured_at=captured or datetime.utcnow(),
        uploaded_by=None, manual_note=manual_note,
    )
    db.add(photo)
    db.commit()
    db.refresh(photo)
    return {"id": photo.id, "file_url": photo.file_url, "thumbnail_url": photo.thumbnail_url,
            "gps_source": photo.gps_source}


@router.get("", dependencies=[Depends(require_tenant)])
def list_photos(work_order_id: Optional[int] = None, execution_record_id: Optional[int] = None,
                lot_id: Optional[int] = None, limit: int = Query(200, le=500),
                db: Session = Depends(get_db),
                ctx: TenantContext = Depends(tenant_context)):
    stmt = select(PhotoEvidence).where(PhotoEvidence.organization_id == ctx.organization_id)
    if work_order_id:
        stmt = stmt.where(PhotoEvidence.work_order_id == work_order_id)
    if execution_record_id:
        stmt = stmt.where(PhotoEvidence.execution_record_id == execution_record_id)
    if lot_id:
        stmt = stmt.where(PhotoEvidence.lot_id == lot_id)
    rows = db.execute(stmt.order_by(PhotoEvidence.uploaded_at.desc()).limit(limit)).scalars().all()
    return [
        {"id": p.id, "file_url": p.file_url, "thumbnail_url": p.thumbnail_url,
         "work_order_id": p.work_order_id, "execution_record_id": p.execution_record_id,
         "gps_latitude": p.gps_latitude, "gps_longitude": p.gps_longitude,
         "gps_source": p.gps_source, "captured_at": p.captured_at, "manual_note": p.manual_note}
        for p in rows
    ]
