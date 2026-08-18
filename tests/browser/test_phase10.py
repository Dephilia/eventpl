"""Phase 10 visual review gate.

The screenshots are intentionally generated during the gate rather than checked
into source: the manifest and viewport names make each review reproducible while
keeping provider frames and machine-specific font rasterization out of git.
"""

from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from .helpers import create_event, login, public_url, submit_url

VIDEO = "https://www.youtube.com/watch?v=jNQXAC9IVRw"
ARTIFACT_DIR = Path("test-results/phase10")


def _screenshot(page: Page, name: str) -> None:
    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=ARTIFACT_DIR / f"{name}.png", full_page=True)


def _no_overflow(page: Page) -> None:
    assert page.locator("body").evaluate("element => element.scrollWidth <= element.clientWidth")


@pytest.mark.phase10
def test_public_visual_review_phone_tablet_desktop_and_locales(page: Page) -> None:
    login(page)
    create_event(page, "Phase 10 public visual")
    page.goto(public_url(page))

    for viewport, name in [((320, 568), "public-phone"), ((768, 1024), "public-tablet"), ((1440, 900), "public-desktop")]:
        page.set_viewport_size({"width": viewport[0], "height": viewport[1]})
        expect(page.locator(".event-hero")).to_be_visible()
        expect(page.get_by_role("heading", name="Find a YouTube video")).to_be_visible()
        expect(page.get_by_role("heading", name="Submit request")).to_be_visible()
        expect(page.get_by_role("button", name="Submit request")).to_have_css("min-height", "44px")
        _no_overflow(page)
        _screenshot(page, name)

    for locale, heading in [("zh-TW", "尋找 YouTube 影片"), ("ja-JP", "YouTube 動画を探す")]:
        page.locator("#language-select").select_option(locale)
        expect(page.locator("html")).to_have_attribute("lang", "zh-TW" if locale == "zh-TW" else "ja-JP")
        expect(page.get_by_role("heading", name=heading)).to_be_visible()
        _no_overflow(page)


@pytest.mark.phase10
def test_admin_visual_workspace_landmarks_and_responsive_layout(page: Page) -> None:
    login(page)
    create_event(page, "Phase 10 admin visual")
    event_url = public_url(page)
    submit_url(page, event_url, VIDEO)
    page.goto("/admin")

    for viewport, name in [((768, 1024), "admin-tablet"), ((1440, 900), "admin-desktop")]:
        page.set_viewport_size({"width": viewport[0], "height": viewport[1]})
        expect(page.locator(".workspace-header")).to_be_visible()
        expect(page.locator("#pending-submissions")).to_be_visible()
        expect(page.locator("#approved-queue")).to_be_visible()
        expect(page.locator("#playback-status")).to_be_visible()
        expect(page.locator("#playback-errors")).to_be_visible()
        expect(page.get_by_role("button", name="Emergency stop / blank Phase 10 admin")).to_be_visible()
        _no_overflow(page)
        _screenshot(page, name)

    page.locator("#language-select").select_option("zh-TW")
    expect(page.locator("html")).to_have_attribute("lang", "zh-TW")
    expect(page.get_by_role("heading", name="管理：Phase 10 admin visual")).to_be_visible()
    _no_overflow(page)


@pytest.mark.phase10
def test_player_visual_review_large_display_and_no_overflow(page: Page) -> None:
    login(page)
    create_event(page, "Phase 10 player visual")
    event_url = public_url(page)
    submit_url(page, event_url, VIDEO)
    page.goto("/admin")
    page.locator("#pending-submissions article").filter(has_text=VIDEO).get_by_role("button", name="Approve").click()
    page.get_by_role("button", name="Create player device (one-time URL)").click()
    player_url = page.locator("code").inner_text()
    page.route(
        "https://www.youtube.com/iframe_api",
        lambda route: route.fulfill(
            content_type="application/javascript",
            body=(
                "window.YT={PlayerState:{PLAYING:1,PAUSED:2,ENDED:0},"
                "Player:function(_, options){this.loadVideoById=function(){};this.stopVideo=function(){};"
                "this.getPlayerState=function(){return -1};setTimeout(function(){options.events.onReady()},0)}};"
                "setTimeout(function(){window.onYouTubeIframeAPIReady()},0);"
            ),
        ),
    )
    page.goto(player_url)
    page.set_viewport_size({"width": 1920, "height": 1080})
    expect(page.locator("body")).to_have_class("player-body")
    expect(page.get_by_role("heading", name="Phase 10 player visual")).to_be_visible()
    expect(page.get_by_role("button", name="Start playback")).to_be_visible()
    expect(page.get_by_role("button", name="Stop playback")).to_be_visible()
    expect(page.locator(".player-stage")).to_have_attribute("aria-label", "Video playback area")
    _no_overflow(page)
    _screenshot(page, "player-large-display")

    page.locator("#language-select").select_option("ja-JP")
    expect(page.locator("html")).to_have_attribute("lang", "ja-JP")
    expect(page.get_by_role("button", name="再生を開始")).to_be_visible()
    _no_overflow(page)
