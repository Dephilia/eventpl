import re

import pytest
from playwright.sync_api import Page, expect

from .helpers import create_event, login, public_url, submit_url

VIDEO = "https://www.youtube.com/watch?v=jNQXAC9IVRw"
SECOND_VIDEO = "https://www.youtube.com/watch?v=BaW_jenozKc"


@pytest.mark.phase6
def test_embed_unavailable_actions_and_server_queue_continuation(page: Page) -> None:
    login(page)
    create_event(page, "Phase 6 compatibility")
    event_url = public_url(page)
    submit_url(page, event_url, VIDEO)
    submit_url(page, event_url, SECOND_VIDEO)
    page.goto("/admin")
    page.locator("#pending-submissions article").filter(has_text=VIDEO).get_by_role("button", name="Approve").click()
    page.locator("#pending-submissions article").filter(has_text=SECOND_VIDEO).get_by_role("button", name="Approve").click()
    page.get_by_role("button", name="Create player device (one-time URL)").click()
    player_url = page.locator("code").inner_text()

    page.route(
        "https://www.youtube.com/iframe_api",
        lambda route: route.fulfill(
            content_type="application/javascript",
            body=(
                "window.YT={PlayerState:{PLAYING:1,PAUSED:2,ENDED:0},"
                "Player:function(_, options){this.loadVideoById=function(){setTimeout(function(){options.events.onError({data:101})},0)};"
                "this.stopVideo=function(){};this.getPlayerState=function(){return -1};"
                "setTimeout(function(){options.events.onReady()},0)}};"
                "setTimeout(function(){window.onYouTubeIframeAPIReady()},0);"
            ),
        ),
    )
    page.goto(player_url)
    page.get_by_role("button", name="Start playback").click()
    expect(page.locator("#status")).to_contain_text("embedded player", timeout=8_000)
    expect(page.get_by_role("button", name="Open on YouTube")).to_be_visible()
    expect(page.get_by_role("button", name="Retry")).to_be_visible()
    expect(page.get_by_role("button", name="Skip item")).to_be_visible()
    expect(page.get_by_role("button", name="Stop playback")).to_be_visible()

    page.get_by_role("button", name="Skip item").click()
    expect(page.locator("#status")).to_contain_text(re.compile("Loading|Queue empty"), timeout=8_000)


@pytest.mark.phase6
def test_admin_clear_playback_errors_hides_dashboard_but_keeps_audit(page: Page) -> None:
    login(page)
    create_event(page, "Phase 6 clear errors")
    event_url = public_url(page)
    submit_url(page, event_url, VIDEO)
    page.goto("/admin")
    card = page.locator("#pending-submissions article").filter(has_text=VIDEO)
    card.get_by_role("button", name="Approve").click()
    page.get_by_role("button", name="Create player device (one-time URL)").click()
    player_url = page.locator("code").inner_text()
    page.route(
        "https://www.youtube.com/iframe_api",
        lambda route: route.fulfill(content_type="application/javascript", body=(
            "window.YT={PlayerState:{PLAYING:1,PAUSED:2,ENDED:0},Player:function(_,o){"
            "this.loadVideoById=function(){setTimeout(function(){o.events.onError({data:101})},0)};"
            "this.stopVideo=function(){};this.getPlayerState=function(){return -1};"
            "setTimeout(function(){o.events.onReady()},0)}};setTimeout(function(){window.onYouTubeIframeAPIReady()},0);"
        )),
    )
    page.goto(player_url)
    page.get_by_role("button", name="Start playback").click()
    expect(page.locator("#status")).to_contain_text("embedded player", timeout=8_000)
    page.goto("/admin")
    expect(page.locator("#playback-errors")).to_contain_text("jNQXAC9IVRw", timeout=8_000)
    page.get_by_role("button", name="Clear playback errors").click()
    expect(page.locator("#playback-errors")).to_contain_text("No failed playback items.")
    page.goto("/admin/audit")
    expect(page.locator("body")).to_contain_text("playback_failed")
