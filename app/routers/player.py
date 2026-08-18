import json

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import PlaybackDevice, QueueItem, QueueState
from app.providers import YouTubeAdapter
from app.services import (
    authenticate_playback_device,
    claim_next,
    complete_playback,
    continue_after_failed_playback,
    fail_playback,
    playback_heartbeat,
    playback_status,
    retry_playback,
    skip_playback,
    stop_playback,
)

router = APIRouter()


def _device(request: Request, event_id: int, token: str, db: Session) -> PlaybackDevice:
    # Tokens are only accepted in this dedicated player router; no admin session is used.
    return authenticate_playback_device(db, event_id, token)


@router.get("/player/{token}")
def legacy_page(token: str, db: Session = Depends(get_db)):
    try:
        device = authenticate_playback_device(db, None, token)
    except LookupError as exc:
        return HTMLResponse(str(exc), status_code=404)
    return RedirectResponse(f"/e/{device.event_id}/player/{token}", status_code=307)


def _error(exc: Exception) -> JSONResponse:
    if isinstance(exc, LookupError):
        return JSONResponse({"error": str(exc)}, status_code=404)
    if isinstance(exc, PermissionError):
        return JSONResponse({"error": str(exc)}, status_code=403)
    return JSONResponse({"error": str(exc)}, status_code=409)


@router.get("/e/{event_id}/player/{token}", response_class=HTMLResponse)
def page(request: Request, event_id: int, token: str, db: Session = Depends(get_db)):
    try:
        device = _device(request, event_id, token, db)
    except LookupError as exc:
        return HTMLResponse(str(exc), status_code=404)
    config = {"eventName": device.event.name, "apiBase": f"/e/{event_id}/player/{token}"}
    config_json = json.dumps(config, ensure_ascii=True).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    return request.app.state.templates.TemplateResponse(
        request, "player/player.html", {"request": request, "event": device.event, "config_json": config_json}
    )


@router.post("/e/{event_id}/player/{token}/next")
def next_item(request: Request, event_id: int, token: str, db: Session = Depends(get_db)):
    try:
        device = _device(request, event_id, token, db)
        item = claim_next(db, device)
        if not item:
            return JSONResponse({"item": None, "status": playback_status(db, device)})
        submission = item.submission
        return {
            "item": {
                "id": item.id,
                "video_id": submission.external_id,
                "position": item.position,
                "title": submission.title,
                "channel_name": submission.channel_name,
                "thumbnail_url": submission.thumbnail_url,
                "canonical_url": submission.canonical_url,
                "display_title": submission.title or submission.canonical_url or submission.external_id,
            },
            "status": playback_status(db, device),
        }
    except (LookupError, PermissionError, ValueError) as exc:
        return _error(exc)


async def _body(request: Request) -> dict:
    try:
        body = await request.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


@router.post("/e/{event_id}/player/{token}/heartbeat")
async def heartbeat(request: Request, event_id: int, token: str, db: Session = Depends(get_db)):
    body = await _body(request)
    try:
        device = _device(request, event_id, token, db)
        item_id = int(body.get("item_id", 0))
        item = playback_heartbeat(db, device, item_id, str(body.get("status", "playing"))[:20])
        return {"ok": True, "item_id": item.id, "status": playback_status(db, device)}
    except (LookupError, PermissionError, ValueError, TypeError) as exc:
        return _error(exc)


@router.post("/e/{event_id}/player/{token}/complete")
async def complete(request: Request, event_id: int, token: str, db: Session = Depends(get_db)):
    body = await _body(request)
    try:
        device = _device(request, event_id, token, db)
        item = complete_playback(db, device, int(body.get("item_id", 0)))
        return {"ok": True, "item_id": item.id}
    except (LookupError, PermissionError, ValueError, TypeError) as exc:
        return _error(exc)


@router.post("/e/{event_id}/player/{token}/failure")
async def failure(request: Request, event_id: int, token: str, db: Session = Depends(get_db)):
    body = await _body(request)
    try:
        device = _device(request, event_id, token, db)
        item_id = int(body.get("item_id", 0))
        provider_error_code, normalized_reason = YouTubeAdapter.normalize_error(body.get("provider_error_code"))
        supplied_reason = str(body.get("reason", "")).strip()
        reason = supplied_reason or normalized_reason.replace("_", " ")
        item = fail_playback(
            db,
            device,
            item_id,
            reason,
            provider_error_code=provider_error_code,
            normalized_reason=normalized_reason,
        )
        return {"ok": True, "item_id": item.id, "provider_error_code": item.provider_error_code, "normalized_reason": item.normalized_reason}
    except (LookupError, PermissionError, ValueError, TypeError) as exc:
        return _error(exc)


@router.post("/e/{event_id}/player/{token}/retry")
async def retry(request: Request, event_id: int, token: str, db: Session = Depends(get_db)):
    body = await _body(request)
    try:
        device = _device(request, event_id, token, db)
        item = retry_playback(db, device, int(body.get("item_id", 0)))
        return {"ok": True, "item_id": item.id}
    except (LookupError, PermissionError, ValueError, TypeError) as exc:
        return _error(exc)


@router.post("/e/{event_id}/player/{token}/stop")
async def stop(request: Request, event_id: int, token: str, db: Session = Depends(get_db)):
    body = await _body(request)
    try:
        device = _device(request, event_id, token, db)
        item = stop_playback(db, device, int(body.get("item_id", 0)))
        return {"ok": True, "item_id": item.id}
    except (LookupError, PermissionError, ValueError, TypeError) as exc:
        return _error(exc)


@router.post("/e/{event_id}/player/{token}/skip")
async def skip(request: Request, event_id: int, token: str, db: Session = Depends(get_db)):
    body = await _body(request)
    try:
        device = _device(request, event_id, token, db)
        item_id = int(body.get("item_id", 0))
        candidate = db.get(QueueItem, item_id)
        if candidate and candidate.event_id == device.event_id and candidate.state is QueueState.failed:
            item = continue_after_failed_playback(db, device, item_id)
        else:
            item = skip_playback(db, device, item_id, str(body.get("reason", "operator skip")))
        return {"ok": True, "item_id": item.id}
    except (LookupError, PermissionError, ValueError, TypeError) as exc:
        return _error(exc)


@router.get("/e/{event_id}/player/{token}/status")
def status(request: Request, event_id: int, token: str, db: Session = Depends(get_db)):
    try:
        device = _device(request, event_id, token, db)
        return playback_status(db, device)
    except (LookupError, PermissionError, ValueError) as exc:
        return _error(exc)
