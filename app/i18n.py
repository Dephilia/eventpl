"""Locale negotiation, message catalogs, and presentation formatting."""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path
from typing import Any

from fastapi import Request

from app.config import get_settings

SUPPORTED_LOCALES = ("en-US", "zh-TW", "ja-JP")
DEFAULT_LOCALE = "en-US"
LOCALE_COOKIE = "eventpl_locale"
CATALOG_DIR = Path(__file__).parent / "locales"


class MissingTranslationKey(KeyError):
    """Raised deliberately when a required UI message is not in a catalog."""


def _catalog(locale: str) -> dict[str, str]:
    path = CATALOG_DIR / f"{locale}.json"
    try:
        with path.open(encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError as exc:  # pragma: no cover - deployment/configuration failure
        raise RuntimeError(f"Translation catalog is missing for {locale}") from exc


CATALOGS = {locale: _catalog(locale) for locale in SUPPORTED_LOCALES}


def normalize_locale(value: str | None) -> str:
    """Return an exact supported locale, using en-US for unsupported values."""
    if not value:
        return DEFAULT_LOCALE
    value = value.replace("_", "-")
    for locale in SUPPORTED_LOCALES:
        if value.lower() == locale.lower():
            return locale
    return DEFAULT_LOCALE


def browser_locale(request: Request) -> str:
    for candidate in request.headers.get("accept-language", "").split(","):
        language = candidate.split(";", 1)[0].strip().replace("_", "-").lower()
        if language in {"zh", "zh-tw"}:
            return "zh-TW"
        if language in {"ja", "ja-jp"}:
            return "ja-JP"
        if language in {"en", "en-us"}:
            return "en-US"
    return DEFAULT_LOCALE


def get_locale(request: Request) -> str:
    """Explicit cookie/session preference wins; Accept-Language is only initial default."""
    explicit = request.session.get("locale")
    if explicit:
        return normalize_locale(str(explicit))
    cookie = request.cookies.get(LOCALE_COOKIE)
    if cookie:
        return normalize_locale(cookie)
    return browser_locale(request)


def translate(locale: str, key: str, **values: Any) -> str:
    locale = normalize_locale(locale)
    catalog = CATALOGS[locale]
    if key not in catalog:
        raise MissingTranslationKey(key)
    message = catalog[key]
    return message.format(**values) if values else message


def format_number(value: float | None, locale: str) -> str:
    if value is None:
        return translate(locale, "common.none")
    if isinstance(value, float) and not value.is_integer():
        raw = f"{value:,.2f}".rstrip("0").rstrip(".")
    else:
        raw = f"{int(value):,}"
    return raw


def format_duration(seconds: float | None, locale: str) -> str:
    if seconds is None:
        return translate(locale, "common.none")
    total = max(0, int(seconds))
    minutes, remainder = divmod(total, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return translate(locale, "duration.hours_minutes", hours=format_number(hours, locale), minutes=format_number(minutes, locale))
    return translate(locale, "duration.minutes_seconds", minutes=format_number(minutes, locale), seconds=format_number(remainder, locale))


def format_datetime(value: datetime | date | str | None, locale: str) -> str:
    if value is None or value == "":
        return translate(locale, "common.none")
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return value
    if isinstance(value, datetime):
        if locale == "en-US":
            return value.strftime("%b %-d, %Y, %-I:%M %p")
        if locale == "ja-JP":
            return value.strftime("%Y年%-m月%-d日 %-H:%M")
        return value.strftime("%Y年%-m月%-d日 %-H:%M")
    return value.isoformat()


ERROR_KEYS = {
    "Event not found": "errors.event_not_found",
    "Invalid credentials": "errors.invalid_credentials",
    "Invalid CSRF token": "errors.invalid_csrf",
    "Name or message is too long": "errors.name_message_long",
    "Only YouTube video URLs are accepted": "errors.only_youtube",
    "URL is too long": "errors.url_too_long",
    "Malformed YouTube URL": "errors.malformed_url",
    "Only individual videos are accepted": "errors.only_individual",
    "Playlists and live streams are not accepted": "errors.playlists_live",
    "Search query must be between 1 and 100 characters": "errors.search_query",
    "Invalid duplicate policy": "errors.invalid_policy",
    "Queue is full": "errors.queue_full",
    "Device name is required and must be at most 100 characters": "errors.device_name",
    "YouTube submissions are disabled": "errors.youtube_disabled",
    "That video is already active in the queue": "errors.duplicate_active",
    "That video has already been submitted": "errors.duplicate_history",
    "Only pending submissions can be moderated": "errors.pending_only",
    "Invalid moderation transition": "errors.invalid_moderation",
    "Video exceeds the event duration limit": "errors.duration_limit",
    "Invalid queue action": "errors.invalid_queue_action",
    "Only queued items can be reordered": "errors.queued_only",
    "Queue item not found": "errors.queue_item_not_found",
    "Invalid playback command": "errors.invalid_playback_command",
    "Event is not active": "errors.event_not_active",
}


def localize_error(locale: str, message: str) -> str:
    key = ERROR_KEYS.get(message)
    if key is not None:
        return translate(locale, key)
    if message.startswith("Cannot move item "):
        return translate(locale, "errors.cannot_move", action=message.removeprefix("Cannot move item "))
    if message.startswith("Event is ") and "; it does not accept mutations" in message:
        status = message.removeprefix("Event is ").split(";", 1)[0]
        return translate(locale, "errors.event_inactive", status=translate(locale, f"status.{status}"))
    return message


def html_lang(locale: str) -> str:
    # Keep the short English tag for compatibility with existing accessibility gates.
    return {"en-US": "en", "zh-TW": "zh-TW", "ja-JP": "ja-JP"}[normalize_locale(locale)]


def context_processor(request: Request) -> dict[str, Any]:
    locale = get_locale(request)
    return {
        "locale": locale,
        "html_lang": html_lang(locale),
        "locales": SUPPORTED_LOCALES,
        "t": lambda key, **values: translate(locale, key, **values),
        "messages": CATALOGS[locale],
        "messages_json": json.dumps(CATALOGS[locale], ensure_ascii=True).replace("<", "\\u003c"),
        "all_messages_json": json.dumps(CATALOGS, ensure_ascii=True).replace("<", "\\u003c"),
    }


def add_locale_cookie(response, locale: str):
    settings = get_settings()
    response.set_cookie(
        LOCALE_COOKIE,
        normalize_locale(locale),
        max_age=60 * 60 * 24 * 365,
        httponly=True,
        secure=settings.session_https_only,
        samesite="lax",
        path="/",
    )
    return response


# Jinja filter functions are intentionally locale-explicit so user/provider content
# is never implicitly translated or mutated.
def register_filters(templates) -> None:
    templates.env.filters.update(
        {
            "format_number": format_number,
            "format_duration": format_duration,
            "format_datetime": format_datetime,
        }
    )
