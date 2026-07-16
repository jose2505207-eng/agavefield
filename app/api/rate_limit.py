"""Rate-limit helpers for public endpoints (Phase 2).

Public (session-less) endpoints — completion page resolution, photo upload,
invite validate/accept, password-reset, tenant registration — are protected by
the DB-backed sliding-window limiter. These helpers keep the call sites terse
and consistent (client-IP extraction + a 429 with Retry-After).
"""
from __future__ import annotations

from fastapi import HTTPException, Request
from sqlalchemy.orm import Session

from app.services import rate_limit_service


def client_ip(request: Request) -> str:
    """Trusted client IP for rate-limit keying.

    Behind a proxy the LEFTMOST ``X-Forwarded-For`` value is client-supplied and
    therefore spoofable — rotating it would mint a fresh limit bucket per
    request. So we prefer platform headers the client cannot forge
    (``x-vercel-forwarded-for`` / ``x-real-ip``, set by Vercel to the real
    connecting IP), then fall back to the RIGHTMOST XFF hop (added by the last
    trusted proxy), then the socket peer.
    """
    for header in ("x-vercel-forwarded-for", "x-real-ip"):
        val = request.headers.get(header)
        if val and val.strip():
            return val.strip()
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        hops = [h.strip() for h in fwd.split(",") if h.strip()]
        if hops:
            return hops[-1]  # rightmost = added by the trusted edge, not the client
    return request.client.host if request.client else "unknown"


def enforce(
    db: Session,
    request: Request,
    *,
    scope: str,
    limit: int,
    window_seconds: int,
    extra_key: str = "",
) -> None:
    """Record a hit and raise 429 if ``scope`` exceeds ``limit`` for this key.

    The bucket key is ``scope:ip[:extra_key]`` — pass ``extra_key`` (e.g. a
    work-order token) to isolate limits per resource in addition to per IP.
    """
    ip = client_ip(request)
    bucket = f"{scope}:{ip}" + (f":{extra_key}" if extra_key else "")
    result = rate_limit_service.check_and_record(
        db, bucket, limit=limit, window_seconds=window_seconds
    )
    # Commit the recorded hit NOW so it survives regardless of what the handler
    # does next: many rate-limited endpoints are GETs (completion page/data,
    # invite validate) that never commit, and even the upload/submit POSTs may
    # raise (415/413/400) before their own commit — the session would otherwise
    # roll the hit back on close and the limit would never engage across
    # requests. enforce() is always the FIRST DB operation in its handler, so
    # nothing half-done is committed here.
    db.commit()
    if not result.allowed:
        raise HTTPException(
            429,
            "Too many requests. Please slow down and try again shortly.",
            headers={"Retry-After": str(result.retry_after)},
        )
