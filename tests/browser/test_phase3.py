import re
from urllib.parse import urlparse

import pytest
from playwright.sync_api import Page, expect

from .helpers import create_event, login, public_url, submit_url

VIDEO = "https://www.youtube.com/watch?v=jNQXAC9IVRw"


@pytest.mark.phase3
def test_event_bound_player_ui_and_token_rejection(page: Page) -> None:
    login(page)
    create_event(page, "Player Gate")
    event_url = public_url(page)
    submit_url(page, event_url, VIDEO)

    page.goto("/admin")
    page.locator("article").filter(has_text=VIDEO).get_by_role("button", name="Approve").click()
    page.get_by_role("button", name="Create player device (one-time URL)").click()
    player_url = page.locator("code").inner_text()
    parsed = urlparse(player_url)
    match = re.fullmatch(r"/e/(\d+)/player/([^/]+)", parsed.path)
    assert match is not None
    event_id, token = match.groups()
    assert parsed.query == ""
    assert parsed.fragment == ""

    # A token is bound to its event; only the numeric event ID is changed here.
    rejected = page.goto(f"{parsed.scheme}://{parsed.netloc}/e/999999/player/{token}")
    assert rejected is not None and rejected.status == 404

    # Keep the gate deterministic without claiming that external YouTube playback works.
    page.route(
        "https://www.youtube.com/iframe_api",
        lambda route: route.fulfill(
            content_type="application/javascript",
            body=(
                "window.YT={PlayerState:{PLAYING:1,PAUSED:2,ENDED:0},"
                "Player:function(_, options){this.loadVideoById=function(){};"
                "this.stopVideo=function(){};this.getPlayerState=function(){return -1};"
                "setTimeout(function(){options.events.onReady()},0)}};"
                "setTimeout(function(){window.onYouTubeIframeAPIReady()},0);"
            ),
        ),
    )
    page.goto(player_url)
    expect(page.get_by_role("heading", name="Player Gate")).to_be_visible()
    expect(page.get_by_role("button", name="Start playback")).to_be_visible()
    expect(page.locator('script[src="https://www.youtube.com/iframe_api"]')).to_have_count(1)
    expect(page.get_by_text("Emergency stop / blank")).to_have_count(0)
    expect(page.get_by_text("Audit log")).to_have_count(0)

    page.get_by_role("button", name="Start playback").click()
    expect(page.locator("#status")).to_have_text(
        re.compile(r"^(Ready|Loading next item|Playing|Queue empty|Player error:.*|.*failed.*)$"),
        timeout=10_000,
    )
    assert event_id.isdigit()
