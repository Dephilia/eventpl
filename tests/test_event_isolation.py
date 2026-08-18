import re

from sqlalchemy import select

from app.models import (
    AuditEvent,
    Event,
    EventAdminAccess,
    PlaybackDevice,
    QueueItem,
    QueueState,
    Submission,
)
from app.services import create_playback_device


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


def select_event(client, event_id):
    page = client.get("/admin")
    response = client.post(
        "/admin/events/select",
        data={"event_id": str(event_id), "csrf_token": csrf(page)},
        follow_redirects=False,
    )
    assert response.status_code == 303


def test_rendered_selector_switches_and_rejects_unauthorized_event(client):
    test_client, session_factory = client
    db = session_factory()
    allowed = Event(name="Allowed")
    unauthorized = Event(name="Unauthorized")
    db.add_all([allowed, unauthorized])
    db.flush()
    db.add(EventAdminAccess(event_id=allowed.id, admin_username="admin"))
    db.commit()
    allowed_id, unauthorized_id = allowed.id, unauthorized.id
    db.close()

    login(test_client)
    dashboard = test_client.get("/admin")
    assert 'action="/admin/events/select"' in dashboard.text
    assert f'value="{allowed_id}"' in dashboard.text
    assert f'value="{unauthorized_id}"' not in dashboard.text
    selector_action = re.search(r'<form method="post" action="([^"]+)"><input[^>]+csrf_token', dashboard.text).group(1)
    switched = test_client.post(
        selector_action,
        data={"event_id": str(unauthorized_id), "csrf_token": csrf(dashboard)},
        follow_redirects=False,
    )
    assert switched.status_code == 404
    assert "Allowed" in test_client.get("/admin").text


def test_selected_event_isolation_covers_dashboard_moderation_qr_and_audit(client):
    test_client, session_factory = client
    db = session_factory()
    first = Event(name="First event")
    second = Event(name="Second event")
    db.add_all([first, second])
    db.flush()
    db.add_all([EventAdminAccess(event_id=first.id, admin_username="admin"), EventAdminAccess(event_id=second.id, admin_username="admin")])
    first_submission = Submission(event_id=first.id, external_id="first-video", canonical_url="https://youtu.be/first-video")
    second_submission = Submission(event_id=second.id, external_id="second-video", canonical_url="https://youtu.be/second-video")
    db.add_all([first_submission, second_submission])
    db.flush()
    db.add(QueueItem(event_id=first.id, submission_id=first_submission.id, position=1, state=QueueState.queued))
    db.add_all([
        AuditEvent(event_id=first.id, actor_type="admin", actor_id="admin", action="first-only"),
        AuditEvent(event_id=second.id, actor_type="admin", actor_id="admin", action="second-only"),
    ])
    db.commit()
    first_id = first.id
    first_submission_id, second_submission_id = first_submission.id, second_submission.id
    first_token, second_token = first.public_token, second.public_token
    db.close()

    login(test_client)
    dashboard = test_client.get("/admin")
    # First dashboard access uses newest-event fallback, then remains stable.
    assert "Second event" in dashboard.text
    assert "second-video" in dashboard.text
    assert "first-video" not in dashboard.text
    assert test_client.get("/admin/audit").text.find("second-only") >= 0
    assert "first-only" not in test_client.get("/admin/audit").text

    # IDs from the unselected event cannot be moderated, queued, or QR-read.
    token = csrf(dashboard)
    assert test_client.post(f"/admin/submissions/{first_submission_id}/approve", data={"csrf_token": token}).status_code == 404
    first_item_id = session_factory().scalar(select(QueueItem.id).where(QueueItem.event_id == first_id))
    assert test_client.post(f"/admin/queue/{first_item_id}/remove", data={"csrf_token": token}).status_code == 404
    assert test_client.get(f"/admin/events/{first_id}/qr").status_code == 409

    select_event(test_client, first_id)
    dashboard = test_client.get("/admin")
    assert "First event" in dashboard.text
    assert "first-video" in dashboard.text
    assert "second-video" not in dashboard.text
    assert f"/e/{first_token}" in dashboard.text
    assert f"/e/{second_token}" not in dashboard.text
    assert test_client.get("/admin/audit").text.find("first-only") >= 0
    assert "second-only" not in test_client.get("/admin/audit").text
    assert test_client.post(f"/admin/submissions/{second_submission_id}/approve", data={"csrf_token": csrf(dashboard)}).status_code == 404


