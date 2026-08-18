import pytest
from playwright.sync_api import Page, expect

from .helpers import create_event, login, public_url, submit_url, switch_event

VIDEO_ALPHA = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


@pytest.mark.phase1
def test_event_submission_moderation_isolation(page: Page, base_url: str) -> None:
    login(page)
    create_event(page, "Event Alpha")
    alpha_url = public_url(page)
    create_event(page, "Event Beta")
    beta_url = public_url(page)
    assert alpha_url != beta_url

    switch_event(page, "Event Alpha")
    submit_url(page, alpha_url, VIDEO_ALPHA)
    page.goto(f"{base_url}/admin")
    page.locator("article").filter(has_text=VIDEO_ALPHA).get_by_role("button", name="Approve").click()
    expect(page.locator("article").filter(has_text=VIDEO_ALPHA)).to_contain_text("#1")

    switch_event(page, "Event Beta")
    expect(page.get_by_role("heading", name="Admin: Event Beta")).to_be_visible()
    expect(page.get_by_text(VIDEO_ALPHA)).to_have_count(0)
    expect(page.get_by_text("No pending submissions.")).to_be_visible()
    page.goto(beta_url)
    expect(page.get_by_role("heading", name="Event Beta")).to_be_visible()
    expect(page.get_by_text(VIDEO_ALPHA)).to_have_count(0)
    page.goto(alpha_url)
    expect(page.get_by_role("heading", name="Event Alpha")).to_be_visible()
