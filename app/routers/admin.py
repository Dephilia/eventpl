from io import BytesIO

import qrcode
from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.i18n import localize_error, translate
from app.models import (
    AuditEvent,
    DuplicatePolicy,
    Event,
    EventAdminAccess,
    PlaybackDevice,
    QueueItem,
    QueueState,
    Submission,
    SubmissionStatus,
)
from app.security import csrf_token, require_admin, require_csrf, reset_session, verify_password
from app.services import (
    clear_playback_errors,
    create_playback_device,
    finish_queue_item,
    moderate,
    playback_status,
    reorder_queue,
    set_playback_command,
    update_event_policies,
)

router = APIRouter(prefix="/admin")


def templates(request: Request):
    return request.app.state.templates


def public_event_url(request: Request, token: str) -> str:
    settings = get_settings()
    base_url = settings.public_base_url
    if not base_url:
        if settings.environment.lower() in {"production", "prod"}:
            raise RuntimeError("PUBLIC_BASE_URL is required in production")
        base_url = str(request.base_url).rstrip("/")
    return base_url.rstrip("/") + f"/e/{token}"


def _development_access_fallback(db: Session) -> bool:
    """Allow legacy development/test databases with no access rows to keep working."""
    return get_settings().environment.lower() not in {"production", "prod"} and db.scalar(select(EventAdminAccess.id)) is None


def admin_events(db: Session, admin: str) -> list[Event]:
    query = select(Event).order_by(Event.id.desc())
    if not _development_access_fallback(db):
        query = query.join(EventAdminAccess).where(EventAdminAccess.admin_username == admin)
    return db.scalars(query).all()


def authorized_event(db: Session, admin: str, event_id: int) -> Event | None:
    event = db.scalar(select(Event).where(Event.id == event_id))
    if event and (_development_access_fallback(db) or db.scalar(select(EventAdminAccess.id).where(EventAdminAccess.event_id == event_id, EventAdminAccess.admin_username == admin))):
        return event
    return None


def selected_event(request: Request, db: Session, target_id: int | None = None, *, allow_none: bool = False) -> Event | None:
    """Return stable context, limited to the logged-in admin's authorized events."""
    admin = request.session.get("admin_username", "")
    selected_id = request.session.get("selected_event_id")
    if selected_id is None:
        event = admin_events(db, admin)[0] if admin_events(db, admin) else None
        if event:
            request.session["selected_event_id"] = event.id
    else:
        event = authorized_event(db, admin, selected_id)
        if not event:
            raise HTTPException(status_code=404, detail="Selected event not found")
    if event is None:
        if allow_none:
            return None
        raise HTTPException(status_code=404, detail="Event not found")
    if target_id is not None and not authorized_event(db, admin, target_id):
        raise HTTPException(status_code=404, detail="Event not found")
    if target_id is not None and event.id != target_id:
        raise HTTPException(status_code=409, detail="Target event is not selected")
    return event


def event_context(request: Request, db: Session, event: Event) -> dict:
    return {"event": event, "admin_events": admin_events(db, request.session["admin_username"]), "csrf_token": csrf_token(request)}


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    return templates(request).TemplateResponse(request, "admin/login.html", {"request": request, "csrf_token": csrf_token(request)})


@router.post("/login")
def login(request: Request, username: str = Form(...), password: str = Form(...), csrf: str = Form("", alias="csrf_token")):
    require_csrf(request, csrf)
    settings = get_settings()
    if not (username == settings.admin_username and verify_password(password, settings.admin_password_hash)):
        return templates(request).TemplateResponse(request, "admin/login.html", {"request": request, "csrf_token": csrf_token(request), "error": translate(request.session.get("locale", "en-US"), "errors.invalid_credentials")}, status_code=401)
    reset_session(request)
    request.session["admin_username"] = username
    return RedirectResponse("/admin", status_code=303)


@router.post("/logout")
def logout(request: Request, csrf: str = Form("", alias="csrf_token")):
    require_admin(request)
    require_csrf(request, csrf)
    request.session.clear()
    return RedirectResponse("/admin/login", status_code=303)


