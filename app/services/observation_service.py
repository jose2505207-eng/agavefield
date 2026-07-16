"""Observation lifecycle: create from Hermes output, verify, correct, query.

This is the heart of "every photo becomes structured evidence". It composes
lot matching + weather enrichment + immutable model-output logging, and keeps
human corrections as training-quality feedback WITHOUT overwriting the
original AI output (requirement 12).
"""
from __future__ import annotations

import inspect
import logging
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models.database import (
    AgavePassport,
    FieldObservation,
    Lot,
    ModelOutput,
    User,
    WeatherSnapshot,
)
from app.models.schemas import CorrectRequest, HermesOutput, VerifyRequest
from app.services import lot_matching_service, weather_service

logger = logging.getLogger("agave.observation")


def _passport_for_observation(
    db: Session,
    *,
    lot: Optional[Lot],
    latitude: Optional[float],
    longitude: Optional[float],
    organization_id: int,
):
    """Org-scoped passport get-or-create.

    Transitional bridge: the passport slice re-signs
    ``passport_service.get_or_create_for_observation`` with a required
    ``organization_id`` keyword. Until that lands we replicate the scoped
    get-or-create here (its legacy version would insert a passport without an
    organization_id, which the NOT NULL tenant column now rejects).
    """
    from app.services import passport_service  # local: avoid cycles

    fn = passport_service.get_or_create_for_observation
    if "organization_id" in inspect.signature(fn).parameters:
        return fn(
            db,
            lot=lot,
            latitude=latitude,
            longitude=longitude,
            organization_id=organization_id,
        )

    # Legacy fallback (same matching rules, org-scoped).
    if lot is not None:
        existing = db.execute(
            select(AgavePassport).where(
                AgavePassport.lot_id == lot.id,
                AgavePassport.organization_id == organization_id,
            )
        ).scalars().first()
        if existing:
            return existing
    if latitude is not None and longitude is not None:
        for p in db.execute(
            select(AgavePassport).where(
                AgavePassport.latitude.is_not(None),
                AgavePassport.longitude.is_not(None),
                AgavePassport.organization_id == organization_id,
            )
        ).scalars():
            if (
                passport_service._haversine_km(latitude, longitude, p.latitude, p.longitude)
                <= passport_service._GPS_MATCH_KM
            ):
                return p
    return passport_service.create_passport(
        db,
        organization_id=organization_id,
        lot_id=lot.id if lot else None,
        farm_id=lot.farm_id if lot else None,
        lot_name=lot.lot_code if lot else None,
        latitude=latitude,
        longitude=longitude,
        estimated_age_months=lot.estimated_age_months if lot else None,
        label=(lot.lot_code if lot else "Field observation"),
    )


# --------------------------------------------------------------------------- #
# Users
# --------------------------------------------------------------------------- #
def get_or_create_user(
    db: Session,
    *,
    organization_id: int,
    telegram_user_id: Optional[str] = None,
    whatsapp_phone: Optional[str] = None,
    full_name: Optional[str] = None,
) -> User:
    user = None
    if telegram_user_id:
        user = db.execute(
            select(User).where(
                User.telegram_user_id == str(telegram_user_id),
                User.organization_id == organization_id,
            )
        ).scalar_one_or_none()
    elif whatsapp_phone:
        user = db.execute(
            select(User).where(
                User.whatsapp_phone == whatsapp_phone,
                User.organization_id == organization_id,
            )
        ).scalar_one_or_none()
    if user:
        return user
    user = User(
        organization_id=organization_id,
        telegram_user_id=str(telegram_user_id) if telegram_user_id else None,
        whatsapp_phone=whatsapp_phone,
        full_name=full_name,
        role="agronomist",
    )
    db.add(user)
    db.flush()
    return user


