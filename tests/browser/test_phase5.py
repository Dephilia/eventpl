import re

import pytest
from playwright.sync_api import Page, expect

from .helpers import login, public_url, submit_url

VIDEO = "https://www.youtube.com/watch?v=jNQXAC9IVRw"


def configure_event(page: Page, policy: str, manual: bool = True) -> str:
    page.goto("/admin/create")
    page.get_by_label("Event name").fill(f"Phase 5 {policy} {'manual' if manual else 'auto'}")
    page.get_by_label(policy).check()
    if manual:
        page.get_by_label("Require manual approval").check()
    else:
        page.get_by_label("Require manual approval").uncheck()
    page.get_by_role("button", name="Create event").click()
    return public_url(page)


@pytest.mark.phase5
@pytest.mark.parametrize("policy", ["event_history", "active_queue", "allow_all"])
def test_duplicate_policy_enforces_event_scoped_submission_rules(page: Page, policy: str) -> None:
    login(page)
    event_url = configure_event(page, policy)
    submit_url(page, event_url, VIDEO)
    if policy == "active_queue":
        page.goto("/admin")
        page.locator("#pending-submissions article").filter(has_text=VIDEO).get_by_role("button", name="Approve").click()
    page.goto(event_url)
    page.get_by_label("YouTube URL").fill(VIDEO)
    page.get_by_role("button", name="Submit request").click()
    if policy == "allow_all":
        expect(page.get_by_role("heading", name="Request sent")).to_be_visible()
    else:
        expect(page.get_by_text("already been submitted").or_(page.get_by_text("already active in the queue"))).to_be_visible()
    if policy == "active_queue":
        page.goto("/admin")
        page.locator("#approved-queue article").filter(has_text=VIDEO).get_by_role("button", name=re.compile("Remove from")).click()
        submit_url(page, event_url, VIDEO)


@pytest.mark.phase5
def test_manual_and_auto_approval_browser_flow(page: Page) -> None:
    login(page)
    manual_url = configure_event(page, "event_history", manual=True)
    submit_url(page, manual_url, VIDEO)
    page.goto("/admin")
    expect(page.locator("#pending-submissions article").filter(has_text=VIDEO)).to_be_visible()
    page.locator("#pending-submissions article").filter(has_text=VIDEO).get_by_role("button", name="Approve").click()
    expect(page.locator("#approved-queue article").filter(has_text=VIDEO)).to_be_visible()

    auto_url = configure_event(page, "allow_all", manual=False)
    submit_url(page, auto_url, VIDEO)
    page.goto("/admin")
    expect(page.get_by_text("Approval:").filter(has_text="automatic")).to_be_visible()
    expect(page.locator("#pending-submissions article").filter(has_text=VIDEO)).to_have_count(0)
    expect(page.locator("#approved-queue article").filter(has_text=VIDEO)).to_be_visible()