@router.get("/create", response_class=HTMLResponse)
def create_page(request: Request):
    require_admin(request)
    return templates(request).TemplateResponse(
        request,
        "admin/create.html",
        {"request": request, "csrf_token": csrf_token(request), "duplicate_policies": list(DuplicatePolicy)},
    )


@router.post("/create")
def create_event(
    request: Request,
    name: str = Form(...),
    topic: str = Form(""),
    event_date: str = Form(""),
    max_video_duration: int = Form(900),
    max_queue_length: int = Form(100),
    duplicate_policy: str = Form(DuplicatePolicy.event_history.value),
    require_approval: str | None = Form(None),
    # Accept the old form field during rolling upgrades, but do not persist or
    # expose the removed boolean model. New forms always send duplicate_policy.
    allow_duplicates: str | None = Form(None),
    csrf: str = Form("", alias="csrf_token"),
    db: Session = Depends(get_db),
):
    admin = require_admin(request)
    require_csrf(request, csrf)
    if allow_duplicates is not None and duplicate_policy == DuplicatePolicy.event_history.value:
        duplicate_policy = DuplicatePolicy.allow_all.value
    try:
        duplicate_policy = DuplicatePolicy(duplicate_policy)
    except ValueError:
        duplicate_policy = None
    if not name.strip() or len(name) > 200 or len(topic) > 1000 or not 1 <= max_video_duration <= 86400 or not 1 <= max_queue_length <= 10000 or duplicate_policy is None:
        return templates(request).TemplateResponse(
            request,
            "admin/create.html",
            {"request": request, "csrf_token": csrf_token(request), "duplicate_policies": list(DuplicatePolicy), "error": translate(request.session.get("locale", "en-US"), "errors.invalid_event_settings"), "name": name, "topic": topic, "event_date": event_date, "max_video_duration": max_video_duration, "max_queue_length": max_queue_length, "duplicate_policy": duplicate_policy.value if duplicate_policy else "event_history", "require_approval": require_approval is not None},
            status_code=400,
        )
    event = Event(name=name.strip(), topic=topic.strip(), event_date=event_date.strip() or None, max_video_duration=max_video_duration, max_queue_length=max_queue_length, duplicate_policy=duplicate_policy, require_approval=require_approval is not None)
    db.add(event)
    db.flush()
    db.add(EventAdminAccess(event_id=event.id, admin_username=admin))
    db.add(AuditEvent(event_id=event.id, actor_type="admin", actor_id=admin, action="create", target_id=event.id))
    db.commit()
    request.session["selected_event_id"] = event.id
    return RedirectResponse("/admin", status_code=303)


@router.get("/events/{event_id}/settings", response_class=HTMLResponse)
def event_settings_page(request: Request, event_id: int, db: Session = Depends(get_db)):
    require_admin(request)
    event = selected_event(request, db, event_id)
    context = event_context(request, db, event)
    context.update({"request": request, "duplicate_policies": list(DuplicatePolicy)})
    return templates(request).TemplateResponse(request, "admin/settings.html", context)


@router.post("/events/{event_id}/settings")
def event_settings(
    request: Request,
    event_id: int,
    duplicate_policy: str = Form(...),
    require_approval: str | None = Form(None),
    csrf: str = Form("", alias="csrf_token"),
    db: Session = Depends(get_db),
):
    admin = require_admin(request)
    require_csrf(request, csrf)
    event = selected_event(request, db, event_id)
    try:
        update_event_policies(db, event, admin, require_approval=require_approval is not None, duplicate_policy=duplicate_policy)
    except ValueError as exc:
        return Response(localize_error(request.session.get("locale", "en-US"), str(exc)), status_code=409)
    return RedirectResponse("/admin", status_code=303)


@router.post("/events/select")
def select_event(request: Request, event_id: int = Form(...), csrf: str = Form("", alias="csrf_token"), db: Session = Depends(get_db)):
    admin = require_admin(request)
    require_csrf(request, csrf)
    event = authorized_event(db, admin, event_id)
    if not event:
        return Response(translate(request.session.get("locale", "en-US"), "errors.event_not_found"), status_code=404)
    request.session["selected_event_id"] = event.id
    return RedirectResponse("/admin", status_code=303)


