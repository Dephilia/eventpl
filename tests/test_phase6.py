import json

from sqlalchemy import select

from app.models import AuditEvent, Event, QueueItem, QueueState, Submission
from app.providers import MediaMetadata, ParsedMedia, YouTubeAdapter
from app.services import claim_next, create_playback_device, create_submission, fail_playback


class StubAdapter:
    def __init__(self, metadata=None, error=None):
        self.metadata = metadata
        self.error = error

    def parse_url(self, value):
        return ParsedMedia("youtube", "dQw4w9WgXcQ", "https://www.youtube.com/watch?v=dQw4w9WgXcQ")

    def get_metadata(self, media_id):
        if self.error:
            raise self.error
        return self.metadata

    def create_player_config(self, media_id):
        return {"provider": "youtube", "video_id": media_id}


def test_metadata_adapter_is_injected_and_safe_thumbnail_is_optional(db):
    event = Event(name="Metadata")
    db.add(event)
    db.commit()
    submission = create_submission(
        db,
        event,
        "https://youtu.be/dQw4w9WgXcQ",
        "guest",
        "",
        adapter=StubAdapter(MediaMetadata("Song <title>", "Channel & Co", "https://i.ytimg.com/vi/x/default.jpg")),
    )
    assert submission.title == "Song <title>"
    assert submission.channel_name == "Channel & Co"
    assert submission.thumbnail_url.startswith("https://i.ytimg.com/")


def test_metadata_failure_keeps_canonical_fallback(db):
    event = Event(name="Fallback")
    db.add(event)
    db.commit()
    submission = create_submission(db, event, "https://youtu.be/dQw4w9WgXcQ", "", "", adapter=StubAdapter(error=TimeoutError()))
    assert submission.title is None
    assert submission.canonical_url.endswith("dQw4w9WgXcQ")


def test_provider_error_normalization_and_unsafe_thumbnail():
    assert YouTubeAdapter.normalize_error(101) == ("101", "embed_disabled")
    assert YouTubeAdapter.normalize_error(100) == ("100", "video_unavailable")
    assert YouTubeAdapter.normalize_error(999) == ("999", "provider_error")
    metadata = YouTubeAdapter(metadata_provider=lambda _: MediaMetadata("x", "y", "https://evil.example/x"))
    assert metadata.get_metadata("dQw4w9WgXcQ").thumbnail_url is None


def test_player_endpoint_returns_metadata_and_records_normalized_failure(client):
    test_client, session_factory = client
    db = session_factory()
    event = Event(name="Endpoint metadata")
    db.add(event)
    db.flush()
    submission = Submission(
        event_id=event.id,
        external_id="dQw4w9WgXcQ",
        canonical_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        title="Endpoint title <unsafe>",
        channel_name="Uploader & Co",
    )
    db.add(submission)
    db.flush()
    item = QueueItem(event_id=event.id, submission_id=submission.id, position=1)
    db.add(item)
    db.commit()
    _device, token = create_playback_device(db, event, "TV", "admin")
    event_id, item_id = event.id, item.id
    db.close()

    base = f"/e/{event_id}/player/{token}"
    claimed = test_client.post(base + "/next")
    assert claimed.status_code == 200
    assert claimed.json()["item"]["display_title"] == "Endpoint title <unsafe>"
    failure = test_client.post(base + "/failure", json={"item_id": item_id, "provider_error_code": 101})
    assert failure.status_code == 200
    assert failure.json()["normalized_reason"] == "embed_disabled"
    db = session_factory()
    failed = db.get(QueueItem, item_id)
    audit = db.scalar(select(AuditEvent).where(AuditEvent.action == "playback_failed"))
    assert failed.state is QueueState.failed
    assert failed.provider_error_code == "101"
    assert failed.normalized_reason == "embed_disabled"
    assert "media_title" in json.loads(audit.payload_json)
    db.close()


def test_clear_playback_errors_hides_dashboard_only_and_preserves_history(client):
    test_client, session_factory = client
    db = session_factory()
    event = Event(name="Clear errors")
    db.add(event)
    db.flush()
    submission = Submission(event_id=event.id, external_id="dQw4w9WgXcQ", canonical_url="https://youtu.be/dQw4w9WgXcQ", title="Failed title")
    db.add(submission)
    db.flush()
    item = QueueItem(event_id=event.id, submission_id=submission.id, position=1)
    db.add(item)
    db.commit()
    device, _token = create_playback_device(db, event, "TV", "admin")
    claimed = claim_next(db, device)
    fail_playback(db, device, claimed.id, "embed unavailable", provider_error_code="101", normalized_reason="embed_disabled")
    item_id, event_id = item.id, event.id
    db.close()

    page = test_client.get("/admin/login")
    import re
    csrf = re.search(r'name="csrf_token" value="([^"]+)"', page.text).group(1)
    test_client.post("/admin/login", data={"username": "admin", "password": "local-admin-password", "csrf_token": csrf}, follow_redirects=False)
    dashboard = test_client.get("/admin")
    assert "Failed title" in dashboard.text
    token = re.search(r'name="csrf_token" value="([^"]+)"', dashboard.text).group(1)
    response = test_client.post(f"/admin/events/{event_id}/playback-errors/clear", data={"csrf_token": token}, headers={"Accept": "application/json"})
    assert response.status_code == 200
    cleared_dashboard = test_client.get("/admin").text
    assert "No failed playback items." in cleared_dashboard
    assert "Failed title" in cleared_dashboard
    db = session_factory()
    assert db.get(QueueItem, item_id).state is QueueState.failed
    assert db.scalar(select(AuditEvent).where(AuditEvent.action == "playback_failed")) is not None
    assert db.scalar(select(AuditEvent).where(AuditEvent.action == "playback_errors_cleared")) is not None
    db.close()


def test_admin_renders_title_fallback_and_escaped_metadata(client):
    test_client, session_factory = client
    db = session_factory()
    event = Event(name="Escaping")
    db.add(event)
    db.flush()
    titled = Submission(event_id=event.id, external_id="titled", canonical_url="https://youtu.be/titled", title='<script>alert("x")</script>', channel_name="A & B")
    fallback = Submission(event_id=event.id, external_id="fallback", canonical_url="https://youtu.be/fallback")
    db.add_all([titled, fallback])
    db.commit()
    db.close()
    page = test_client.get("/admin/login")
    import re
    csrf = re.search(r'name="csrf_token" value="([^"]+)"', page.text).group(1)
    test_client.post("/admin/login", data={"username": "admin", "password": "local-admin-password", "csrf_token": csrf}, follow_redirects=False)
    dashboard = test_client.get("/admin")
    assert "&lt;script&gt;alert(&#34;x&#34;)&lt;/script&gt;" in dashboard.text
    assert "https://youtu.be/fallback" in dashboard.text
    assert "<script>alert(\"x\")</script>" not in dashboard.text
