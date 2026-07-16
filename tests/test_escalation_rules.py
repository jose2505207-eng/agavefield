"""Escalation rule evaluation, urgent-term detection, and cooldown."""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from app.models.database import Escalation, FieldObservation, Lot
from app.models.schemas import HermesOutput
from app.services import escalation_service as es
from app.services import rbac_service


@pytest.fixture
def org_id(db) -> int:
    org = rbac_service.get_or_create_organization(db, name="Esc Org", slug="esc-org")
    db.commit()
    return org.id


def _obs(db, org_id, **kw):
    defaults = dict(
        organization_id=org_id,
        severity="low",
        confidence=0.5,
        suspected_issue=None,
        observed_at=datetime.utcnow(),
    )
    defaults.update(kw)
    o = FieldObservation(**defaults)
    db.add(o)
    db.flush()
    return o


def test_caption_urgent_terms():
    assert es.caption_has_urgent_terms("esto es URGENTE")
    assert es.caption_has_urgent_terms("la plaga se está extendiendo")
    assert not es.caption_has_urgent_terms("planta sana")
    assert not es.caption_has_urgent_terms(None)


def test_high_severity_triggers(db, org_id):
    o = _obs(db, org_id, severity="high")
    should, reason = es.evaluate_rules(db, o, HermesOutput(severity="high"))
    assert should is True
    assert "high" in reason


def test_ai_recommended_needs_high_confidence(db, org_id):
    o = _obs(db, org_id, severity="medium")
    low = HermesOutput(escalation_recommended=True, confidence=0.5)
    high = HermesOutput(escalation_recommended=True, confidence=0.8, escalation_reason="fast spread")
    assert es.evaluate_rules(db, o, low)[0] is False
    assert es.evaluate_rules(db, o, high)[0] is True


def test_force_always_escalates(db, org_id):
    o = _obs(db, org_id, severity="low")
    should, reason = es.evaluate_rules(db, o, HermesOutput(severity="low"), force=True)
    assert should is True


def test_repeated_medium_in_lot(db, org_id):
    lot = Lot(organization_id=org_id, lot_code="A1")
    db.add(lot)
    db.flush()
    for _ in range(3):
        _obs(db, org_id, severity="medium", lot_id=lot.id)
    target = _obs(db, org_id, severity="low", lot_id=lot.id)
    should, reason = es.evaluate_rules(db, target, HermesOutput(severity="low"))
    assert should is True
    assert "medium" in reason


def test_repeated_medium_only_counts_same_org(db, org_id):
    """Medium observations in ANOTHER org's lot never trip this org's rule."""
    other = rbac_service.get_or_create_organization(db, name="Other", slug="other-esc")
    db.flush()
    lot = Lot(organization_id=org_id, lot_code="A2")
    db.add(lot)
    db.flush()
    for _ in range(3):
        _obs(db, other.id, severity="medium", lot_id=lot.id)
    target = _obs(db, org_id, severity="low", lot_id=lot.id)
    assert es.evaluate_rules(db, target, HermesOutput(severity="low"))[0] is False


def test_cooldown_suppresses_duplicate(db, org_id):
    lot = Lot(organization_id=org_id, lot_code="B2")
    db.add(lot)
    db.flush()
    o1 = _obs(db, org_id, severity="high", lot_id=lot.id, suspected_issue="rot suspected")
    # First escalation goes through (no recipients -> failed delivery, but if we
    # mark a prior 'sent' escalation, cooldown should suppress the next).
    db.add(
        Escalation(
            organization_id=org_id,
            observation_id=o1.id,
            channel="whatsapp",
            recipient="123",
            status="sent",
            created_at=datetime.utcnow(),
        )
    )
    db.flush()
    o2 = _obs(db, org_id, severity="high", lot_id=lot.id, suspected_issue="rot suspected")
    esc = es.maybe_escalate(db, o2, HermesOutput(severity="high"))
    assert esc is None
    assert o2.escalation_status == "suppressed_cooldown"
