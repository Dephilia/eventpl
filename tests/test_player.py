from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.models import AuditEvent, Event, QueueItem, QueueState, Submission
from app.services import (
    claim_next,
    complete_playback,
    create_playback_device,
    fail_playback,
    stop_playback,
)


def queued_item(db, event: Event, external_id: str) -> QueueItem:
    submission = Submission(
        event_id=event.id,
        external_id=external_id,
        canonical_url=f"https://www.youtube.com/watch?v={external_id}",
    )
    db.add(submission)
    db.flush()
    item = QueueItem(event_id=event.id, submission_id=submission.id, position=event.queue_items[-1].position + 1 if event.queue_items else 1)
    db.add(item)
    db.commit()
    return item


def test_player_claims_in_order_and_completion_releases_lease(db):
    event = Event(name="Playback")
    db.add(event)
    db.commit()
    first = queued_item(db, event, "first-video")
    second = queued_item(db, event, "second-video")
    device, _ = create_playback_device(db, event, "TV", "admin")

    claimed = claim_next(db, device)
    assert claimed.id == first.id
    assert claimed.state is QueueState.claimed
    assert db.scalar(select(QueueItem).where(QueueItem.id == second.id)).state is QueueState.queued
    complete_playback(db, device, first.id)

    assert db.get(QueueItem, first.id).state is QueueState.completed
    assert device.current_queue_item_id is None
    assert claim_next(db, device).id == second.id


def test_player_failure_and_stop_release_items_without_blocking_queue(db):
    event = Event(name="Playback")
    db.add(event)
    db.commit()
    failed = queued_item(db, event, "failed-video")
    next_item = queued_item(db, event, "next-video")
    next_item.position = 2
    db.commit()
    device, _ = create_playback_device(db, event, "TV", "admin")

    assert claim_next(db, device).id == failed.id
    fail_playback(db, device, failed.id, "embed disabled")
    assert db.get(QueueItem, failed.id).state is QueueState.failed
    assert claim_next(db, device).id == next_item.id

    stop_playback(db, device, next_item.id, "operator stopped")
    assert db.get(QueueItem, next_item.id).state is QueueState.expired
    assert db.get(QueueItem, next_item.id).reason == "operator stopped"
    assert db.scalar(select(AuditEvent).where(AuditEvent.action == "playback_stop")) is not None


def test_expired_player_lease_is_recorded_and_reclaimable(db):
    event = Event(name="Playback")
    db.add(event)
    db.commit()
    item = queued_item(db, event, "stale-video")
    device, _ = create_playback_device(db, event, "TV", "admin")
    claimed = claim_next(db, device)
    claimed.lease_expires_at = datetime.now(UTC) - timedelta(seconds=1)
    db.commit()

    reclaimed = claim_next(db, device)
    assert db.get(QueueItem, item.id).state is QueueState.expired
    assert db.get(QueueItem, item.id).reason == "Playback lease expired"
    assert reclaimed is None
    assert db.scalar(select(AuditEvent).where(AuditEvent.action == "playback_expire")) is not None
