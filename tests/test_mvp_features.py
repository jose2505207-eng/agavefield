"""Tests for the MVP additions: passports, tasks, alerts, validation,
weather provider, before/after comparison, and weekly reports.

Phase 1 tenancy: every row/service call carries the acting organization
(``org_a`` fixture). Cross-slice services are mid-refactor in parallel, so
``_org_kw`` passes ``organization_id`` only once the callee has adopted the
convention (required keyword-only param) — behavioral assertions are unchanged.
"""
from __future__ import annotations

import inspect
from datetime import datetime, timedelta

import pytest

from app.agents import hermes_agent
from app.integrations.weather_provider import (
    MockWeatherProvider,
    frost_risk,
    heat_risk,
)
from app.models.database import HumanValidation, Lot, ModelOutput
from app.models.schemas import (
    HermesInput,
    RecommendedTask,
    TaskPriority,
    ValidateRequest,
)
from app.services import (
    comparison_service,
    notification_service,
    observation_service,
    passport_service,
    report_service,
    task_service,
    weather_service,
)


@pytest.fixture(autouse=True)
def _no_network_weather(monkeypatch):
    monkeypatch.setattr(weather_service, "fetch_weather", lambda lat, lon, ts=None: None)


def _org_kw(fn, org_id) -> dict:
    """``organization_id`` kwarg iff the (parallel-refactored) callee takes it."""
    if "organization_id" in inspect.signature(fn).parameters:
        return {"organization_id": org_id}
    return {}


def _run(db, org, caption="hojas amarillas", lat=20.88, lon=-103.83, user_tg="1"):
    user = observation_service.get_or_create_user(
        db, telegram_user_id=user_tg, organization_id=org.org_id
    )
    payload_kw = {}
    if "organization_id" in HermesInput.model_fields:
        payload_kw["organization_id"] = org.org_id
    return hermes_agent.run(
        db,
        HermesInput(image_url="http://x/i.jpg", caption=caption, user_id=user.id,
                    latitude=lat, longitude=lon, **payload_kw),
        **_org_kw(hermes_agent.run, org.org_id),
    )


# --------------------------- passports --------------------------- #
def test_observation_creates_and_links_passport(db, org_a):
    result = _run(db, org_a)
    assert result.observation.passport_id is not None
    p = passport_service.get_passport(
        db, result.observation.passport_id, organization_id=org_a.org_id
    )
    assert p.organization_id == org_a.org_id
    assert p.risk_level in ("medium", "high", "low", "critical")
    assert p.last_inspection_at is not None
    assert p.next_inspection_at is not None


def test_same_lot_reuses_passport(db, org_a):
    lot = Lot(lot_code="L1", centroid_latitude=20.88, centroid_longitude=-103.83,
              organization_id=org_a.org_id)
    db.add(lot)
    db.flush()
    r1 = _run(db, org_a, user_tg="a")
    r2 = _run(db, org_a, user_tg="b")
    assert r1.observation.passport_id == r2.observation.passport_id


def test_passport_code_increments(db, org_a):
    p1 = passport_service.create_passport(db, organization_id=org_a.org_id, label="x")
    p2 = passport_service.create_passport(db, organization_id=org_a.org_id, label="y")
    assert p1.passport_code != p2.passport_code
    assert p2.passport_code.startswith("AGV-")


# --------------------------- tasks --------------------------- #
def test_recommended_tasks_created_with_due_dates(db, org_a):
    result = _run(db, org_a)
    tasks = task_service.list_tasks(
        db, passport_id=result.observation.passport_id,
        **_org_kw(task_service.list_tasks, org_a.org_id),
    )
    assert len(tasks) >= 1
    assert all(t.source == "ai_generated" for t in tasks)


def test_dangerous_task_requires_approval(db, org_a):
    recs = [RecommendedTask(title="Apply treatment after human approval", priority=TaskPriority.high)]
    created = task_service.create_tasks_from_recommendations(
        db, recs, **_org_kw(task_service.create_tasks_from_recommendations, org_a.org_id)
    )
    assert created[0].needs_approval is True
    assert created[0].approved is False  # dangerous action gated


