import re

from sqlalchemy import select

from app.models import (
    AuditEvent,
    Event,
    EventAdminAccess,
    QueueItem,
    QueueState,
    Submission,
    SubmissionStatus,
)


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


def seed_queue(session_factory, max_queue_length=100):
    db = session_factory()
    event = Event(name="Queue event", max_queue_length=max_queue_length)
    db.add(event)
    db.flush()
    first = Submission(event_id=event.id, external_id="first", canonical_url="https://youtu.be/first")
    second = Submission(event_id=event.id, external_id="second", canonical_url="https://youtu.be/second")
    db.add_all([first, second])
    db.commit()
    ids = event.id, first.id, second.id
    db.close()
    return ids


def approve(client, submission_id):
    page = client.get("/admin")
    return client.post(f"/admin/submissions/{submission_id}/approve", data={"csrf_token": csrf(page)}, follow_redirects=False)


def test_queue_controls_require_auth_and_csrf(client):
    test_client, session_factory = client
    event_id, first_id, _ = seed_queue(session_factory)
    assert test_client.post("/admin/queue/1/up", follow_redirects=False).status_code == 303
    login(test_client)
    assert approve(test_client, first_id).status_code == 303
    db = session_factory()
    item_id = db.scalar(select(QueueItem).where(QueueItem.event_id == event_id)).id
    db.close()
    assert test_client.post(f"/admin/queue/{item_id}/remove", follow_redirects=False).status_code == 403


def test_queue_controls_mutate_and_render_position(client):
    test_client, session_factory = client
    event_id, first_id, second_id = seed_queue(session_factory)
    login(test_client)
    approve(test_client, first_id)
    approve(test_client, second_id)
    page = test_client.get("/admin")
    db = session_factory()
    items = db.scalars(select(QueueItem).where(QueueItem.event_id == event_id).order_by(QueueItem.position)).all()
    _, second_item = items
    db.close()

    response = test_client.post(f"/admin/queue/{second_item.id}/top", data={"csrf_token": csrf(page)}, follow_redirects=False)
    assert response.status_code == 303
    page = test_client.get("/admin")
    assert "#1" in page.text
    response = test_client.post(f"/admin/queue/{second_item.id}/skip", data={"csrf_token": csrf(page), "reason": "not now"}, follow_redirects=False)
    assert response.status_code == 303
    db = session_factory()
    item = db.get(QueueItem, second_item.id)
    assert item.state is QueueState.skipped
    assert item.submission.status is SubmissionStatus.approved
    assert db.scalar(select(AuditEvent).where(AuditEvent.action == "queue_skipped")).payload_json.find("not now") >= 0
    db.close()


def test_queue_endpoint_event_scope_and_missing_item(client):
    test_client, session_factory = client
    first_event_id, first_id, _ = seed_queue(session_factory)
    db = session_factory()
    other = Event(name="Other")
    db.add(other)
    db.flush()
    db.add_all([EventAdminAccess(event_id=first_event_id, admin_username="admin"), EventAdminAccess(event_id=other.id, admin_username="admin")])
    db.commit()
    db.close()
    login(test_client)
    # The newest event is selected on first dashboard access; explicitly switch
    # back before operating on the older event.
    dashboard = test_client.get("/admin")
    assert "Other" in dashboard.text
    switched = test_client.post("/admin/events/select", data={"event_id": str(first_event_id), "csrf_token": csrf(dashboard)}, follow_redirects=False)
    assert switched.status_code == 303
    approve(test_client, first_id)
    db = session_factory()
    item_id = db.scalar(select(QueueItem).where(QueueItem.event_id == first_event_id)).id
    db.close()
    assert test_client.post("/admin/queue/999999/remove", data={"csrf_token": csrf(test_client.get('/admin'))}).status_code == 404
    assert test_client.post(f"/admin/queue/{item_id}/invalid", data={"csrf_token": csrf(test_client.get('/admin'))}).status_code == 404
    # Selecting the other event makes the first event's queue item unavailable
    # to the mutation query, rather than silently changing context.
    dashboard = test_client.get("/admin")
    other_id = session_factory().query(Event).filter(Event.name == "Other").one().id
    assert test_client.post("/admin/events/select", data={"event_id": str(other_id), "csrf_token": csrf(dashboard)}, follow_redirects=False).status_code == 303
    assert test_client.post(f"/admin/queue/{item_id}/remove", data={"csrf_token": csrf(test_client.get('/admin'))}).status_code == 404
