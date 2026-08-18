import json
import re
from dataclasses import dataclass
from typing import Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlparse
from urllib.request import urlopen


class SearchUnavailable(Exception):
    """The official provider search API is unavailable or not configured."""


@dataclass(frozen=True)
class SearchResult:
    provider: str
    external_id: str
    canonical_url: str
    title: str
    channel_name: str | None = None
    thumbnail_url: str | None = None


@dataclass(frozen=True)
class ProviderSearchPage:
    results: tuple[SearchResult, ...]
    next_page_token: str | None = None


@dataclass(frozen=True)
class ParsedMedia:
    provider: str
    external_id: str
    canonical_url: str


@dataclass(frozen=True)
class MediaMetadata:
    """Optional metadata returned by an approved provider metadata API."""

    title: str | None = None
    channel_name: str | None = None
    thumbnail_url: str | None = None


class MetadataUnavailable(Exception):
    """The official provider metadata API could not provide optional metadata."""


class ProviderAdapter(Protocol):
    def parse_url(self, value: str) -> ParsedMedia:
        ...

    def get_metadata(self, media_id: str) -> MediaMetadata | None:
        ...

    def create_player_config(self, media_id: str) -> dict[str, str]:
        ...


class YouTubeDataApiClient:
    """Minimal client for official YouTube Data API v3 metadata/search endpoints.

    The endpoint and query are fixed; callers provide only a validated video ID
    or a bounded search query. This is metadata-only and is never used for
    playback or media retrieval.
    """

    endpoint = "https://www.googleapis.com/youtube/v3/videos"
    search_endpoint = "https://www.googleapis.com/youtube/v3/search"

    def __init__(self, api_key: str, *, opener=urlopen, max_results: int = 5):
        self.api_key = api_key
        self._opener = opener
        self.max_results = max(1, min(max_results, 25))

    def __call__(self, media_id: str) -> dict:
        query = urlencode({"part": "snippet", "id": media_id, "key": self.api_key})
        try:
            with self._opener(f"{self.endpoint}?{query}", timeout=3) as response:
                payload = json.load(response)
        except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
            raise MetadataUnavailable("YouTube metadata API unavailable") from exc
        items = payload.get("items") if isinstance(payload, dict) else None
        if not items:
            raise MetadataUnavailable("YouTube metadata was not found")
        snippet = items[0].get("snippet") if isinstance(items[0], dict) else None
        if not isinstance(snippet, dict):
            raise MetadataUnavailable("YouTube metadata was malformed")
        thumbnails = snippet.get("thumbnails") if isinstance(snippet.get("thumbnails"), dict) else {}
        thumbnail = next((entry.get("url") for entry in thumbnails.values() if isinstance(entry, dict)), None)
        return {"title": snippet.get("title"), "channel_name": snippet.get("channelTitle"), "thumbnail_url": thumbnail}

    def search(self, query: str, *, page_token: str | None = None) -> dict:
        bounded_query = str(query).strip()[:100]
        if not bounded_query:
            raise SearchUnavailable("A search query is required")
        params = {
            "part": "snippet",
            "type": "video",
            "maxResults": str(self.max_results),
            "q": bounded_query,
            "key": self.api_key,
        }
        if page_token:
            params["pageToken"] = page_token[:200]
        try:
            with self._opener(f"{self.search_endpoint}?{urlencode(params)}", timeout=3) as response:
                payload = json.load(response)
        except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
            raise SearchUnavailable("YouTube search is temporarily unavailable") from exc
        if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
            raise SearchUnavailable("YouTube search returned an invalid response")
        return payload


