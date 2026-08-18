import pytest
from playwright.sync_api import Page, expect

from .helpers import create_event, login, public_url, submit_url

VIDEO = "https://www.youtube.com/watch?v=jNQXAC9IVRw"


@pytest.mark.phase8
def test_public_request_is_responsive_and_keyboard_friendly(page: Page) -> None:
    login(page)
    create_event(page, "Phase 8 public")
    page.goto(public_url(page))
    page.set_viewport_size({"width": 320, "height": 568})

    expect(page.locator("html")).to_have_attribute("lang", "en")
    expect(page.locator("body")).to_have_css("overflow-x", "hidden")
    expect(page.locator("#youtube-url")).to_have_attribute("inputmode", "url")
    expect(page.get_by_role("button", name="Submit request")).to_have_css("min-height", "44px")
    page.keyboard.press("Tab")
    expect(page.locator(":focus")).to_have_count(1)
    page.get_by_label("YouTube URL").fill(VIDEO)
    page.get_by_label("Name (optional)").fill("Mobile guest")
    page.get_by_role("button", name="Submit request").click()
    expect(page.get_by_role("heading", name="Request sent")).to_be_visible()
    expect(page.get_by_role("status")).to_be_visible()


@pytest.mark.phase8
def test_admin_mobile_actions_and_desktop_panels_have_accessible_structure(page: Page) -> None:
    login(page)
    create_event(page, "Phase 8 admin")
    event_url = public_url(page)
    submit_url(page, event_url, VIDEO)
    page.goto("/admin")
    page.set_viewport_size({"width": 768, "height": 1024})

    expect(page.locator("#dashboard-state")).to_be_visible()
    expect(page.locator("#playback-status")).to_have_attribute("aria-live", "polite")
    expect(page.locator("#pending-submissions article").filter(has_text=VIDEO)).to_be_visible()
    expect(page.get_by_role("button", name="Emergency stop / blank Phase 8 admin")).to_have_css("min-height", "44px")
    page.locator("#pending-submissions article").filter(has_text=VIDEO).get_by_role("button", name="Approve").click()
    expect(page.locator("#approved-queue article").filter(has_text=VIDEO)).to_be_visible()
    queue_card = page.locator("#approved-queue article").filter(has_text=VIDEO)
    expect(queue_card.get_by_role("button", name="Up")).to_be_visible()
    expect(queue_card.get_by_role("button", name="Down")).to_be_visible()
    expect(queue_card.get_by_role("button", name="Remove from Phase 8 admin")).to_be_visible()

    page.set_viewport_size({"width": 1440, "height": 900})
    expect(page.locator("#pending-submissions")).to_be_visible()
    expect(page.locator("#approved-queue")).to_be_visible()
    expect(page.locator("#playback-status")).to_be_visible()
    assert page.locator("#dashboard-state").evaluate("element => element.scrollWidth <= element.clientWidth")


@pytest.mark.phase8
def test_player_layout_is_responsive_without_claiming_hardware_playback(page: Page) -> None:
    login(page)
    create_event(page, "Phase 8 player")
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
    page.set_viewport_size({"width": 375, "height": 667})
    expect(page.locator("body")).to_have_class("player-body")
    expect(page.locator(".player-stage")).to_have_attribute("aria-label", "Video playback area")
    expect(page.locator("#status")).to_have_attribute("role", "status")
    expect(page.get_by_role("button", name="Start playback")).to_be_visible()
    assert page.locator("body").evaluate("element => element.scrollWidth <= element.clientWidth")
