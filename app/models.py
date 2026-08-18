import secrets
from datetime import UTC, datetime
from enum import Enum

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy import Enum as SAEnum
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def utcnow() -> datetime:
    return datetime.now(UTC)


class EventStatus(str, Enum):
    active = "active"
    paused = "paused"
    archived = "archived"


class DuplicatePolicy(str, Enum):
    event_history = "event_history"
    active_queue = "active_queue"
    allow_all = "allow_all"


class SubmissionStatus(str, Enum):
    pending = "pending"
    approved = "approved"
    rejected = "rejected"
    deleted = "deleted"


class QueueState(str, Enum):
    queued = "queued"
    skipped = "skipped"
    removed = "removed"
    claimed = "claimed"
    playing = "playing"
    completed = "completed"
    failed = "failed"
    expired = "expired"


class Event(Base):
    __tablename__ = "events"
    id: Mapped[int] = mapped_column(primary_key=True)
    public_token: Mapped[str] = mapped_column(String(64), unique=True, index=True, default=lambda: secrets.token_urlsafe(24))
    name: Mapped[str] = mapped_column(String(200))
    topic: Mapped[str] = mapped_column(String(1000), default="")
    event_date: Mapped[str | None] = mapped_column(String(40), nullable=True)
    status: Mapped[EventStatus] = mapped_column(SAEnum(EventStatus), default=EventStatus.active)
    max_video_duration: Mapped[int] = mapped_column(Integer, default=900)
    max_queue_length: Mapped[int] = mapped_column(Integer, default=100)
    allow_youtube: Mapped[bool] = mapped_column(Boolean, default=True)
    allow_niconico: Mapped[bool] = mapped_column(Boolean, default=False)
    duplicate_policy: Mapped[DuplicatePolicy] = mapped_column(
        SAEnum(DuplicatePolicy, values_callable=lambda values: [policy.value for policy in values]),
        default=DuplicatePolicy.event_history,
        nullable=False,
    )
    require_approval: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    playback_command: Mapped[str] = mapped_column(String(20), default="none")
    playback_command_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    playback_errors_cleared_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    submissions: Mapped[list["Submission"]] = relationship(back_populates="event")
    queue_items: Mapped[list["QueueItem"]] = relationship(back_populates="event")
    playback_devices: Mapped[list["PlaybackDevice"]] = relationship(back_populates="event")
    admin_access: Mapped[list["EventAdminAccess"]] = relationship(back_populates="event", cascade="all, delete-orphan")


class EventAdminAccess(Base):
    __tablename__ = "event_admin_access"
    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id"), index=True)
    admin_username: Mapped[str] = mapped_column(String(100), index=True)
    event: Mapped[Event] = relationship(back_populates="admin_access")

    __table_args__ = (UniqueConstraint("event_id", "admin_username", name="uq_event_admin_access"),)


class Submission(Base):
    __tablename__ = "submissions"
    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id"), index=True)
    provider: Mapped[str] = mapped_column(String(30), default="youtube")
    external_id: Mapped[str] = mapped_column(String(32), index=True)
    canonical_url: Mapped[str] = mapped_column(String(200))
    title: Mapped[str | None] = mapped_column(String(500), nullable=True)
    channel_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    thumbnail_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    requester_name: Mapped[str] = mapped_column(String(80), default="")
    requester_message: Mapped[str] = mapped_column(String(500), default="")
    duration_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[SubmissionStatus] = mapped_column(SAEnum(SubmissionStatus), default=SubmissionStatus.pending, index=True)
    submitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    moderated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    moderated_by: Mapped[str | None] = mapped_column(String(100), nullable=True)
    event: Mapped[Event] = relationship(back_populates="submissions")
    queue_item: Mapped["QueueItem | None"] = relationship(back_populates="submission", uselist=False)


class QueueItem(Base):
    __tablename__ = "queue_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id"), index=True)
    submission_id: Mapped[int] = mapped_column(ForeignKey("submissions.id"), unique=True, index=True)
    position: Mapped[int] = mapped_column(Integer)
    state: Mapped[QueueState] = mapped_column(SAEnum(QueueState), default=QueueState.queued, index=True)
    reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    provider_error_code: Mapped[str | None] = mapped_column(String(30), nullable=True)
    normalized_reason: Mapped[str | None] = mapped_column(String(80), nullable=True)
    claimed_by_device_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    state_changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    event: Mapped[Event] = relationship(back_populates="queue_items")
    submission: Mapped[Submission] = relationship(back_populates="queue_item")

    __table_args__ = (
        Index("ix_queue_items_active_order", "event_id", "state", "position", "id"),
        Index(
            "uq_queue_items_active_position",
            "event_id",
            "position",
            unique=True,
            sqlite_where=text("state = 'queued'"),
        ).ddl_if(dialect="sqlite"),
    )


class PlaybackDevice(Base):
    __tablename__ = "playback_devices"
    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    token_hash: Mapped[str] = mapped_column(String(300))
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="active", index=True)
    current_queue_item_id: Mapped[int | None] = mapped_column(ForeignKey("queue_items.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    event: Mapped[Event] = relationship(back_populates="playback_devices")


class AuditEvent(Base):
    __tablename__ = "audit_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id"), index=True)
    actor_type: Mapped[str] = mapped_column(String(20))
    actor_id: Mapped[str] = mapped_column(String(100), default="")
    action: Mapped[str] = mapped_column(String(40))
    target_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
