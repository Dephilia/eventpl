import json

import pytest
from sqlalchemy import select

from app.models import AuditEvent, Event
from app.providers import SearchUnavailable, YouTubeAdapter, YouTubeDataApiClient
from app.services import search_youtube


@pytest.mark.phase7
def test_official_search_client_uses_bounded_video_query_and_mocked_response():
    calls = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def read(self):
            return b"{}"

    def opener(url, timeout):
        calls.append((url, timeout))
        response = Response()
        response.__class__.read = lambda self: json.dumps({
            "items": [{
                "id": {"kind": "youtube#video", "videoId": "dQw4w9WgXcQ"},
                "snippet": {"title": "Mock result", "channelTitle": "Mock channel", "thumbnails": {"default": {"url": "https://i.ytimg.com/x.jpg"}}},
            }],
            "nextPageToken": "next-token",
        }).encode()
        return response

    client = YouTubeDataApiClient("test-key", opener=opener, max_results=5)
    payload = client.search("  cats & dogs  ")
    page = YouTubeAdapter().search_results(payload)
    assert page.results[0].canonical_url == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    assert page.results[0].title == "Mock result"
    assert page.next_page_token == "next-token"
    assert "type=video" in calls[0][0]
    assert "key=test-key" in calls[0][0]
    assert calls[0][1] == 3


@pytest.mark.phase7
def test_search_requires_explicit_api_configuration_and_does_not_write_submissions(db, monkeypatch):
    event = Event(name="Search boundary")
    db.add(event)
    db.commit()
    from app.config import get_settings
    settings = get_settings()
    monkeypatch.setattr(settings, "youtube_search_enabled", False)
    monkeypatch.setattr(settings, "youtube_search_api_key", None)
    monkeypatch.setattr(settings, "youtube_data_api_key", None)
    with pytest.raises(SearchUnavailable, match="not configured"):
        search_youtube(event, "music", "127.0.0.1")
    assert db.scalar(select(AuditEvent).where(AuditEvent.event_id == event.id)) is None


@pytest.mark.phase7
def test_niconico_is_explicitly_disabled_and_no_playback_adapter_exists():
    with pytest.raises(ValueError, match="Unsupported media provider"):
        from app.services import provider_adapter
        provider_adapter("niconico")
