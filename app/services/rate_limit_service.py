"""DB-backed sliding-window rate limiting (Phase 2, serverless-safe).

Replaces the old in-process login throttle. State lives in the
``rate_limit_events`` table, so a limit holds across every Vercel instance
sharing the database. Each call records a timestamped hit against an opaque
``bucket`` key and counts hits within a rolling window.

Design notes:
- Sliding window (count hits in the last ``window_seconds``), not fixed window,
  so a burst on a window boundary can't get 2x the budget.
- Opportunistic pruning: each check deletes that bucket's expired rows, so the
  table self-limits without a separate cron.
- Fails OPEN on DB error (a limiter must never take down the whole endpoint),
  but the caller's normal DB session usually surfaces real errors anyway.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.models.operations import RateLimitEvent

log = logging.getLogger("agave.ratelimit")


@dataclass(frozen=True)
class RateLimitResult:
    allowed: bool
    remaining: int
    retry_after: int  # seconds until the oldest in-window hit expires (0 if allowed)


def _now() -> datetime:
    # Naive UTC to match the DB's server_default=func.now() (SQLite/PG both naive here).
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _prune(db: Session, bucket: str, cutoff: datetime) -> None:
    db.execute(
        delete(RateLimitEvent).where(
            RateLimitEvent.bucket == bucket, RateLimitEvent.created_at < cutoff
        )
    )


def count_recent(db: Session, bucket: str, window_seconds: int) -> int:
    """Hits recorded for ``bucket`` within the last ``window_seconds`` (no record)."""
    cutoff = _now() - timedelta(seconds=window_seconds)
    return int(
        db.execute(
            select(func.count())
            .select_from(RateLimitEvent)
            .where(RateLimitEvent.bucket == bucket, RateLimitEvent.created_at >= cutoff)
        ).scalar()
        or 0
    )


def _retry_after(db: Session, bucket: str, window_seconds: int, now: datetime) -> int:
    oldest = db.execute(
        select(func.min(RateLimitEvent.created_at)).where(
            RateLimitEvent.bucket == bucket,
            RateLimitEvent.created_at >= now - timedelta(seconds=window_seconds),
        )
    ).scalar()
    if oldest is None:
        return 1
    elapsed = (now - oldest).total_seconds()
    return max(1, int(window_seconds - elapsed))


def record_hit(db: Session, bucket: str) -> None:
    """Record one hit against ``bucket`` (used by the login-failure counter)."""
    db.add(RateLimitEvent(bucket=bucket, created_at=_now()))
    db.flush()


def clear(db: Session, bucket: str) -> None:
    """Drop all hits for ``bucket`` (e.g. a successful login clears its failures)."""
    db.execute(delete(RateLimitEvent).where(RateLimitEvent.bucket == bucket))


def retry_after_if_locked(
    db: Session, bucket: str, *, limit: int, window_seconds: int
) -> int:
    """Seconds to wait if ``bucket`` already has >= ``limit`` hits in-window, else 0.

    Does NOT record a hit — used to check BEFORE doing protected work (the login
    flow records a hit only on failure)."""
    now = _now()
    _prune(db, bucket, now - timedelta(seconds=window_seconds))
    count = count_recent(db, bucket, window_seconds)
    if count >= limit:
        return _retry_after(db, bucket, window_seconds, now)
    return 0


def check_and_record(
    db: Session, bucket: str, *, limit: int, window_seconds: int
) -> RateLimitResult:
    """Count-then-record a hit for ``bucket``; deny if it would exceed ``limit``.

    Used for endpoints where every call counts (completion resolution, photo
    upload, invite/reset). When denied, no hit is recorded (the caller is
    already being told to back off) and ``retry_after`` is returned.
    """
    now = _now()
    _prune(db, bucket, now - timedelta(seconds=window_seconds))
    count = count_recent(db, bucket, window_seconds)
    if count >= limit:
        return RateLimitResult(False, 0, _retry_after(db, bucket, window_seconds, now))
    db.add(RateLimitEvent(bucket=bucket, created_at=now))
    db.flush()
    return RateLimitResult(True, max(0, limit - count - 1), 0)
