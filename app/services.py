import json
import secrets
import threading
import time
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from app.models import (
    AuditEvent,
    DuplicatePolicy,
    Event,
    EventStatus,
    PlaybackDevice,
    QueueItem,
    QueueState,
    Submission,
    SubmissionStatus,
)
from app.providers import (
    MetadataUnavailable,
    ProviderAdapter,
    SearchUnavailable,
    YouTubeAdapter,
    YouTubeDataApiClient,
)

ACTIVE_QUEUE_STATES = {QueueState.queued, QueueState.claimed, QueueState.playing}
LEASE_SECONDS = 30
MAX_PLAYBACK_REASON = 200
_SUBMISSION_LOCKS: dict[int, threading.RLock] = {}
_SUBMISSION_LOCKS_GUARD = threading.Lock()
_SEARCH_BUCKETS: dict[tuple[int, str], list[float]] = {}
_SEARCH_BUCKETS_GUARD = threading.Lock()
SEARCH_WINDOW_SECONDS = 60


def _submission_lock(event_id: int) -> threading.RLock:
    with _SUBMISSION_LOCKS_GUARD:
        return _SUBMISSION_LOCKS.setdefault(event_id, threading.RLock())


def _now() -> datetime:
    return datetime.now(UTC)


def _aware(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


def _playback_audit(db: Session, event_id: int, action: str, target_id: int | None, device: PlaybackDevice, payload: dict | None = None) -> None:
    payload = dict(payload or {})
    item = db.get(QueueItem, target_id) if target_id else None
    if item and item.submission:
        payload.setdefault("media_title", item.submission.title or item.submission.canonical_url or item.submission.external_id)
        payload.setdefault("canonical_url", item.submission.canonical_url)
    db.add(AuditEvent(event_id=event_id, actor_type="device", actor_id=str(device.id), action=action, target_id=target_id, payload_json=json.dumps(payload)))


def provider_adapter(provider: str) -> ProviderAdapter:
    """Return the explicit adapter boundary for a supported provider."""
    if provider == "youtube":
        from app.config import get_settings
        settings = get_settings()
        metadata = YouTubeDataApiClient(settings.youtube_data_api_key) if settings.youtube_data_api_key else None
        return YouTubeAdapter(metadata_provider=metadata)
    raise ValueError("Unsupported media provider")


def _consume_search_quota(event_id: int, client_key: str, limit: int) -> None:
    """Apply a small process-local fixed-window limit before calling Google.

    This intentionally fails closed per worker process. Deployments with more
    than one worker should put an equivalent limit at the edge as well; the
    provider API key must never be treated as an unlimited public search proxy.
    """
    now = time.monotonic()
    bucket_key = (event_id, client_key[:100] or "unknown")
    with _SEARCH_BUCKETS_GUARD:
        calls = [stamp for stamp in _SEARCH_BUCKETS.get(bucket_key, []) if now - stamp < SEARCH_WINDOW_SECONDS]
        if len(calls) >= limit:
            raise SearchUnavailable("Search rate limit reached; try again shortly")
        calls.append(now)
        _SEARCH_BUCKETS[bucket_key] = calls


def search_youtube(event: Event, query: str, client_key: str) -> list:
    """Search through the official API only; return unpersisted selectable results."""
    from app.config import get_settings

    _require_active_event(event)
    if not event.allow_youtube:
        raise ValueError("YouTube submissions and search are disabled for this event")
    settings = get_settings()
    if not settings.youtube_search_configured:
        raise SearchUnavailable("YouTube search is not configured; paste a YouTube URL instead")
    bounded_query = str(query).strip()
    if not 1 <= len(bounded_query) <= 100:
        raise ValueError("Search query must be between 1 and 100 characters")
    _consume_search_quota(event.id, client_key, settings.youtube_search_rate_limit_per_minute)
    client = YouTubeDataApiClient(
        settings.effective_youtube_search_api_key,
        max_results=settings.youtube_search_max_results,
    )
    payload = client.search(bounded_query)
    return list(YouTubeAdapter().search_results(payload, max_results=settings.youtube_search_max_results).results)


def create_playback_device(db: Session, event: Event, name: str, admin: str) -> tuple[PlaybackDevice, str]:
    _require_active_event(event)
    name = name.strip()
    if not name or len(name) > 100:
        raise ValueError("Device name is required and must be at most 100 characters")
    raw = secrets.token_urlsafe(32)
    device = PlaybackDevice(event_id=event.id, name=name, token_hash=token_hash(raw))
    db.add(device)
    db.flush()
    audit(db, event.id, "playback_device_created", device.id, admin, {"device_name": name})
    db.commit()
    db.refresh(device)
    return device, raw


def token_hash(token: str) -> str:
    from app.security import token_hash as _hash
    return _hash(token)


def authenticate_playback_device(db: Session, event_id: int | None, token: str) -> PlaybackDevice:
    if not token or len(token) > 200:
        raise LookupError("Invalid player token")
    from app.security import verify_password
    devices = db.scalars(select(PlaybackDevice).where(PlaybackDevice.status == "active")).all()
    for device in devices:
        if verify_password(token, device.token_hash):
            if event_id is not None and device.event_id != event_id:
                raise LookupError("Invalid or revoked player token")
            event = db.get(Event, device.event_id)
            if event and event.status is EventStatus.active:
                return device
    raise LookupError("Invalid or revoked player token")


def _expire_stale(db: Session, event_id: int, now: datetime) -> None:
    items = db.scalars(select(QueueItem).where(QueueItem.event_id == event_id, QueueItem.state.in_((QueueState.claimed, QueueState.playing)))).all()
    for item in items:
        if _aware(item.lease_expires_at) and _aware(item.lease_expires_at) <= now:
            prior = item.state.value
            item.state = QueueState.expired
            item.reason = "Playback lease expired"
            item.state_changed_at = now
            device = db.get(PlaybackDevice, item.claimed_by_device_id) if item.claimed_by_device_id else None
            if device:
                if device.current_queue_item_id == item.id:
                    device.current_queue_item_id = None
                _playback_audit(db, event_id, "playback_expire", item.id, device, {"prior_state": prior})
            else:
                audit(db, event_id, "playback_expire", item.id, "system", {"prior_state": prior})


def claim_next(db: Session, device: PlaybackDevice) -> QueueItem | None:
    event = db.get(Event, device.event_id)
    if not event or event.status is not EventStatus.active:
        raise ValueError("Event is not active")
    now = _now()
    _expire_stale(db, event.id, now)
    old = db.scalar(select(QueueItem).where(QueueItem.id == device.current_queue_item_id)) if device.current_queue_item_id else None
    if old and old.state in {QueueState.claimed, QueueState.playing} and old.claimed_by_device_id == device.id and (_aware(old.lease_expires_at) or now) > now:
        raise ValueError("Device already has a leased queue item")
    # An explicit Start is the acknowledgement that clears a prior admin blank/stop command.
    if event.playback_command != "none":
        event.playback_command = "none"
        event.playback_command_at = now

    # Claim with a conditional UPDATE rather than relying on a select followed by
    # an in-memory state change. Two player requests can otherwise select the same
    # queued row before either transaction commits.
    while True:
        candidate = db.scalar(
            select(QueueItem)
            .where(QueueItem.event_id == event.id, QueueItem.state == QueueState.queued)
            .order_by(QueueItem.position, QueueItem.id)
        )
        if candidate is None:
            device.last_seen_at = now
            db.commit()
            return None
        lease_expires_at = now + timedelta(seconds=LEASE_SECONDS)
        result = db.execute(
            update(QueueItem)
            .where(
                QueueItem.id == candidate.id,
                QueueItem.event_id == event.id,
                QueueItem.state == QueueState.queued,
            )
            .values(
                state=QueueState.claimed,
                claimed_by_device_id=device.id,
                lease_expires_at=lease_expires_at,
                state_changed_at=now,
            )
        )
        if result.rowcount != 1:
            db.expire_all()
            continue
        device.current_queue_item_id = candidate.id
        device.last_seen_at = now
        _playback_audit(db, event.id, "playback_claim", candidate.id, device, {"lease_seconds": LEASE_SECONDS})
        db.commit()
        return db.get(QueueItem, candidate.id)


def _owned_item(db: Session, device: PlaybackDevice, item_id: int) -> QueueItem:
    item = db.get(QueueItem, item_id)
    if not item or item.event_id != device.event_id:
        raise LookupError("Queue item not found")
    if item.claimed_by_device_id != device.id:
        raise PermissionError("Queue item is claimed by another device")
    if item.state not in {QueueState.claimed, QueueState.playing}:
        raise ValueError("Queue item lease is no longer active")
    if not _aware(item.lease_expires_at) or _aware(item.lease_expires_at) <= _now():
        item.state = QueueState.expired
        item.reason = "Playback lease expired"
        item.state_changed_at = _now()
        _playback_audit(db, device.event_id, "playback_expire", item.id, device, {"prior_state": "claimed", "reason": item.reason})
        db.commit()
        raise ValueError("Queue item lease has expired")
    return item


def playback_heartbeat(db: Session, device: PlaybackDevice, item_id: int, status: str) -> QueueItem:
    event = db.get(Event, device.event_id)
    if event and event.playback_command in {"stop", "blank"}:
        raise ValueError("Playback is stopped by the administrator")
    if status not in {"claimed", "playing", "paused"}:
        raise ValueError("Invalid playback status")
    item = _owned_item(db, device, item_id)
    # paused is reported but remains playing/claimed server state; a client cannot complete it.
    if status == "playing":
        item.state = QueueState.playing
    item.lease_expires_at = _now() + timedelta(seconds=LEASE_SECONDS)
    item.state_changed_at = _now()
    device.last_seen_at = _now()
    _playback_audit(db, device.event_id, "playback_heartbeat", item.id, device, {"status": status})
    db.commit()
    return item


def _finish_playback(
    db: Session,
    device: PlaybackDevice,
    item_id: int,
    state: QueueState,
    reason: str | None = None,
    *,
    provider_error_code: str | None = None,
    normalized_reason: str | None = None,
) -> QueueItem:
    if state not in {QueueState.completed, QueueState.failed, QueueState.skipped}:
        raise ValueError("Invalid playback transition")
    item = _owned_item(db, device, item_id)
    prior = item.state.value
    item.state = state
    item.reason = (reason or "").strip()[:MAX_PLAYBACK_REASON] or None
    item.provider_error_code = (provider_error_code or "").strip()[:30] or None
    item.normalized_reason = (normalized_reason or "").strip()[:80] or None
    item.lease_expires_at = None
    item.state_changed_at = _now()
    if device.current_queue_item_id == item.id:
        device.current_queue_item_id = None
    device.last_seen_at = _now()
    payload = {"prior_state": prior}
    if item.reason:
        payload["reason"] = item.reason
    if item.provider_error_code:
        payload["provider_error_code"] = item.provider_error_code
    if item.normalized_reason:
        payload["normalized_reason"] = item.normalized_reason
    _playback_audit(db, device.event_id, f"playback_{state.value}", item.id, device, payload)
    db.commit()
    return item


def complete_playback(db: Session, device: PlaybackDevice, item_id: int) -> QueueItem:
    return _finish_playback(db, device, item_id, QueueState.completed)


def fail_playback(
    db: Session,
    device: PlaybackDevice,
    item_id: int,
    reason: str,
    *,
    provider_error_code: str | None = None,
    normalized_reason: str | None = None,
) -> QueueItem:
    return _finish_playback(
        db,
        device,
        item_id,
        QueueState.failed,
        reason,
        provider_error_code=provider_error_code,
        normalized_reason=normalized_reason,
    )


def skip_playback(db: Session, device: PlaybackDevice, item_id: int, reason: str) -> QueueItem:
    return _finish_playback(db, device, item_id, QueueState.skipped, reason)


def continue_after_failed_playback(db: Session, device: PlaybackDevice, item_id: int) -> QueueItem:
    """Acknowledge a failed item before the player claims the next item."""
    item = db.get(QueueItem, item_id)
    if not item or item.event_id != device.event_id:
        raise LookupError("Queue item not found")
    if item.state is not QueueState.failed:
        raise ValueError("Only failed items can be skipped")
    audit(
        db,
        device.event_id,
        "playback_skip_failed",
        item.id,
        str(device.id),
        {"media_title": item.submission.title or item.submission.canonical_url or item.submission.external_id},
        actor_type="device",
    )
    db.commit()
    return item


def retry_playback(db: Session, device: PlaybackDevice, item_id: int) -> QueueItem:
    """Put a failed item at the end of this event's queue for an explicit retry."""
    item = db.get(QueueItem, item_id)
    if not item or item.event_id != device.event_id:
        raise LookupError("Queue item not found")
    if item.state is not QueueState.failed:
        raise ValueError("Only failed items can be retried")
    active = db.scalars(
        select(QueueItem).where(
            QueueItem.event_id == device.event_id,
            QueueItem.state == QueueState.queued,
        )
    ).all()
    item.position = max((candidate.position for candidate in active), default=0) + 1
    item.state = QueueState.queued
    item.reason = None
    item.provider_error_code = None
    item.normalized_reason = None
    item.claimed_by_device_id = None
    item.lease_expires_at = None
    item.state_changed_at = _now()
    audit(db, device.event_id, "playback_retry", item.id, str(device.id), {"position": item.position, "media_title": item.submission.title or item.submission.canonical_url or item.submission.external_id}, actor_type="device")
    db.commit()
    return item


def stop_playback(db: Session, device: PlaybackDevice, item_id: int, reason: str = "Player stopped") -> QueueItem:
    """Release a player lease without reporting that the item completed."""
    item = _owned_item(db, device, item_id)
    prior = item.state.value
    item.state = QueueState.expired
    item.reason = reason.strip()[:MAX_PLAYBACK_REASON] or "Player stopped"
    item.lease_expires_at = None
    item.state_changed_at = _now()
    if device.current_queue_item_id == item.id:
        device.current_queue_item_id = None
    device.last_seen_at = _now()
    _playback_audit(db, device.event_id, "playback_stop", item.id, device, {"prior_state": prior, "reason": item.reason})
    db.commit()
    return item


def set_playback_command(db: Session, event: Event, command: str, admin: str) -> None:
    _require_active_event(event)
    if command not in {"stop", "blank"}:
        raise ValueError("Invalid playback command")
    now = _now()
    event.playback_command = command
    event.playback_command_at = now
    # Stop/blank releases a live lease without pretending that the video completed.
    devices = db.scalars(select(PlaybackDevice).where(PlaybackDevice.event_id == event.id)).all()
    for device in devices:
        if not device.current_queue_item_id:
            continue
        item = db.get(QueueItem, device.current_queue_item_id)
        if item and item.state in {QueueState.claimed, QueueState.playing}:
            item.state = QueueState.expired
            item.reason = "Playback stopped by administrator"
            item.lease_expires_at = None
            item.state_changed_at = now
            _playback_audit(db, event.id, "playback_expire", item.id, device, {"reason": "admin_stop"})
        device.current_queue_item_id = None
    audit(db, event.id, f"playback_{command}", event.id, admin)
    db.commit()


def clear_playback_errors(db: Session, event: Event, admin: str) -> datetime:
    """Hide this event's existing playback errors without changing history/state."""
    _require_active_event(event)
    latest_error_at = db.scalar(
        select(QueueItem.state_changed_at)
        .where(QueueItem.event_id == event.id, QueueItem.state == QueueState.failed)
        .order_by(QueueItem.state_changed_at.desc())
        .limit(1)
    )
    cleared_at = _now()
    if latest_error_at and _aware(latest_error_at) and _aware(latest_error_at) >= cleared_at:
        cleared_at = _aware(latest_error_at) + timedelta(microseconds=1)
    event.playback_errors_cleared_at = cleared_at
    audit(db, event.id, "playback_errors_cleared", event.id, admin, {"cleared_at": cleared_at.isoformat()})
    db.commit()
    return cleared_at


def _error_visible(item: QueueItem, cleared_at: datetime | None) -> bool:
    return cleared_at is None or _aware(item.state_changed_at) is None or _aware(item.state_changed_at) > _aware(cleared_at)


def playback_status(db: Session, device: PlaybackDevice) -> dict:
    event = db.get(Event, device.event_id)
    _expire_stale(db, device.event_id, _now())
    db.flush()
    current = db.get(QueueItem, device.current_queue_item_id) if device.current_queue_item_id else None
    count = len(db.scalars(select(QueueItem.id).where(QueueItem.event_id == device.event_id, QueueItem.state == QueueState.queued)).all())
    db.commit()
    failed_items = db.scalars(
        select(QueueItem)
        .where(QueueItem.event_id == device.event_id, QueueItem.state == QueueState.failed)
        .order_by(QueueItem.updated_at.desc())
    ).all()
    last_failed = next(
        (item for item in failed_items if _error_visible(item, event.playback_errors_cleared_at if event else None)),
        None,
    )
    return {
        "event_name": event.name if event else "",
        "command": event.playback_command if event else "stop",
        "command_at": event.playback_command_at.isoformat() if event and event.playback_command_at else None,
        "current_queue_item_id": current.id if current else None,
        "current_title": current.submission.title if current and current.submission.title else (current.submission.canonical_url if current else None),
        "current_state": current.state.value if current else None,
        "queue_length": count,
        "last_heartbeat": device.last_seen_at.isoformat() if device.last_seen_at else None,
        "online": bool(device.last_seen_at and _aware(device.last_seen_at) >= _now() - timedelta(seconds=LEASE_SECONDS * 2)),
        "last_error": last_failed.reason if last_failed else None,
        "last_error_title": (last_failed.submission.title or last_failed.submission.canonical_url) if last_failed else None,
        "last_error_code": last_failed.provider_error_code if last_failed else None,
        "last_normalized_reason": last_failed.normalized_reason if last_failed else None,
    }


def _require_active_event(event: Event) -> None:
    if event.status is not EventStatus.active:
        raise ValueError(f"Event is {event.status.value}; it does not accept mutations")


def _rollback_as_value_error(db: Session, message: str, exc: Exception) -> None:
    db.rollback()
    raise ValueError(message) from exc


def audit(
    db: Session,
    event_id: int,
    action: str,
    target_id: int | None,
    actor: str,
    payload: dict | None = None,
    *,
    actor_type: str | None = None,
) -> None:
    db.add(
        AuditEvent(
            event_id=event_id,
            actor_type=actor_type or ("admin" if actor else "customer"),
            actor_id=actor,
            action=action,
            target_id=target_id,
            payload_json=json.dumps(payload or {}),
        )
    )


def _submission_already_exists(db: Session, event: Event, provider: str, external_id: str) -> bool:
    """Return whether this media was submitted at any point in this event."""
    return db.scalar(
        select(Submission.id).where(
            Submission.event_id == event.id,
            Submission.provider == provider,
            Submission.external_id == external_id,
        )
    ) is not None


def _active_submission_exists(db: Session, event: Event, provider: str, external_id: str, *, exclude_submission_id: int | None = None) -> bool:
    query = (
        select(QueueItem.id)
        .join(Submission, QueueItem.submission_id == Submission.id)
        .where(
            QueueItem.event_id == event.id,
            Submission.provider == provider,
            Submission.external_id == external_id,
            QueueItem.state.in_(ACTIVE_QUEUE_STATES),
        )
    )
    if exclude_submission_id is not None:
        query = query.where(Submission.id != exclude_submission_id)
    return db.scalar(query) is not None


def _duplicate_rejected(
    db: Session,
    event: Event,
    provider: str,
    external_id: str,
    *,
    exclude_submission_id: int | None = None,
) -> bool:
    if event.duplicate_policy is DuplicatePolicy.allow_all:
        return False
    if event.duplicate_policy is DuplicatePolicy.active_queue:
        return _active_submission_exists(db, event, provider, external_id, exclude_submission_id=exclude_submission_id)
    return _submission_already_exists(db, event, provider, external_id) and (
        exclude_submission_id is None
        or db.scalar(
            select(Submission.id).where(
                Submission.event_id == event.id,
                Submission.provider == provider,
                Submission.external_id == external_id,
                Submission.id != exclude_submission_id,
            )
        ) is not None
    )


def _validate_duplicate_policy(value: DuplicatePolicy | str) -> DuplicatePolicy:
    try:
        return value if isinstance(value, DuplicatePolicy) else DuplicatePolicy(value)
    except ValueError as exc:
        raise ValueError("Invalid duplicate policy") from exc


def create_submission(
    db: Session,
    event: Event,
    url: str,
    name: str,
    message: str,
    *,
    adapter: ProviderAdapter | None = None,
) -> Submission:
    # The lock closes the select-then-insert race for concurrent requests handled
    # by this process. The database transaction still owns the authoritative
    # write and rolls back the entire auto-approval flow on any failure.
    with _submission_lock(event.id):
        _require_active_event(event)
        adapter = adapter or provider_adapter("youtube")
        media = adapter.parse_url(url)
        if not event.allow_youtube:
            raise ValueError("YouTube submissions are disabled")
        if _duplicate_rejected(db, event, media.provider, media.external_id):
            if event.duplicate_policy is DuplicatePolicy.active_queue:
                raise ValueError("That video is already active in the queue")
            raise ValueError("That video has already been submitted")
        metadata = None
        try:
            metadata = adapter.get_metadata(media.external_id)
        except (MetadataUnavailable, TypeError, ValueError, LookupError, RuntimeError, OSError):
            # Metadata is an enhancement, never a reason to reject a valid URL.
            metadata = None
        submission = Submission(
            event_id=event.id,
            provider=media.provider,
            external_id=media.external_id,
            canonical_url=media.canonical_url,
            title=metadata.title if metadata else None,
            channel_name=metadata.channel_name if metadata else None,
            thumbnail_url=metadata.thumbnail_url if metadata else None,
            requester_name=name,
            requester_message=message,
        )
        db.add(submission)
        try:
            db.flush()
            audit(db, event.id, "submit", submission.id, "", actor_type="customer")
            if not event.require_approval:
                # Keep the submission and its approval/enqueue audit in the same
                # transaction. A full queue therefore cannot report success or leave
                # an invisible auto-approved submission behind.
                approve_and_enqueue(db, event, submission, "system", commit=False, automatic=True)
            db.commit()
        except ValueError:
            db.rollback()
            raise
        except (IntegrityError, OperationalError) as exc:
            _rollback_as_value_error(db, "Could not save submission", exc)
        db.refresh(submission)
        return submission


def moderate(db: Session, event: Event, submission: Submission, status: SubmissionStatus, admin: str) -> None:
    _require_active_event(event)
    if submission.event_id != event.id:
        raise ValueError("Submission is outside this event")
    if submission.status != SubmissionStatus.pending:
        raise ValueError("Only pending submissions can be moderated")
    if status not in {SubmissionStatus.approved, SubmissionStatus.rejected, SubmissionStatus.deleted}:
        raise ValueError("Invalid moderation transition")
    if status is SubmissionStatus.approved:
        approve_and_enqueue(db, event, submission, admin)
        return
    submission.status = status
    submission.moderated_at = datetime.now(UTC)
    submission.moderated_by = admin
    audit(db, event.id, status.value, submission.id, admin)
    try:
        db.commit()
    except (IntegrityError, OperationalError) as exc:
        _rollback_as_value_error(db, "Could not save moderation decision", exc)


def _active_items(db: Session, event_id: int) -> list[QueueItem]:
    """Return queue entries whose positions are administered by the queue UI."""
    return db.scalars(
        select(QueueItem)
        .where(QueueItem.event_id == event_id, QueueItem.state == QueueState.queued)
        .order_by(QueueItem.position, QueueItem.id)
    ).all()


def approve_and_enqueue(
    db: Session,
    event: Event,
    submission: Submission,
    admin: str,
    *,
    commit: bool = True,
    automatic: bool = False,
) -> QueueItem:
    """Approve a pending submission and append it to the active queue.

    ``commit=False`` is used by auto-approval so submission creation, approval,
    enqueue, and both audit records commit (or roll back) as one unit.
    """
    _require_active_event(event)
    if submission.event_id != event.id:
        raise ValueError("Submission is outside this event")
    if submission.status != SubmissionStatus.pending:
        raise ValueError("Only pending submissions can be moderated")
    if submission.duration_seconds is not None and submission.duration_seconds > event.max_video_duration:
        raise ValueError("Video exceeds the event duration limit")
    if _duplicate_rejected(db, event, submission.provider, submission.external_id, exclude_submission_id=submission.id):
        if event.duplicate_policy is DuplicatePolicy.active_queue:
            raise ValueError("That video is already active in the queue")
        raise ValueError("That video has already been submitted")
    active = _active_items(db, event.id)
    active_count = len(db.scalars(
        select(QueueItem.id).where(QueueItem.event_id == event.id, QueueItem.state.in_(ACTIVE_QUEUE_STATES))
    ).all())
    if active_count >= event.max_queue_length:
        raise ValueError("Queue is full")
    next_position = max((item.position for item in active), default=0) + 1
    submission.status = SubmissionStatus.approved
    submission.moderated_at = datetime.now(UTC)
    submission.moderated_by = admin
    item = QueueItem(event_id=event.id, submission_id=submission.id, position=next_position)
    db.add(item)
    try:
        _normalize(db, event.id)
        db.flush()
        payload = {"queue_item_id": item.id, "position": item.position, "queue_action": "enqueue"}
        if automatic:
            payload["approval_mode"] = "auto"
        audit(
            db,
            event.id,
            "approved",
            submission.id,
            admin,
            payload,
            actor_type="system" if automatic else "admin",
        )
        if commit:
            db.commit()
    except (IntegrityError, OperationalError) as exc:
        _rollback_as_value_error(db, "Could not approve submission; refresh and try again", exc)
    if commit:
        db.refresh(item)
    return item


def update_event_policies(db: Session, event: Event, admin: str, *, require_approval: bool, duplicate_policy: DuplicatePolicy | str) -> None:
    _require_active_event(event)
    policy = _validate_duplicate_policy(duplicate_policy)
    event.require_approval = require_approval
    event.duplicate_policy = policy
    audit(
        db,
        event.id,
        "settings_updated",
        event.id,
        admin,
        {"require_approval": require_approval, "duplicate_policy": policy.value},
        actor_type="admin",
    )
    try:
        db.commit()
    except (IntegrityError, OperationalError) as exc:
        _rollback_as_value_error(db, "Could not save event settings", exc)


def _get_queue_item(db: Session, event: Event, item_id: int) -> QueueItem:
    item = db.get(QueueItem, item_id)
    if not item or item.event_id != event.id:
        raise LookupError("Queue item not found")
    return item


def _normalize(db: Session, event_id: int) -> list[QueueItem]:
    # The application session deliberately disables autoflush. Flush pending
    # state/position changes before querying, otherwise a just-terminal item
    # can still be selected as queued and restore its old position.
    db.flush()
    items = _active_items(db, event_id)
    # The partial unique index protects active positions. Use temporary negative
    # positions so SQLite never observes a transient duplicate during reorder.
    for offset, item in enumerate(items, 1):
        item.position = -offset
    db.flush()
    for position, item in enumerate(items, 1):
        item.position = position
    return items


def reorder_queue(db: Session, event: Event, item_id: int, action: str, admin: str) -> QueueItem:
    """Move an active queued item, preserving deterministic position ordering."""
    _require_active_event(event)
    item = _get_queue_item(db, event, item_id)
    if item.state is not QueueState.queued:
        raise ValueError("Only queued items can be reordered")
    if action not in {"up", "down", "top"}:
        raise ValueError("Invalid queue action")
    items = _active_items(db, event.id)
    index = next(index for index, candidate in enumerate(items) if candidate.id == item.id)
    prior_position = item.position
    if action == "up" and index > 0:
        items[index - 1], items[index] = items[index], items[index - 1]
    elif action == "down" and index < len(items) - 1:
        items[index], items[index + 1] = items[index + 1], items[index]
    elif action == "top" and index > 0:
        items.insert(0, items.pop(index))
    else:
        raise ValueError(f"Cannot move item {action}")
    try:
        for offset, candidate in enumerate(items, 1):
            candidate.position = -offset
        db.flush()
        for position, candidate in enumerate(items, 1):
            candidate.position = position
        db.flush()
        audit(
            db,
            event.id,
            f"queue_{action}",
            item.id,
            admin,
            {"prior_state": QueueState.queued.value, "prior_position": prior_position, "position": item.position},
        )
        db.commit()
    except (IntegrityError, OperationalError) as exc:
        _rollback_as_value_error(db, "Could not reorder queue; refresh and try again", exc)
    db.refresh(item)
    return item


def finish_queue_item(db: Session, event: Event, item_id: int, state: QueueState, reason: str | None, admin: str) -> QueueItem:
    """Remove or skip an item while retaining its queue history."""
    _require_active_event(event)
    if state not in {QueueState.removed, QueueState.skipped}:
        raise ValueError("Invalid queue terminal state")
    item = _get_queue_item(db, event, item_id)
    if item.state is not QueueState.queued:
        raise ValueError("Only queued items can be removed or skipped")
    prior_position = item.position
    prior_state = item.state
    # Move the terminal item out of the active position range before the
    # session flushes its state change. This prevents the partial unique index
    # from observing a transient collision while the remaining items compact.
    active_count = len(_active_items(db, event.id))
    item.position = -(active_count + 1)
    item.state = state
    item.reason = reason.strip() if reason and reason.strip() else None
    item.state_changed_at = datetime.now(UTC)
    try:
        _normalize(db, event.id)
        db.flush()
        payload = {"prior_state": prior_state.value, "prior_position": prior_position, "state": state.value}
        if item.reason:
            payload["reason"] = item.reason
        audit(db, event.id, f"queue_{state.value}", item.id, admin, payload)
        db.commit()
    except (IntegrityError, OperationalError) as exc:
        _rollback_as_value_error(db, "Could not update queue item; refresh and try again", exc)
    db.refresh(item)
    return item