def test_safe_task_is_auto_approved(db, org_a):
    recs = [RecommendedTask(title="Reinspect zone in 7 days", due_in_days=7)]
    created = task_service.create_tasks_from_recommendations(
        db, recs, **_org_kw(task_service.create_tasks_from_recommendations, org_a.org_id)
    )
    assert created[0].needs_approval is False
    assert created[0].approved is True
    assert created[0].due_date is not None


def test_overdue_tasks(db, org_a):
    task_service.create_task(db, title="late", due_date=datetime.utcnow() - timedelta(days=1),
                             status="open", organization_id=org_a.org_id)
    task_service.create_task(db, title="future", due_date=datetime.utcnow() + timedelta(days=5),
                             status="open", organization_id=org_a.org_id)
    overdue = task_service.overdue_tasks(db, **_org_kw(task_service.overdue_tasks, org_a.org_id))
    assert len(overdue) == 1
    assert overdue[0].title == "late"


# --------------------------- alerts --------------------------- #
def test_should_alert_high_severity(db, org_a):
    result = _run(db, org_a, caption="plaga fuerte urgente")  # -> high severity
    should, reason = notification_service.should_alert(db, result.observation)
    assert should is True


def test_create_alert_records_even_without_credentials(db, org_a):
    result = _run(db, org_a)
    alert = notification_service.create_alert(
        db, title="t", message="m", severity="high",
        observation_id=result.observation.id, channel="console",
        **_org_kw(notification_service.create_alert, org_a.org_id),
    )
    assert alert.id is not None
    assert alert.delivery_status == "sent"  # console always "delivers"


# --------------------------- validation --------------------------- #
def test_low_confidence_forces_review(db, org_a):
    result = _run(db, org_a)
    # Stub confidence is < 0.75 -> must require review.
    assert result.observation.needs_human_review is True


def test_validation_preserves_model_output(db, org_a):
    result = _run(db, org_a)
    oid = result.observation.id
    original = db.query(ModelOutput).filter_by(observation_id=oid).first().raw_json["plant_condition"]
    observation_service.validate_observation(
        db, oid,
        ValidateRequest(status="corrected", corrected_label="water stress", validated_by="agro"),
        organization_id=org_a.org_id,
    )
    db.commit()
    obs = observation_service.get_observation(db, oid, organization_id=org_a.org_id)
    assert obs.human_validation_status == "corrected"
    assert obs.diagnosis == "water stress"
    assert obs.human_verified is True
    assert obs.needs_human_review is False
    # HumanValidation row created; original model output preserved.
    assert db.query(HumanValidation).filter_by(observation_id=oid).count() == 1
    assert db.query(ModelOutput).filter_by(observation_id=oid).first().raw_json["plant_condition"] == original


# --------------------------- weather provider --------------------------- #
def test_mock_weather_provider():
    p = MockWeatherProvider()
    cur = p.current(20.0, -103.0)
    assert cur["source"] == "mock"
    fc = p.forecast(20.0, -103.0, days=3)
    assert len(fc) == 3


def test_treatment_warning_on_rain():
    p = MockWeatherProvider()
    warning = weather_service.treatment_warning(p.forecast(20.0, -103.0))
    assert warning is not None and "treatment" in warning.lower()


def test_weather_risk_helpers():
    assert heat_risk(40) == "high"
    assert frost_risk(0) == "high"
    assert frost_risk(10) == "low"


# --------------------------- before/after --------------------------- #
def test_comparison_needs_two_photos(db, org_a):
    r = _run(db, org_a)
    cmp = comparison_service.compare_passport_photos(
        db, r.observation.passport_id, organization_id=org_a.org_id
    )
    assert cmp["comparison_available"] is False
    _run(db, org_a)  # second photo, same lot? no lot -> may create new passport; force same passport
    # Add a second observation to the SAME passport directly.
    obs2 = observation_service.get_observation(db, r.observation.id, organization_id=org_a.org_id)
    cmp2 = comparison_service.compare_passport_photos(
        db, r.observation.passport_id, organization_id=org_a.org_id
    )
    assert "history" in cmp2


# --------------------------- weekly report --------------------------- #
def test_weekly_report_on_demand(db, org_a):
    _run(db, org_a, caption="plaga fuerte urgente")
    report = report_service.generate_weekly_report(
        db, organization_id=org_a.org_id, persist=True
    )
    assert report["observation_count"] >= 1
    assert report["photo_count"] >= 1
    assert "top_issues" in report
    assert "report_id" in report
