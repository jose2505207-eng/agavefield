"""Work-order state machine: valid/invalid transitions, history, sync_version."""
from __future__ import annotations

import pytest

from app.models.integration import WorkOrderTransition
from app.services import work_order_state
from tests.conftest import make_tenant


def _make_wo(db, org_id):
    from app.services import work_order_service

    return work_order_service.create_work_order(
        db, {"title": "State machine test"}, [], actor="tester", organization_id=org_id
    )


def test_valid_transition_chain(db, org_a):
    wo = _make_wo(db, org_a.org_id)
    assert wo.status == "draft"
    v0 = wo.sync_version

    work_order_state.transition(db, wo, "approved", actor="t", source="module")
    work_order_state.transition(db, wo, "assigned", actor="t", source="module")
    work_order_state.transition(db, wo, "in_progress", actor="t", source="module")
    work_order_state.transition(db, wo, "completed", actor="t", source="module")

    assert wo.status == "completed"
    assert wo.started_at is not None
    assert wo.completed_at is not None
    assert wo.sync_version == v0 + 4

    history = work_order_state.transitions_for(db, wo.id, organization_id=org_a.org_id)
    assert [(t.from_status, t.to_status) for t in history] == [
        ("draft", "approved"), ("approved", "assigned"),
        ("assigned", "in_progress"), ("in_progress", "completed"),
    ]
    assert all(t.actor == "t" for t in history)


@pytest.mark.parametrize("from_status,to_status", [
    ("draft", "completed"),
    ("draft", "in_progress"),
    ("completed", "in_progress"),
    ("cancelled", "in_progress"),
    ("rejected", "approved"),
    ("submitted", "cancelled"),  # audit integrity: submitted work can't be cancelled
])
def test_invalid_transitions_rejected(db, org_a, from_status, to_status):
    wo = _make_wo(db, org_a.org_id)
    wo.status = from_status
    db.flush()
    before = wo.sync_version
    with pytest.raises(work_order_state.InvalidTransition):
        work_order_state.transition(db, wo, to_status)
    assert wo.status == from_status
    assert wo.sync_version == before
    assert db.query(WorkOrderTransition).filter_by(work_order_id=wo.id).count() == 0


def test_unknown_status_rejected(db, org_a):
    wo = _make_wo(db, org_a.org_id)
    with pytest.raises(work_order_state.InvalidTransition):
        work_order_state.transition(db, wo, "definitely_not_a_status")


def test_record_is_noop_for_same_status(db, org_a):
    wo = _make_wo(db, org_a.org_id)
    before = wo.sync_version
    work_order_state.record(db, wo, "draft")
    assert wo.sync_version == before
    assert db.query(WorkOrderTransition).filter_by(work_order_id=wo.id).count() == 0


def test_legacy_send_and_cancel_record_history(db, org_a):
    from app.services import work_order_service

    wo = _make_wo(db, org_a.org_id)
    work_order_service.generate_link(db, wo.id, organization_id=org_a.org_id)
    assert wo.status == "sent"
    work_order_service.cancel_work_order(db, wo.id, organization_id=org_a.org_id)
    assert wo.status == "cancelled"
    assert wo.cancelled_at is not None

    history = work_order_state.transitions_for(db, wo.id, organization_id=org_a.org_id)
    assert [(t.from_status, t.to_status) for t in history] == [
        ("draft", "sent"), ("sent", "cancelled"),
    ]
    # cancelled is externally relevant -> outbox event emitted
    from app.models.integration import EventOutbox

    events = db.query(EventOutbox).filter_by(event_type="agave.work_order.cancelled").all()
    assert len(events) == 1
    assert events[0].payload_json["data"]["work_order_id"] == wo.id


def test_transition_history_is_tenant_scoped(db, org_a, org_b):
    wo = _make_wo(db, org_a.org_id)
    work_order_state.transition(db, wo, "approved")
    assert work_order_state.transitions_for(db, wo.id, organization_id=org_b.org_id) == []
