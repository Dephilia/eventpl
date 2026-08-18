import re

import pytest
from playwright.sync_api import Page, expect

from .helpers import create_event, login, public_url, submit_url

VIDEO = "https://www.youtube.com/watch?v=jNQXAC9IVRw"
SECOND_VIDEO = "https://www.youtube.com/watch?v=BaW_jenozKc"


@pytest.mark.phase4
def test_admin_receives_submission_and_moderates_without_navigation(page: Page) -> None:
    login(page)
    create_event(page, "Live admin gate")
    event_url = public_url(page)
    admin_url = page.url

    customer = page.context.new_page()
    submit_url(customer, event_url, VIDEO)
    expect(page).to_have_url(admin_url)
    request_card = page.locator("#pending-submissions article").filter(has_text=VIDEO)
    expect(request_card).to_be_visible(timeout=8_000)

    request_card.get_by_role("button", name="Approve").click()
    expect(page).to_have_url(admin_url)
    expect(page.locator("#pending-submissions article").filter(has_text=VIDEO)).to_have_count(0)
    expect(page.locator("#approved-queue article").filter(has_text=VIDEO)).to_be_visible()
    expect(page.locator("#dashboard-update-status")).to_have_text(re.compile("Updated|Saving"))
    customer.close()


@pytest.mark.phase4
def test_player_recovers_and_claims_item_approved_after_start(page: Page) -> None:
    login(page)
    create_event(page, "Player recovery gate")
    event_url = public_url(page)

    # Create the player before anything is queued, then use the deterministic API
    # stub so this scenario tests Eventpl polling/recovery, not YouTube availability.
    page.get_by_role("button", name="Create player device (one-time URL)").click()
    player_url = page.locator("code").inner_text()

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
    page.get_by_role("button", name="Start playback").click()
    expect(page.locator("#status")).to_have_text(re.compile("Queue empty|Loading next item|Ready"), timeout=5_000)

    # Submit and approve only after Start. The player began with an empty queue,
    # so its short poll must notice the new item and claim it without a reload.
    customer = page.context.new_page()
    submit_url(customer, event_url, VIDEO)
    admin = page.context.new_page()
    login(admin)
    admin.locator("#pending-submissions article").filter(has_text=VIDEO).get_by_role("button", name="Approve").click()
    expect(page.locator("#status")).to_have_text(re.compile("Recovering player|Loading next item"), timeout=8_000)
    expect(page.locator("#status")).not_to_have_text("Stopped", timeout=3_000)
    customer.close()
    admin.close()
