import pytest
from playwright.sync_api import Page, expect

from .helpers import create_event, login, public_url, submit_url

VIDEO_ONE = "https://www.youtube.com/watch?v=BaW_ijen6a4"
VIDEO_TWO = "https://www.youtube.com/watch?v=9bZkp7q19f0"


@pytest.mark.phase2
def test_approved_queue_controls_order_persistence_and_audit(page: Page) -> None:
    login(page)
    create_event(page, "Queue Gate")
    event_url = public_url(page)

    submit_url(page, event_url, VIDEO_ONE)
    submit_url(page, event_url, VIDEO_TWO)
    page.goto("/admin")
    for video_url in (VIDEO_ONE, VIDEO_TWO):
        page.locator("article").filter(has_text=video_url).get_by_role("button", name="Approve").click()
    expect(page.locator("article").filter(has_text=VIDEO_ONE)).to_contain_text("#1")
    expect(page.locator("article").filter(has_text=VIDEO_TWO)).to_contain_text("#2")

    second = page.locator("article").filter(has_text=VIDEO_TWO)
    expect(second.get_by_role("button", name="Top")).to_be_visible()
    expect(second.get_by_role("button", name="Up")).to_be_visible()
    expect(second.get_by_role("button", name="Down")).to_be_visible()
    second.get_by_role("button", name="Top").click()
    expect(page.locator("article").filter(has_text=VIDEO_TWO)).to_contain_text("#1")
    expect(page.locator("article").filter(has_text=VIDEO_ONE)).to_contain_text("#2")

    first = page.locator("article").filter(has_text=VIDEO_TWO)
    first.get_by_role("button", name="Remove from Queue Gate").click()
    page.reload()
    expect(page.locator("article").filter(has_text=VIDEO_TWO)).to_have_count(0)
    expect(page.locator("article").filter(has_text=VIDEO_ONE)).to_contain_text("#1")

    page.get_by_role("link", name="Audit log").click()
    expect(page.get_by_text("queue_top")).to_be_visible()
    expect(page.get_by_text("queue_removed")).to_be_visible()
