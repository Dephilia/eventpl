import json

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.models import (
    AuditEvent,
    Event,
    EventStatus,
    QueueItem,
    QueueState,
    Submission,
    SubmissionStatus,
)
from app.services import finish_queue_item, moderate, reorder_queue


def submission(db, event, external_id):
    item = Submission(event_id=event.id, external_id=external_id, canonical_url=f"https://youtu.be/{external_id}")
    db.add(item)
    db.commit()
    return item


def approve(db, event, item):
    moderate(db, event, item, SubmissionStatus.approved, "admin")
    return db.scalar(select(QueueItem).where(QueueItem.submission_id == item.id))


def test_approval_enqueues_and_audits_enqueue_payload(db):
    event = Event(name="Queue", max_queue_length=2)
    db.add(event)
    db.commit()
    item = submission(db, event, "one")
    queue_item = approve(db, event, item)

    assert item.status is SubmissionStatus.approved
    assert (queue_item.position, queue_item.state) == (1, QueueState.queued)
    audit_event = db.scalar(select(AuditEvent).where(AuditEvent.action == "approved"))
    assert json.loads(audit_event.payload_json) == {"queue_item_id": queue_item.id, "position": 1, "queue_action": "enqueue"}


def test_queue_full_leaves_submission_pending(db):
    event = Event(name="Queue", max_queue_length=1)
    db.add(event)
    db.commit()
    approve(db, event, submission(db, event, "one"))
    pending = submission(db, event, "two")

    with pytest.raises(ValueError, match="Queue is full"):
        moderate(db, event, pending, SubmissionStatus.approved, "admin")
    db.refresh(pending)
    assert pending.status is SubmissionStatus.pending
    assert db.scalar(select(QueueItem).where(QueueItem.submission_id == pending.id)) is None


def test_ordering_and_reorder_actions(db):
    event = Event(name="Queue")
    db.add(event)
    db.commit()
    first = approve(db, event, submission(db, event, "one"))
    second = approve(db, event, submission(db, event, "two"))
    third = approve(db, event, submission(db, event, "three"))

    reorder_queue(db, event, third.id, "top", "admin")
    db.expire_all()
    assert db.scalars(select(QueueItem).where(QueueItem.state == QueueState.queued).order_by(QueueItem.position)).all() == [third, first, second]
    reorder_queue(db, event, third.id, "down", "admin")
    with pytest.raises(ValueError, match="Cannot move item up"):
        reorder_queue(db, event, first.id, "up", "admin")


def test_remove_skip_preserve_history_and_reject_repeated_actions(db):
    event = Event(name="Queue")
    db.add(event)
    db.commit()
    removed = approve(db, event, submission(db, event, "one"))
    skipped = approve(db, event, submission(db, event, "two"))

    finish_queue_item(db, event, removed.id, QueueState.removed, "duplicate", "admin")
    finish_queue_item(db, event, skipped.id, QueueState.skipped, "not suitable", "admin")
    db.expire_all()
    assert db.get(QueueItem, removed.id).state is QueueState.removed
    assert db.get(QueueItem, skipped.id).state is QueueState.skipped
    assert db.get(QueueItem, removed.id).submission.status is SubmissionStatus.approved
    with pytest.raises(ValueError, match="Only queued"):
        finish_queue_item(db, event, removed.id, QueueState.removed, "again", "admin")
    actions = db.scalars(select(AuditEvent.action).where(AuditEvent.event_id == event.id)).all()
    assert actions[-2:] == ["queue_removed", "queue_skipped"]


def test_paused_and_archived_events_reject_queue_mutations(db):
    for status in (EventStatus.paused, EventStatus.archived):
        event = Event(name=f"{status.value} queue", status=status)
        db.add(event)
        db.commit()
        pending = submission(db, event, status.value)

        with pytest.raises(ValueError, match=f"Event is {status.value}"):
            moderate(db, event, pending, SubmissionStatus.approved, "admin")
        assert db.scalar(select(QueueItem).where(QueueItem.event_id == event.id)) is None


