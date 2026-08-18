import pytest
from sqlalchemy import select

from app.models import AuditEvent, DuplicatePolicy, Event, QueueItem, QueueState, SubmissionStatus
from app.services import complete_playback, create_playback_device, create_submission, moderate

VIDEO = "https://youtu.be/dQw4w9WgXcQ"


def make_event(db, **kwargs):
    event = Event(name="Phase 5", **kwargs)
    db.add(event)
    db.commit()
    return event


def test_duplicate_policies_cover_history_active_and_all(db):
    history = make_event(db, duplicate_policy=DuplicatePolicy.event_history)
    create_submission(db, history, VIDEO, "", "")
    with pytest.raises(ValueError, match="already been submitted"):
        create_submission(db, history, VIDEO, "", "")

    active = make_event(db, duplicate_policy=DuplicatePolicy.active_queue)
    first = create_submission(db, active, VIDEO, "", "")
    moderate(db, active, first, SubmissionStatus.approved, "admin")
    with pytest.raises(ValueError, match="active in the queue"):
        create_submission(db, active, VIDEO, "", "")
    device, _ = create_playback_device(db, active, "TV", "admin")
    # Claimed and playing are active playback states; completion makes the
    # media eligible again under active_queue.
    from app.services import claim_next, playback_heartbeat
    with pytest.raises(ValueError, match="active in the queue"):
        create_submission(db, active, VIDEO, "", "")
    claimed = claim_next(db, device)
    with pytest.raises(ValueError, match="active in the queue"):
        create_submission(db, active, VIDEO, "", "")
    playback_heartbeat(db, device, claimed.id, "playing")
    with pytest.raises(ValueError, match="active in the queue"):
        create_submission(db, active, VIDEO, "", "")
    complete_playback(db, device, claimed.id)
    second = create_submission(db, active, VIDEO, "", "")
    assert second.status is SubmissionStatus.pending

    allow_all = make_event(db, duplicate_policy=DuplicatePolicy.allow_all)
    first = create_submission(db, allow_all, VIDEO, "", "")
    second = create_submission(db, allow_all, VIDEO, "", "")
    assert first.id != second.id


def test_auto_approval_is_atomic_and_audited(db):
    event = make_event(db, require_approval=False)
    submission = create_submission(db, event, VIDEO, "", "")
    item = db.scalar(select(QueueItem).where(QueueItem.submission_id == submission.id))
    assert submission.status is SubmissionStatus.approved
    assert item.state is QueueState.queued
    audits = db.scalars(select(AuditEvent).where(AuditEvent.event_id == event.id)).all()
    assert [audit.action for audit in audits] == ["submit", "approved"]
    assert audits[-1].actor_type == "system"
    assert '"approval_mode": "auto"' in audits[-1].payload_json


def test_auto_approval_queue_full_leaves_request_unwritten(db):
    event = make_event(db, require_approval=False, max_queue_length=1)
    create_submission(db, event, "https://youtu.be/BaW_jenozKc", "", "")
    with pytest.raises(ValueError, match="Queue is full"):
        create_submission(db, event, VIDEO, "", "")
    assert db.scalars(select(QueueItem).where(QueueItem.event_id == event.id)).all().__len__() == 1
