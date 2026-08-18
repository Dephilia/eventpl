import re

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base, get_db
from app.main import app
from app.models import Event, EventStatus, Submission, SubmissionStatus


@pytest.fixture
def client():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine)

    def override_get_db():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client, session_factory
    app.dependency_overrides.clear()
    Base.metadata.drop_all(engine)


def csrf(response):
    return re.search(r'name="csrf_token" value="([^"]+)"', response.text).group(1)


def login(client):
    page = client.get("/admin/login")
    response = client.post(
        "/admin/login",
        data={"username": "admin", "password": "local-admin-password", "csrf_token": csrf(page)},
        follow_redirects=False,
    )
    assert response.status_code == 303


def test_authenticated_create_page_and_event_creation(client):
    test_client, session_factory = client
    login(test_client)
    page = test_client.get("/admin/create")
    assert page.status_code == 200
    assert 'name="max_queue_length"' in page.text
    response = test_client.post(
        "/admin/create",
        data={
            "name": "Launch <event>",
            "topic": "Topic & details",
            "event_date": "2026-05-03",
            "max_video_duration": "600",
            "max_queue_length": "20",
            "allow_duplicates": "on",
            "csrf_token": csrf(page),
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    event = session_factory().query(Event).one()
    assert event.name == "Launch <event>"
    dashboard = test_client.get("/admin")
    assert "Launch &lt;event&gt;" in dashboard.text
    assert "https://testserver/e/" not in dashboard.text or "http://testserver/e/" in dashboard.text


def test_invalid_event_creation_is_rejected(client):
    test_client, session_factory = client
    login(test_client)
    page = test_client.get("/admin/create")
    response = test_client.post(
        "/admin/create",
        data={
            "name": "x" * 201,
            "topic": "",
            "event_date": "",
            "max_video_duration": "900",
            "max_queue_length": "100",
            "csrf_token": csrf(page),
        },
    )
    assert response.status_code == 400
    assert session_factory().query(Event).count() == 0


def test_public_submission_and_csrf_rejection(client):
    test_client, session_factory = client
    db = session_factory()
    event = Event(name="Public event")
    db.add(event)
    db.commit()
    token = event.public_token
    db.close()

    page = test_client.get(f"/e/{token}")
    rejected = test_client.post(f"/e/{token}", data={"url": "https://youtu.be/dQw4w9WgXcQ"})
    assert rejected.status_code == 403
    response = test_client.post(
        f"/e/{token}",
        data={"url": "https://youtu.be/dQw4w9WgXcQ", "requester_name": "<guest>", "csrf_token": csrf(page)},
    )
    assert response.status_code == 200
    assert "sent to the organizer" in response.text
    submission = session_factory().query(Submission).one()
    assert submission.status == SubmissionStatus.pending
    assert "&lt;guest&gt;" not in response.text


def test_paused_and_archived_events_reject_public_submission_with_conflict(client):
    test_client, session_factory = client
    db = session_factory()
    events = [Event(name=status.value, status=status) for status in (EventStatus.paused, EventStatus.archived)]
    db.add_all(events)
    db.commit()
    tokens = [event.public_token for event in events]
    db.close()

    for token in tokens:
        page = test_client.get(f"/e/{token}")
        response = test_client.post(
            f"/e/{token}",
            data={"url": "https://youtu.be/dQw4w9WgXcQ", "csrf_token": csrf(page)},
        )
        assert response.status_code == 409
        assert "does not accept mutations" in response.text
    assert session_factory().query(Submission).count() == 0


def test_qr_requires_admin_and_returns_png(client):
    test_client, session_factory = client
    db = session_factory()
    event = Event(name="QR event")
    db.add(event)
    db.commit()
    event_id = event.id
    db.close()
    assert test_client.get(f"/admin/events/{event_id}/qr", follow_redirects=False).status_code == 303
    login(test_client)
    response = test_client.get(f"/admin/events/{event_id}/qr")
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.content.startswith(b"\x89PNG")


def test_login_logout_and_moderation_transitions(client):
    test_client, session_factory = client
    page = test_client.get("/admin/login")
    login_response = test_client.post(
        "/admin/login",
        data={"username": "admin", "password": "local-admin-password", "csrf_token": csrf(page)},
        follow_redirects=False,
    )
    assert login_response.status_code == 303
    dashboard = test_client.get("/admin", follow_redirects=False)
    assert dashboard.status_code == 303

    db = session_factory()
    event = Event(name="Moderation event")
    db.add(event)
    db.flush()
    submission = Submission(event_id=event.id, external_id="dQw4w9WgXcQ", canonical_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ")
    db.add(submission)
    db.commit()
    submission_id = submission.id
    db.close()
    dashboard = test_client.get("/admin")
    response = test_client.post(f"/admin/submissions/{submission_id}/approve", data={"csrf_token": csrf(dashboard)}, follow_redirects=False)
    assert response.status_code == 303
    dashboard = test_client.get("/admin")
    terminal = test_client.post(f"/admin/submissions/{submission_id}/reject", data={"csrf_token": csrf(dashboard)})
    assert terminal.status_code == 409
    assert session_factory().get(Submission, submission_id).status == SubmissionStatus.approved

    logout = test_client.post("/admin/logout", data={"csrf_token": csrf(dashboard)}, follow_redirects=False)
    assert logout.status_code == 303
    assert test_client.get("/admin", follow_redirects=False).status_code == 303