def test_paused_and_archived_events_reject_existing_queue_mutations(db):
    for status in (EventStatus.paused, EventStatus.archived):
        event = Event(name=f"{status.value} existing queue")
        db.add(event)
        db.commit()
        item = approve(db, event, submission(db, event, f"{status.value}-existing"))
        event.status = status
        db.commit()

        with pytest.raises(ValueError, match=f"Event is {status.value}"):
            reorder_queue(db, event, item.id, "top", "admin")
        with pytest.raises(ValueError, match=f"Event is {status.value}"):
            finish_queue_item(db, event, item.id, QueueState.skipped, "later", "admin")
        assert db.get(QueueItem, item.id).state is QueueState.queued


def test_repeated_approval_does_not_create_duplicate_queue_item(db):
    event = Event(name="Concurrent approval")
    db.add(event)
    db.commit()
    pending = submission(db, event, "same")
    other_session = type(db)(bind=db.get_bind())
    try:
        stale = other_session.get(Submission, pending.id)
        approve(db, event, pending)
        with pytest.raises(ValueError, match="(Only pending|Could not approve submission)"):
            moderate(other_session, other_session.get(Event, event.id), stale, SubmissionStatus.approved, "admin-2")
        assert db.scalar(select(QueueItem).where(QueueItem.submission_id == pending.id)) is not None
        assert db.scalar(select(QueueItem.submission_id).where(QueueItem.event_id == event.id)) == pending.id
    finally:
        other_session.close()


def test_remove_after_reorder_compacts_remaining_positions(db):
    event = Event(name="Compaction queue")
    db.add(event)
    db.commit()
    first = approve(db, event, submission(db, event, "compact-one"))
    second = approve(db, event, submission(db, event, "compact-two"))

    reorder_queue(db, event, second.id, "top", "admin")
    finish_queue_item(db, event, second.id, QueueState.removed, "operator removed", "admin")

    db.expire_all()
    remaining = db.get(QueueItem, first.id)
    removed = db.get(QueueItem, second.id)
    assert remaining.position == 1
    assert remaining.state is QueueState.queued
    assert removed.state is QueueState.removed


def test_active_positions_are_unique_after_reorder_and_audit_has_prior_position(db):
    event = Event(name="Audit queue")
    db.add(event)
    db.commit()
    first = approve(db, event, submission(db, event, "audit-one"))
    second = approve(db, event, submission(db, event, "audit-two"))
    reorder_queue(db, event, second.id, "top", "admin")
    payload = json.loads(db.scalars(select(AuditEvent.payload_json).where(AuditEvent.action == "queue_top")).one())
    assert payload == {"prior_state": "queued", "prior_position": 2, "position": 1}
    positions = db.scalars(select(QueueItem.position).where(QueueItem.event_id == event.id, QueueItem.state == QueueState.queued)).all()
    assert sorted(positions) == [1, 2]
    finish_queue_item(db, event, second.id, QueueState.skipped, "later", "admin")
    payload = json.loads(db.scalars(select(AuditEvent.payload_json).where(AuditEvent.action == "queue_skipped")).one())
    assert payload == {"prior_state": "queued", "prior_position": 1, "state": "skipped", "reason": "later"}
    assert db.get(QueueItem, first.id).position == 1


def test_sqlite_foreign_keys_reject_orphan_queue_item_if_enabled(db):
    if db.get_bind().dialect.name != "sqlite":
        pytest.skip("SQLite-specific foreign-key check")
    assert db.connection().exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
    db.add(QueueItem(event_id=999, submission_id=999, position=1))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_queue_item_event_scope(db):
    first_event = Event(name="First")
    second_event = Event(name="Second")
    db.add_all([first_event, second_event])
    db.commit()
    item = approve(db, first_event, submission(db, first_event, "one"))
    with pytest.raises(LookupError, match="not found"):
        reorder_queue(db, second_event, item.id, "top", "admin")
