
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.i18n import add_locale_cookie, get_locale, localize_error, normalize_locale
from app.models import Event, EventStatus
from app.security import csrf_token
from app.services import SearchUnavailable, create_submission, search_youtube

router = APIRouter()


def templates(request: Request):
    return request.app.state.templates


@router.post("/language")
def set_language(request: Request, locale: str = Form(""), next_path: str = Form("/")):
    """Persist an explicit locale without accepting an open redirect."""
    selected = normalize_locale(locale)
    if not next_path.startswith("/") or next_path.startswith("//"):
        next_path = "/"
    request.session["locale"] = selected
    response = RedirectResponse(next_path, status_code=303)
    return add_locale_cookie(response, selected)


@router.get("/e/{token}", response_class=HTMLResponse, name="public_event")
def public_event(request: Request, token: str, db: Session = Depends(get_db)):
    event = db.query(Event).filter(Event.public_token == token).first()
    if not event:
        return HTMLResponse("Event not found", status_code=404)
    return templates(request).TemplateResponse(request, "public/event.html", {"request": request, "event": event, "csrf_token": csrf_token(request), "niconico_mode": get_settings().niconico_mode})


@router.get("/e/{token}/search")
def search(request: Request, token: str, q: str = "", db: Session = Depends(get_db)):
    event = db.query(Event).filter(Event.public_token == token).first()
    if not event:
        return JSONResponse({"error": "Event not found"}, status_code=404)
    try:
        results = search_youtube(event, q, request.client.host if request.client else "unknown")
    except SearchUnavailable as exc:
        return JSONResponse({"error": localize_error(get_locale(request), str(exc)), "search_configured": False}, status_code=503)
    except ValueError as exc:
        return JSONResponse({"error": localize_error(get_locale(request), str(exc))}, status_code=400)
    return {
        "results": [
            {
                "provider": result.provider,
                "external_id": result.external_id,
                "canonical_url": result.canonical_url,
                "title": result.title,
                "channel_name": result.channel_name,
                "thumbnail_url": result.thumbnail_url,
            }
            for result in results
        ]
    }


@router.post("/e/{token}", response_class=HTMLResponse)
def submit(request: Request, token: str, url: str = Form(...), requester_name: str = Form(""), requester_message: str = Form(""), csrf: str = Form("", alias="csrf_token"), db: Session = Depends(get_db)):
    from app.security import require_csrf
    require_csrf(request, csrf)
    event = db.query(Event).filter(Event.public_token == token).first()
    if not event:
        return HTMLResponse("Event not found", status_code=404)
    name, message = requester_name.strip(), requester_message.strip()
    if len(name) > 80 or len(message) > 500:
        error = "Name or message is too long"
    else:
        try:
            create_submission(db, event, url, name, message)
            return templates(request).TemplateResponse(request, "public/success.html", {"request": request, "event": event})
        except ValueError as exc:
            error = localize_error(get_locale(request), str(exc))
    status_code = 409 if event.status is not EventStatus.active else 400
    return templates(request).TemplateResponse(request, "public/event.html", {"request": request, "event": event, "csrf_token": csrf_token(request), "niconico_mode": get_settings().niconico_mode, "error": error, "url": url, "requester_name": requester_name, "requester_message": requester_message}, status_code=status_code)