# --------------------------------------------------------------------------- #
# Create
# --------------------------------------------------------------------------- #
def create_observation(
    db: Session,
    *,
    organization_id: int,
    hermes: HermesOutput,
    model_name: str,
    raw_json: dict,
    user_id: Optional[int] = None,
    lot_id: Optional[int] = None,
    source_channel: str = "telegram",
    image_url: Optional[str] = None,
    thumbnail_url: Optional[str] = None,
    caption: Optional[str] = None,
    latitude: Optional[float] = None,
    longitude: Optional[float] = None,
    observed_at: Optional[datetime] = None,
    fetch_weather: bool = True,
) -> FieldObservation:
    # 1) Lot matching (if not explicitly provided). Cross-org lot ids are
    #    treated as unknown (no match), never trusted.
    lot: Optional[Lot] = None
    if lot_id:
        lot = db.get(Lot, lot_id)
        if lot is not None and lot.organization_id != organization_id:
            lot = None
    elif latitude is not None and longitude is not None:
        lot = lot_matching_service.match_lot(
            db, latitude, longitude, organization_id=organization_id
        )

    # Validation rules: low confidence OR high/critical severity force review.
    high_severity = hermes.severity.value in ("high", "critical")
    needs_review = (
        hermes.needs_human_review or hermes.confidence < 0.75 or high_severity
    )

    obs = FieldObservation(
        organization_id=organization_id,
        user_id=user_id,
        lot_id=lot.id if lot else None,
        farm_id=lot.farm_id if lot else None,
        source_channel=source_channel,
        image_url=image_url,
        thumbnail_url=thumbnail_url,
        original_caption=caption,
        latitude=latitude,
        longitude=longitude,
        observed_at=observed_at or datetime.utcnow(),
        image_type=hermes.image_type.value,
        plant_condition=hermes.plant_condition.value,
        suspected_issue=hermes.suspected_issue,
        diagnosis=hermes.diagnosis or hermes.suspected_issue,
        severity=hermes.severity.value,
        confidence=hermes.confidence,
        visible_symptoms_json=hermes.visible_symptoms,
        ai_summary=hermes.agronomic_summary,
        recommended_next_step=hermes.recommended_next_step,
        needs_human_review=needs_review,
        human_validation_status="pending",
        status="new",
    )
    db.add(obs)
    db.flush()  # assign obs.id

    # 2) Immutable model-output log (never overwritten).
    db.add(
        ModelOutput(
            organization_id=organization_id,
            observation_id=obs.id,
            model_name=model_name,
            raw_json=raw_json,
            confidence=hermes.confidence,
        )
    )

    # 3) Weather enrichment.
    if fetch_weather and latitude is not None and longitude is not None:
        wdata = weather_service.fetch_weather(latitude, longitude, observed_at)
        if wdata:
            db.add(
                WeatherSnapshot(
                    organization_id=organization_id, observation_id=obs.id, **wdata
                )
            )

    db.flush()
    logger.info(
        "Created observation %s severity=%s lot=%s",
        obs.id,
        obs.severity,
        obs.lot_id,
    )
    return obs


# --------------------------------------------------------------------------- #
# Human-in-the-loop
# --------------------------------------------------------------------------- #
def _get_scoped(db: Session, observation_id: int, organization_id: int) -> FieldObservation:
    """Fetch by pk and verify tenant; a cross-org id looks nonexistent."""
    obs = db.get(FieldObservation, observation_id)
    if not obs or obs.organization_id != organization_id:
        raise ValueError(f"Observation {observation_id} not found")
    return obs


def verify_observation(
    db: Session, observation_id: int, payload: VerifyRequest, *, organization_id: int
) -> FieldObservation:
    obs = _get_scoped(db, observation_id, organization_id)
    obs.human_verified = payload.human_verified
    if payload.lot_id is not None:
        lot = db.get(Lot, payload.lot_id)
        if lot is not None and lot.organization_id != organization_id:
            raise ValueError(f"Lot {payload.lot_id} not found")
        obs.lot_id = payload.lot_id
        obs.farm_id = lot.farm_id if lot else obs.farm_id
    if payload.status:
        obs.status = payload.status
    else:
        obs.status = "verified" if payload.human_verified else obs.status
    obs.needs_human_review = False
    db.flush()
    return obs