def test_event_bound_player_urls_isolate_page_and_status(client):
    test_client, session_factory = client
    db = session_factory()
    first = Event(name="First player")
    second = Event(name="Second player")
    db.add_all([first, second])
    db.flush()
    db.add_all([EventAdminAccess(event_id=first.id, admin_username="admin"), EventAdminAccess(event_id=second.id, admin_username="admin")])
    _, first_raw = create_playback_device(db, first, "First TV", "admin")
    _, second_raw = create_playback_device(db, second, "Second TV", "admin")
    first_id, second_id = first.id, second.id
    db.close()

    first_url = f"/e/{first_id}/player/{first_raw}"
    second_url = f"/e/{second_id}/player/{second_raw}"
    assert test_client.get(first_url).status_code == 200
    assert "First player" in test_client.get(first_url).text
    assert "Second player" not in test_client.get(first_url).text
    assert test_client.get(second_url).status_code == 200
    assert "Second player" in test_client.get(second_url).text
    assert test_client.get(f"/e/{second_id}/player/{first_raw}").status_code == 404
    assert test_client.get(f"/e/{first_id}/player/{second_raw}").status_code == 404
    assert test_client.get(first_url + "/status").json()["event_name"] == "First player"
    assert test_client.get(second_url + "/status").json()["event_name"] == "Second player"
    assert test_client.get(f"/e/{second_id}/player/{first_raw}/status").status_code == 404


def test_playback_status_commands_and_devices_use_selected_event(client):
    test_client, session_factory = client
    db = session_factory()
    first = Event(name="First playback")
    second = Event(name="Second playback")
    db.add_all([first, second])
    db.flush()
    db.add_all([EventAdminAccess(event_id=first.id, admin_username="admin"), EventAdminAccess(event_id=second.id, admin_username="admin")])
    db.commit()
    first_id, second_id = first.id, second.id
    db.close()

    login(test_client)
    # Newest event (second) is selected. Creation and commands for first reject.
    dashboard = test_client.get("/admin")
    token = csrf(dashboard)
    assert test_client.post(f"/admin/events/{first_id}/playback-devices", data={"csrf_token": token}).status_code == 409
    assert test_client.post(f"/admin/events/{first_id}/playback/stop", data={"csrf_token": token}).status_code == 409
    assert test_client.get("/admin/playback-status").json() == {"event": "Second playback", "devices": []}

    device_response = test_client.post(f"/admin/events/{second_id}/playback-devices", data={"csrf_token": token}, follow_redirects=False)
    assert device_response.status_code == 200
    assert "Second playback" in device_response.text
    db = session_factory()
    assert db.scalar(select(PlaybackDevice).where(PlaybackDevice.event_id == first_id)) is None
    assert db.scalar(select(PlaybackDevice).where(PlaybackDevice.event_id == second_id)) is not None
    db.close()

    # Switching context changes both the visible device scope and command target.
    select_event(test_client, first_id)
    dashboard = test_client.get("/admin")
    assert test_client.get("/admin/playback-status").json() == {"event": "First playback", "devices": []}
    assert test_client.post(f"/admin/events/{second_id}/playback/blank", data={"csrf_token": csrf(dashboard)}).status_code == 409
    assert test_client.post(f"/admin/events/{first_id}/playback/stop", data={"csrf_token": csrf(dashboard)}, follow_redirects=False).status_code == 303
    db = session_factory()
    first_event, second_event = db.get(Event, first_id), db.get(Event, second_id)
    assert first_event.playback_command == "stop"
    assert second_event.playback_command == "none"
    db.close()
