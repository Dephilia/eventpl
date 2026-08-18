import re

from playwright.sync_api import Page, expect

ADMIN_PASSWORD = "local-admin-password"


def login(page: Page) -> None:
    page.goto("/admin/login")
    page.get_by_label("Username").fill("admin")
    page.get_by_label("Password").fill(ADMIN_PASSWORD)
    page.get_by_role("button", name="Log in").click()
    expect(page).to_have_url(re.compile(r".*/admin(?:/create)?$"))


def create_event(page: Page, name: str) -> None:
    page.goto("/admin/create")
    page.get_by_label("Event name").fill(name)
    page.get_by_role("button", name="Create event").click()
    expect(page.get_by_role("heading", name=f"Admin: {name}")).to_be_visible()


def public_url(page: Page) -> str:
    return page.locator('a[href*="/e/"]').first.get_attribute("href")


def switch_event(page: Page, name: str) -> None:
    selector = page.get_by_label("Switch event")
    value = selector.locator("option", has_text=name).get_attribute("value")
    assert value is not None
    selector.select_option(value=value)
    expect(page.get_by_role("heading", name=f"Admin: {name}")).to_be_visible()


def submit_url(page: Page, event_url: str, video_url: str) -> None:
    page.goto(event_url)
    page.get_by_label("YouTube URL").fill(video_url)
    page.get_by_role("button", name="Submit request").click()
    expect(page.get_by_role("heading", name="Request sent")).to_be_visible()


def approve_submission(page: Page, video_url: str) -> None:
    page.locator("article").filter(has_text=video_url).get_by_role("button", name="Approve").click()
    expect(page.locator("article").filter(has_text=video_url)).to_have_count(1)