def validate_observation(
    db: Session, observation_id: int, payload, *, organization_id: int
) -> FieldObservation:
    """Human validation queue action: confirm / correct / reject.

    Records an immutable ``HumanValidation`` row (training data) and updates the
    observation's validation state. The original ``model_outputs`` are preserved.
    """
    from app.models.database import HumanValidation

    obs = _get_scoped(db, observation_id, organization_id)

    db.add(
        HumanValidation(
            organization_id=organization_id,
            observation_id=obs.id,
            status=payload.status,
            original_diagnosis=obs.diagnosis,
            corrected_label=payload.corrected_label,
            original_confidence=obs.confidence,
            notes=payload.notes,
            validated_by=payload.validated_by,
        )
    )

    obs.human_validation_status = payload.status
    obs.human_verified = payload.status in ("confirmed", "corrected")
    obs.needs_human_review = False
    obs.human_notes = payload.notes
    obs.validated_by = payload.validated_by
    obs.validated_at = datetime.utcnow()

    if payload.status == "corrected":
        if payload.corrected_label:
            obs.human_corrected_label = payload.corrected_label
            obs.diagnosis = payload.corrected_label
        if payload.corrected_severity:
            obs.severity = payload.corrected_severity.value
        obs.status = "corrected"
    elif payload.status == "rejected":
        obs.status = "rejected"
    else:  # confirmed
        obs.status = "verified"

    db.flush()
    logger.info("Observation %s validated as %s by %s",
                observation_id, payload.status, payload.validated_by)
    return obs


def observations_needing_review(
    db: Session, limit: int = 100, *, organization_id: int
) -> list[FieldObservation]:
    return list(
        db.execute(
            select(FieldObservation)
            .where(FieldObservation.organization_id == organization_id)
            .where(FieldObservation.needs_human_review.is_(True))
            .where(FieldObservation.human_validation_status == "pending")
            .order_by(FieldObservation.observed_at.desc())
            .limit(limit)
        )
        .scalars()
        .all()
    )


def correct_observation(
    db: Session, observation_id: int, payload: CorrectRequest, *, organization_id: int
) -> FieldObservation:
    """Store an agronomist correction as training-quality feedback.

    The original AI output in ``model_outputs`` is preserved untouched; we only
    update the working observation fields and record the human note.
    """
    obs = _get_scoped(db, observation_id, organization_id)

    obs.human_correction = payload.human_correction
    obs.human_verified = True
    obs.needs_human_review = False
    obs.status = "corrected"
    if payload.corrected_plant_condition:
        obs.plant_condition = payload.corrected_plant_condition.value
    if payload.corrected_severity:
        obs.severity = payload.corrected_severity.value
    if payload.corrected_suspected_issue is not None:
        obs.suspected_issue = payload.corrected_suspected_issue
    db.flush()
    logger.info("Observation %s corrected by human", observation_id)
    return obs


# --------------------------------------------------------------------------- #
# Queries
# --------------------------------------------------------------------------- #
def get_observation(
    db: Session, observation_id: int, *, organization_id: int
) -> Optional[FieldObservation]:
    return db.execute(
        select(FieldObservation)
        .where(FieldObservation.id == observation_id)
        .where(FieldObservation.organization_id == organization_id)
        .options(
            selectinload(FieldObservation.weather_snapshots),
            selectinload(FieldObservation.escalations),
            selectinload(FieldObservation.lot),
        )
    ).scalar_one_or_none()


def list_observations(
    db: Session,
    *,
    organization_id: int,
    severity: Optional[str] = None,
    suspected_issue: Optional[str] = None,
    lot_id: Optional[int] = None,
    needs_review: Optional[bool] = None,
    limit: int = 100,
    offset: int = 0,
) -> list[FieldObservation]:
    stmt = select(FieldObservation).where(
        FieldObservation.organization_id == organization_id
    )
    if severity:
        stmt = stmt.where(FieldObservation.severity == severity)
    if suspected_issue:
        stmt = stmt.where(FieldObservation.suspected_issue == suspected_issue)
    if lot_id:
        stmt = stmt.where(FieldObservation.lot_id == lot_id)
    if needs_review is not None:
        stmt = stmt.where(FieldObservation.needs_human_review == needs_review)
    stmt = stmt.order_by(FieldObservation.observed_at.desc()).limit(limit).offset(offset)
    return list(db.execute(stmt).scalars().all())


# --------------------------------------------------------------------------- #
# Location capture (Telegram one-tap "Share location")
# --------------------------------------------------------------------------- #
def latest_unlocated_observation(
    db: Session, user_id: int, within_minutes: int = 120, *, organization_id: int
) -> Optional[FieldObservation]:
    """Most recent observation by this user that still lacks coordinates."""
    since = datetime.utcnow() - timedelta(minutes=within_minutes)
    return db.execute(
        select(FieldObservation)
        .where(
            FieldObservation.organization_id == organization_id,
            FieldObservation.user_id == user_id,
            FieldObservation.latitude.is_(None),
            FieldObservation.observed_at >= since,
        )
        .order_by(FieldObservation.observed_at.desc())
        .limit(1)
    ).scalar_one_or_none()