def _dashboard_state_context(request: Request, db: Session, event: Event) -> dict:
    submissions = db.scalars(
        select(Submission)
        .where(Submission.event_id == event.id, Submission.status == SubmissionStatus.pending)
        .order_by(Submission.submitted_at)
    ).all()
    queue_items = db.scalars(
        select(QueueItem)
        .where(QueueItem.event_id == event.id, QueueItem.state == QueueState.queued)
        .order_by(QueueItem.position, QueueItem.id)
    ).all()
    devices = db.scalars(select(PlaybackDevice).where(PlaybackDevice.event_id == event.id)).all()
    device_status = [{"device": device, "status": playback_status(db, device)} for device in devices]
    context = event_context(request, db, event)
    failed_items = db.scalars(
        select(QueueItem)
        .where(QueueItem.event_id == event.id, QueueItem.state == QueueState.failed)
        .order_by(QueueItem.updated_at.desc())
        .limit(20)
    ).all()
    if event.playback_errors_cleared_at:
        failed_items = [item for item in failed_items if item.state_changed_at and item.state_changed_at > event.playback_errors_cleared_at]
    context.update({"request": request, "submissions": submissions, "queue_items": queue_items, "failed_items": failed_items, "device_status": device_status, "niconico_mode": get_settings().niconico_mode})
    return context


def _wants_async_response(request: Request) -> bool:
    return "application/json" in request.headers.get("accept", "")


def _mutation_response(request: Request):
    if _wants_async_response(request):
        return JSONResponse({"ok": True})
    return RedirectResponse("/admin", status_code=303)


@router.get("", response_class=HTMLResponse)
def dashboard(request: Request, db: Session = Depends(get_db)):
    require_admin(request)
    event = selected_event(request, db, allow_none=True)
    if not event:
        return RedirectResponse("/admin/create", status_code=303)
    context = _dashboard_state_context(request, db, event)
    context.update({"request": request, "public_url": public_event_url(request, event.public_token), "qr_url": f"/admin/events/{event.id}/qr"})
    return templates(request).TemplateResponse(request, "admin/dashboard.html", context)


@router.get("/state", response_class=HTMLResponse)
def dashboard_state(request: Request, db: Session = Depends(get_db)):
    """Return only the selected event's mutable dashboard fragments.

    Selection and authorization are performed by selected_event before any query,
    so polling cannot accidentally turn into a cross-event read.
    """
    require_admin(request)
    event = selected_event(request, db)
    return templates(request).TemplateResponse(request, "admin/_dashboard_state.html", _dashboard_state_context(request, db, event))


@router.get("/events/{event_id}/qr")
def qr(request: Request, event_id: int, db: Session = Depends(get_db)):
    require_admin(request)
    event = selected_event(request, db, event_id)
    url = public_event_url(request, event.public_token)
    image = qrcode.make(url)
    output = BytesIO()
    image.save(output, format="PNG")
    return Response(output.getvalue(), media_type="image/png")


@router.post("/submissions/{submission_id}/{action}")
def action(request: Request, submission_id: int, action: str, csrf: str = Form("", alias="csrf_token"), db: Session = Depends(get_db)):
    admin = require_admin(request)
    require_csrf(request, csrf)
    if action not in {"approve", "reject", "delete"}:
        return Response(status_code=404)
    event = selected_event(request, db)
    # The event predicate is deliberate: an ID from another event is never
    # loaded into a mutation path.
    submission = db.scalar(select(Submission).where(Submission.id == submission_id, Submission.event_id == event.id))
    if not submission:
        return Response(translate(request.session.get("locale", "en-US"), "errors.submission_not_found"), status_code=404)
    try:
        moderate(db, event, submission, {"approve": SubmissionStatus.approved, "reject": SubmissionStatus.rejected, "delete": SubmissionStatus.deleted}[action], admin)
    except ValueError as exc:
        return Response(str(exc), status_code=409)
    return _mutation_response(request)


