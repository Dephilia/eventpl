import json

import pytest
from playwright.sync_api import Page, expect

from .helpers import create_event, login, public_url


@pytest.mark.phase7
def test_youtube_search_uses_mocked_official_api_and_selection_enters_url_flow(page: Page) -> None:
    login(page)
    create_event(page, "Phase 7 search")
    event_url = public_url(page)
    page.route("**/e/*/search?*", lambda route: route.fulfill(
        status=200,
        content_type="application/json",
        body=json.dumps({"results": [{
            "provider": "youtube",
            "external_id": "dQw4w9WgXcQ",
            "canonical_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "title": "Mocked API result",
            "channel_name": "Mock channel",
            "thumbnail_url": None,
        }]}),
    ))
    page.goto(event_url)
    page.get_by_label("Search query").fill("mock song")
    page.get_by_role("button", name="Search").click()
    expect(page.get_by_text("Mocked API result")).to_be_visible()
    page.get_by_role("button", name="Use this video").click()
    expect(page.get_by_label("YouTube URL")).to_have_value("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
    expect(page.get_by_text("URL selected. Submit the request for organizer approval.")).to_be_visible()
    page.get_by_role("button", name="Submit request").click()
    expect(page.get_by_role("heading", name="Request sent")).to_be_visible()


@pytest.mark.phase7
def test_unconfigured_search_and_niconico_messaging_are_explicit(page: Page) -> None:
    login(page)
    create_event(page, "Phase 7 disabled providers")
    page.goto(public_url(page))
    page.get_by_label("Search query").fill("anything")
    page.get_by_role("button", name="Search").click()
    expect(page.get_by_role("status")).to_contain_text("not configured")
    expect(page.get_by_text("Niconico is currently unavailable")).to_be_visible()
    expect(page.get_by_text("Niconico URLs are not accepted")).to_be_visible()