def create_evidence_record(
    db: Session,
    *,
    organization_id: int,
    manual_note: Optional[str] = None,
    event_type: str = "observation",
    process_type: Optional[str] = None,
    responsible_person: Optional[str] = None,
    follow_up_needed: bool = False,
    follow_up_date: Optional[datetime] = None,
    lot_id: Optional[int] = None,
    passport_id: Optional[int] = None,
    image_url: Optional[str] = None,
    thumbnail_url: Optional[str] = None,
    latitude: Optional[float] = None,
    longitude: Optional[float] = None,
    observed_at: Optional[datetime] = None,
    source_channel: str = "telegram",
    user_id: Optional[int] = None,
    fetch_weather: bool = True,
) -> FieldObservation:
    """Create a human-entered field record (MVP). No LLM/CV is invoked.

    The photo is stored as historical evidence with a manual note, event type,
    optional process/treatment, responsible person and follow-up. AI columns are
    left at neutral defaults (no diagnosis/confidence/severity).
    """
    from app.services import task_service  # local: avoid cycles

    if hasattr(event_type, "value"):
        event_type = event_type.value

    lot: Optional[Lot] = None
    if lot_id:
        lot = db.get(Lot, lot_id)
        if lot is not None and lot.organization_id != organization_id:
            lot = None
    elif latitude is not None and longitude is not None:
        lot = lot_matching_service.match_lot(
            db, latitude, longitude, organization_id=organization_id
        )

    observed = observed_at or datetime.utcnow()
    obs = FieldObservation(
        organization_id=organization_id,
        user_id=user_id,
        lot_id=lot.id if lot else None,
        farm_id=lot.farm_id if lot else None,
        source_channel=source_channel,
        image_url=image_url,
        thumbnail_url=thumbnail_url,
        original_caption=manual_note,
        manual_note=manual_note,
        event_type=event_type,
        process_type=process_type,
        responsible_person=responsible_person,
        follow_up_needed=follow_up_needed,
        follow_up_date=follow_up_date,
        latitude=latitude,
        longitude=longitude,
        observed_at=observed,
        # No AI: neutral defaults, human review tracked via review_status.
        needs_human_review=False,
        review_status="pending_review",
        status="new",
    )
    db.add(obs)
    db.flush()

    # Passport linking (timeline memory) — no AI health/risk scoring.
    if passport_id:
        passport = db.get(AgavePassport, passport_id)
        if passport is not None and passport.organization_id != organization_id:
            passport = None  # cross-org passport ids look nonexistent
    else:
        passport = _passport_for_observation(
            db,
            lot=lot,
            latitude=latitude,
            longitude=longitude,
            organization_id=organization_id,
        )
    if passport:
        obs.passport_id = passport.id
        passport.last_inspection_at = observed
        if follow_up_needed and follow_up_date:
            passport.next_inspection_at = follow_up_date

    # Optional weather context (not AI; graceful None on failure).
    if fetch_weather and latitude is not None and longitude is not None:
        wdata = weather_service.fetch_weather(latitude, longitude, observed)
        if wdata:
            db.add(
                WeatherSnapshot(
                    organization_id=organization_id, observation_id=obs.id, **wdata
                )
            )

    # Human-requested follow-up becomes a task.
    if follow_up_needed:
        task_service.create_task(
            db,
            organization_id=organization_id,
            passport_id=obs.passport_id,
            observation_id=obs.id,
            title=f"Follow-up: {event_type.replace('_', ' ')}",
            description=manual_note,
            due_date=follow_up_date,
            source="follow_up",
            priority="medium",
        )

    db.flush()
    logger.info("Created evidence record %s (event=%s, lot=%s)", obs.id, event_type, obs.lot_id)
    return obs