@router.post("/queue/{item_id}/{action}")
def queue_action(request: Request, item_id: int, action: str, reason: str = Form(""), csrf: str = Form("", alias="csrf_token"), db: Session = Depends(get_db)):
    admin = require_admin(request)
    require_csrf(request, csrf)
    if action not in {"up", "down", "top", "remove", "skip"}:
        return Response(translate(request.session.get("locale", "en-US"), "errors.invalid_queue_action"), status_code=404)
    event = selected_event(request, db)
    item = db.scalar(select(QueueItem).where(QueueItem.id == item_id, QueueItem.event_id == event.id))
    if not item:
        return Response(translate(request.session.get("locale", "en-US"), "errors.queue_item_not_found"), status_code=404)
    try:
        if action in {"up", "down", "top"}:
            reorder_queue(db, event, item_id, action, admin)
        else:
            finish_queue_item(db, event, item_id, QueueState.removed if action == "remove" else QueueState.skipped, reason, admin)
    except LookupError as exc:
        return Response(localize_error(request.session.get("locale", "en-US"), str(exc)), status_code=404)
    except ValueError as exc:
        return Response(localize_error(request.session.get("locale", "en-US"), str(exc)), status_code=409)
    return _mutation_response(request)


@router.post("/events/{event_id}/playback-devices")
def create_device(request: Request, event_id: int, name: str = Form("TV player"), csrf: str = Form("", alias="csrf_token"), db: Session = Depends(get_db)):
    admin = require_admin(request)
    require_csrf(request, csrf)
    event = selected_event(request, db, event_id)
    try:
        device, raw = create_playback_device(db, event, name, admin)
    except ValueError as exc:
        return Response(str(exc), status_code=409)
    base = get_settings().public_base_url or str(request.base_url).rstrip("/")
    player_url = base.rstrip("/") + f"/e/{event.id}/player/{raw}"
    context = event_context(request, db, event)
    context.update({"request": request, "device": device, "player_url": player_url})
    return templates(request).TemplateResponse(request, "admin/device_created.html", context)


@router.post("/events/{event_id}/playback/{command}")
def playback_command(request: Request, event_id: int, command: str, csrf: str = Form("", alias="csrf_token"), db: Session = Depends(get_db)):
    admin = require_admin(request)
    require_csrf(request, csrf)
    event = selected_event(request, db, event_id)
    try:
        set_playback_command(db, event, command, admin)
    except ValueError as exc:
        return Response(str(exc), status_code=409)
    return RedirectResponse("/admin", status_code=303)


@router.post("/events/{event_id}/playback-errors/clear")
def clear_playback_errors_endpoint(request: Request, event_id: int, csrf: str = Form("", alias="csrf_token"), db: Session = Depends(get_db)):
    admin = require_admin(request)
    require_csrf(request, csrf)
    event = selected_event(request, db, event_id)
    try:
        clear_playback_errors(db, event, admin)
    except ValueError as exc:
        return Response(str(exc), status_code=409)
    return _mutation_response(request)


@router.get("/playback-status")
def playback_status_endpoint(request: Request, db: Session = Depends(get_db)):
    require_admin(request)
    event = selected_event(request, db, allow_none=True)
    if not event:
        return {"event": None, "devices": []}
    devices = db.scalars(select(PlaybackDevice).where(PlaybackDevice.event_id == event.id)).all()
    return {"event": event.name, "devices": [{"name": d.name, **playback_status(db, d)} for d in devices]}


@router.get("/audit", response_class=HTMLResponse)
def audit_log(request: Request, db: Session = Depends(get_db)):
    require_admin(request)
    event = selected_event(request, db)
    events = db.scalars(select(AuditEvent).where(AuditEvent.event_id == event.id).order_by(AuditEvent.created_at.desc()).limit(200)).all()
    context = event_context(request, db, event)
    context.update({"request": request, "events": events})
    return templates(request).TemplateResponse(request, "admin/audit.html", context)
