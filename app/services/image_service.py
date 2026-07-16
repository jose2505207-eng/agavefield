"""Image intake: fetch bytes, generate a thumbnail, persist both.

Pillow is used for thumbnails when available; if it is missing we still store
the original and reuse it as the thumbnail so the flow never hard-fails.
"""
from __future__ import annotations

import io
import logging
import uuid
from dataclasses import dataclass
from typing import Optional

import httpx

from app.integrations.storage_client import get_storage_client

logger = logging.getLogger("agave.image")

THUMBNAIL_SIZE = (480, 480)
# Full-size cap for re-encoded uploads (keeps stored evidence reasonable).
MAX_IMAGE_SIZE = (2560, 2560)
# Content types accepted from worker uploads. Limited to formats Pillow can
# decode without extra plugins — HEIC/HEIF are excluded (they would pass the
# allowlist then fail sanitize_image). Modern phone browsers upload JPEG anyway.
ALLOWED_UPLOAD_TYPES = {"image/jpeg", "image/jpg", "image/png", "image/webp"}


@dataclass
class StoredImage:
    image_url: str
    thumbnail_url: str


class InvalidImageError(ValueError):
    """Raised when uploaded bytes are not a decodable image."""


def sanitize_image(data: bytes) -> bytes:
    """Decode → strip metadata → re-encode as JPEG (Phase 2 upload hardening).

    Defends against polyglot/malicious files and strips EXIF (incl. GPS) that a
    worker's camera embeds — location is captured explicitly via the form, not
    smuggled in metadata. Pillow is required; if it is missing this FAILS CLOSED
    (rejects the upload) rather than storing un-sanitized bytes — this is a
    security boundary, not a best-effort thumbnail."""
    try:
        from PIL import Image
    except ImportError:  # pragma: no cover - Pillow is a declared dependency
        raise InvalidImageError("image processing unavailable")
    try:
        img = Image.open(io.BytesIO(data))
        img.verify()  # detect truncated/malformed data before decoding
        img = Image.open(io.BytesIO(data))  # reopen: verify() consumes the file
        img = img.convert("RGB")
        img.thumbnail(MAX_IMAGE_SIZE)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=85)  # no exif= → metadata dropped
        return buf.getvalue()
    except InvalidImageError:
        raise
    except Exception as exc:
        raise InvalidImageError(str(exc)) from exc


def _make_thumbnail(data: bytes) -> Optional[bytes]:
    try:
        from PIL import Image
    except ImportError:  # pragma: no cover
        logger.warning("Pillow not installed; skipping thumbnail generation")
        return None
    try:
        img = Image.open(io.BytesIO(data))
        img = img.convert("RGB")
        img.thumbnail(THUMBNAIL_SIZE)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=82)
        return buf.getvalue()
    except Exception as exc:
        logger.warning("Thumbnail generation failed: %s", exc)
        return None


def store_image_bytes(data: bytes, ext: str = "jpg") -> StoredImage:
    storage = get_storage_client()
    name = uuid.uuid4().hex
    image_url = storage.save(data, f"images/{name}.{ext}", content_type="image/jpeg")

    thumb = _make_thumbnail(data)
    if thumb is not None:
        thumbnail_url = storage.save(
            thumb, f"thumbnails/{name}.jpg", content_type="image/jpeg"
        )
    else:
        thumbnail_url = image_url
    return StoredImage(image_url=image_url, thumbnail_url=thumbnail_url)


def store_image_from_url(url: str, timeout: float = 30.0) -> StoredImage:
    """Download a remote image (e.g. a Telegram file URL) and store it."""
    with httpx.Client(timeout=timeout) as client:
        resp = client.get(url)
        resp.raise_for_status()
        data = resp.content
    ext = "jpg"
    ctype = resp.headers.get("content-type", "")
    if "png" in ctype:
        ext = "png"
    return store_image_bytes(data, ext=ext)