class YouTubeAdapter:
    _id = re.compile(r"^[A-Za-z0-9_-]{11}$")
    _hosts = {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"}
    _ignored_query_params = {
        "ab_channel",
        "end",
        "feature",
        "index",
        "pp",
        "si",
        "start",
        "start_radio",
        "t",
        "time_continue",
    }
    _max_input = 2048
    _error_reasons = {
        2: "invalid_request",
        5: "html5_player_error",
        100: "video_unavailable",
        101: "embed_disabled",
        150: "embed_disabled",
    }

    def __init__(self, metadata_provider=None):
        # The callable is an explicit API boundary. It is intentionally absent
        # by default: Eventpl never fetches arbitrary submission URLs or scrapes
        # YouTube pages. Deployments may inject an official API client.
        self._metadata_provider = metadata_provider

    def get_metadata(self, media_id: str) -> MediaMetadata | None:
        if self._metadata_provider is None:
            return None
        metadata = self._metadata_provider(media_id)
        if metadata is None:
            return None
        if isinstance(metadata, MediaMetadata):
            values = metadata
        else:
            if not isinstance(metadata, dict):
                raise TypeError("Provider metadata must be a mapping")
            values = MediaMetadata(
                title=str(metadata.get("title") or "").strip() or None,
                channel_name=str(metadata.get("channel_name", metadata.get("uploader")) or "").strip() or None,
                thumbnail_url=str(metadata.get("thumbnail_url") or "").strip() or None,
            )
        thumbnail_url = values.thumbnail_url[:500] if values.thumbnail_url else None
        parsed_thumbnail = urlparse(thumbnail_url) if thumbnail_url else None
        allowed_thumbnail = {"i.ytimg.com", "img.youtube.com"}
        if (
            parsed_thumbnail
            and parsed_thumbnail.scheme != "https"
            or parsed_thumbnail
            and parsed_thumbnail.hostname not in allowed_thumbnail
            or parsed_thumbnail
            and (parsed_thumbnail.username or parsed_thumbnail.password or parsed_thumbnail.port)
        ):
            thumbnail_url = None
        return MediaMetadata(
            title=values.title[:500] if values.title else None,
            channel_name=values.channel_name[:200] if values.channel_name else None,
            thumbnail_url=thumbnail_url,
        )

    def search_results(self, payload: dict, *, max_results: int = 5) -> ProviderSearchPage:
        """Normalize only video results returned by the official search API."""
        if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
            raise SearchUnavailable("YouTube search returned an invalid response")
        results = []
        for item in payload["items"][: max(1, min(max_results, 25))]:
            if not isinstance(item, dict):
                continue
            identifier = item.get("id") if isinstance(item.get("id"), dict) else {}
            media_id = identifier.get("videoId")
            snippet = item.get("snippet") if isinstance(item.get("snippet"), dict) else {}
            if not isinstance(media_id, str) or not self._id.fullmatch(media_id):
                continue
            title = str(snippet.get("title") or "").strip()[:500]
            if not title:
                continue
            thumbnails = snippet.get("thumbnails") if isinstance(snippet.get("thumbnails"), dict) else {}
            thumbnail = next((entry.get("url") for entry in thumbnails.values() if isinstance(entry, dict)), None)
            # Search responses are normalized without a second API call.
            safe_thumbnail = str(thumbnail)[:500] if thumbnail else None
            parsed_thumbnail = urlparse(str(safe_thumbnail)[:500]) if safe_thumbnail else None
            if (
                parsed_thumbnail
                and parsed_thumbnail.scheme != "https"
                or parsed_thumbnail
                and parsed_thumbnail.hostname not in {"i.ytimg.com", "img.youtube.com"}
                or parsed_thumbnail
                and (parsed_thumbnail.username or parsed_thumbnail.password or parsed_thumbnail.port)
            ):
                safe_thumbnail = None
            results.append(
                SearchResult(
                    provider="youtube",
                    external_id=media_id,
                    canonical_url=f"https://www.youtube.com/watch?v={media_id}",
                    title=title,
                    channel_name=str(snippet.get("channelTitle") or "").strip()[:200] or None,
                    thumbnail_url=safe_thumbnail,
                )
            )
        next_page = payload.get("nextPageToken")
        return ProviderSearchPage(tuple(results), str(next_page)[:200] if next_page else None)

    def create_player_config(self, media_id: str) -> dict[str, str]:
        if not self._id.fullmatch(media_id):
            raise ValueError("Malformed YouTube video ID")
        return {"provider": "youtube", "video_id": media_id}

    @classmethod
    def normalize_error(cls, code: int | str | None) -> tuple[str, str]:
        try:
            numeric_code = int(code) if code is not None else None
        except (TypeError, ValueError):
            numeric_code = None
        reason = cls._error_reasons.get(numeric_code, "provider_error")
        raw_code = str(code).strip()[:30] if code is not None and str(code).strip() else None
        return str(numeric_code) if numeric_code is not None else (raw_code or "unknown"), reason

    @classmethod
    def _validate_context_query(cls, query: dict[str, list[str]]) -> None:
        """Allow video context/tracking parameters without accepting playlists."""
        playlist = query.pop("list", None)
        if playlist is not None and (len(playlist) != 1 or not playlist[0].startswith("RD")):
            raise ValueError("Only individual videos are accepted")
        if set(query) - cls._ignored_query_params:
            raise ValueError("Only individual videos are accepted")

    def parse_url(self, value: str) -> ParsedMedia:
        if not isinstance(value, str) or len(value) > self._max_input:
            raise ValueError("URL is too long")
        value = value.strip()
        parsed = urlparse(value)
        if parsed.scheme.lower() not in {"http", "https"} or parsed.hostname not in self._hosts:
            raise ValueError("Only YouTube video URLs are accepted")
        if parsed.fragment or parsed.username or parsed.password:
            raise ValueError("Malformed YouTube URL")
        query = parse_qs(parsed.query, keep_blank_values=True)
        if parsed.hostname == "youtu.be":
            video_id = parsed.path.strip("/")
            if "/" in video_id or "v" in query:
                raise ValueError("Only individual videos are accepted")
            self._validate_context_query(query)
        else:
            if parsed.path not in {"/watch", "/"}:
                raise ValueError("Playlists and live streams are not accepted")
            if "v" not in query or len(query["v"]) != 1:
                raise ValueError("Only individual videos are accepted")
            video_id = query.pop("v")[0]
            self._validate_context_query(query)
        if not self._id.fullmatch(video_id):
            raise ValueError("Malformed YouTube video ID")
        return ParsedMedia("youtube", video_id, f"https://www.youtube.com/watch?v={video_id}")
