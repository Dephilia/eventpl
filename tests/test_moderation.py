from sqlalchemy import select

from app.models import AuditEvent, Event, SubmissionStatus
from app.services import create_submission, moderate


def test_submission_and_moderation_audit(db):
    event = Event(name="Test")
    db.add(event)
    db.commit()
    submission = create_submission(db, event, "https://youtu.be/dQw4w9WgXcQ", "A", "hello")
    assert submission.status == SubmissionStatus.pending
    moderate(db, event, submission, SubmissionStatus.approved, "admin")
    assert submission.status == SubmissionStatus.approved
    actions = db.scalars(select(AuditEvent.action).where(AuditEvent.event_id == event.id)).all()
    assert actions == ["submit", "approved"]