def review_record(
    db: Session, observation_id: int, payload, *, organization_id: int
) -> FieldObservation:
    """Field Notes Review: supervisor corrects/approves a human record.

    Replaces the AI validation queue. Records an immutable audit row.
    """
    from app.models.database import HumanValidation
    from app.services import task_service

    obs = _get_scoped(db, observation_id, organization_id)

    if payload.event_type:
        obs.event_type = payload.event_type.value
    if payload.process_type is not None:
        obs.process_type = payload.process_type
    if payload.responsible_person is not None:
        obs.responsible_person = payload.responsible_person
    if payload.agronomist_notes:
        obs.agronomist_notes = payload.agronomist_notes

    if payload.request_followup:
        obs.follow_up_needed = True
        obs.follow_up_date = payload.follow_up_date
        obs.review_status = "needs_followup"
        task_service.create_task(
            db,
            organization_id=organization_id,
            passport_id=obs.passport_id,
            observation_id=obs.id,
            title=f"Follow-up photo: {obs.event_type.replace('_', ' ')}",
            description=payload.agronomist_notes or obs.manual_note,
            due_date=payload.follow_up_date,
            source="follow_up",
            priority="medium",
        )
    if payload.approved:
        obs.review_status = "approved"
        obs.human_verified = True
        obs.status = "approved"
        obs.validated_by = payload.reviewed_by
        obs.validated_at = datetime.utcnow()

    db.add(
        HumanValidation(
            organization_id=organization_id,
            observation_id=obs.id,
            status="approved" if payload.approved else "reviewed",
            corrected_label=obs.event_type,
            notes=payload.agronomist_notes,
            validated_by=payload.reviewed_by,
        )
    )
    db.flush()
    logger.info("Reviewed record %s (status=%s)", observation_id, obs.review_status)
    return obs


def records_pending_review(
    db: Session, limit: int = 100, *, organization_id: int
) -> list[FieldObservation]:
    return list(
        db.execute(
            select(FieldObservation)
            .where(FieldObservation.organization_id == organization_id)
            .where(FieldObservation.review_status == "pending_review")
            .order_by(FieldObservation.observed_at.desc())
            .limit(limit)
        )
        .scalars()
        .all()
    )


def latest_note_pending_record(
    db: Session, user_id: int, within_minutes: int = 180, *, organization_id: int
) -> Optional[FieldObservation]:
    """Most recent record by this user that still lacks a manual note."""
    since = datetime.utcnow() - timedelta(minutes=within_minutes)
    return db.execute(
        select(FieldObservation)
        .where(
            FieldObservation.organization_id == organization_id,
            FieldObservation.user_id == user_id,
            FieldObservation.manual_note.is_(None),
            FieldObservation.observed_at >= since,
        )
        .order_by(FieldObservation.observed_at.desc())
        .limit(1)
    ).scalar_one_or_none()


def set_observation_location(
    db: Session, observation: FieldObservation, latitude: float, longitude: float
) -> FieldObservation:
    """Attach coordinates to an existing observation and enrich it.

    Re-runs lot matching + weather enrichment + passport linking (mirrors the
    enrichment in the Hermes pipeline) so a late location is as good as one
    shared up front. Tenant comes from the observation row itself.
    """
    from app.services import passport_service  # local import avoids cycle

    organization_id = observation.organization_id
    observation.latitude = latitude
    observation.longitude = longitude

    # Lot matching (only if not already tied to a lot).
    if observation.lot_id is None:
        lot = lot_matching_service.match_lot(
            db, latitude, longitude, organization_id=organization_id
        )
        if lot:
            observation.lot_id = lot.id
            observation.farm_id = lot.farm_id

    # Weather snapshot (graceful: None on failure / no provider).
    wdata = weather_service.fetch_weather(latitude, longitude, observation.observed_at)
    if wdata:
        db.add(
            WeatherSnapshot(
                organization_id=organization_id, observation_id=observation.id, **wdata
            )
        )

    # Passport: attach/refresh with the new coordinates.
    lot = db.get(Lot, observation.lot_id) if observation.lot_id else None
    passport = _passport_for_observation(
        db, lot=lot, latitude=latitude, longitude=longitude,
        organization_id=organization_id,
    )
    observation.passport_id = passport.id
    passport_service.update_from_observation(db, passport, observation)

    db.flush()
    logger.info(
        "Attached location (%.5f,%.5f) to observation %s (lot=%s)",
        latitude, longitude, observation.id, observation.lot_id,
    )
    return observation
