import json
import re

import pytest
from playwright.sync_api import Page, expect

from .helpers import create_event, login, public_url, submit_url

VIDEO = "https://www.youtube.com/watch?v=jNQXAC9IVRw"


@pytest.mark.phase9
def test_public_switches_all_locales_persists_and_preserves_form(page: Page) -> None:
    login(page)
    create_event(page, "Phase 9 public")
    page.goto(public_url(page))
    page.get_by_label("YouTube URL").fill(VIDEO)
    page.get_by_label("Name (optional)").fill("Keep this name")
    page.get_by_label("Current language").select_option("zh-TW")
    expect(page.locator("html")).to_have_attribute("lang", "zh-TW")
    expect(page.get_by_role("heading", name="提交點播請求")).to_be_visible()
    expect(page.get_by_label("YouTube 網址")).to_have_value(VIDEO)
    expect(page.get_by_label("名稱（選填）")).to_have_value("Keep this name")
    page.get_by_label("目前語言").select_option("ja-JP")
    expect(page.locator("html")).to_have_attribute("lang", "ja-JP")
    expect(page.get_by_role("heading", name="リクエストを送信")).to_be_visible()
    page.reload()
    expect(page.locator("html")).to_have_attribute("lang", "ja-JP")
    expect(page.get_by_role("heading", name="リクエストを送信")).to_be_visible()


@pytest.mark.phase9
def test_unsupported_locale_falls_back_to_english(page: Page) -> None:
    page.goto("/admin/login")
    page.context.add_cookies([{"name": "eventpl_locale", "value": "xx-XX", "url": page.url}])
    page.reload()
    expect(page.locator("html")).to_have_attribute("lang", "en")
    expect(page.get_by_role("heading", name="Admin login")).to_be_visible()
    expect(page.get_by_label("Current language")).to_have_value("en-US")


@pytest.mark.phase9
def test_admin_switch_keeps_moderation_and_event_state(page: Page) -> None:
    login(page)
    create_event(page, "Phase 9 admin")
    event_url = public_url(page)
    submit_url(page, event_url, VIDEO)
    page.goto("/admin")
    page.locator("#pending-submissions article").filter(has_text=VIDEO).get_by_role("button", name="Approve").click()
    expect(page.locator("#approved-queue article").filter(has_text=VIDEO)).to_be_visible()
    reason = page.locator("#approved-queue input[name=reason]").first
    reason.fill("preserve this moderation context")
    page.get_by_label("Current language").select_option("zh-TW")
    expect(page.locator("html")).to_have_attribute("lang", "zh-TW")
    expect(page.get_by_role("heading", name="管理：Phase 9 admin")).to_be_visible()
    expect(page.locator("#approved-queue input[name=reason]").first).to_have_value("preserve this moderation context")
    expect(page.locator("#approved-queue article").filter(has_text=VIDEO)).to_be_visible()


@pytest.mark.phase9
def test_player_switches_language_without_changing_provider_config(page: Page) -> None:
    login(page)
    create_event(page, "Phase 9 player")
    event_url = public_url(page)
    submit_url(page, event_url, VIDEO)
    page.goto("/admin")
    page.locator("#pending-submissions article").filter(has_text=VIDEO).get_by_role("button", name="Approve").click()
    page.get_by_role("button", name="Create player device (one-time URL)").click()
    player_url = page.locator("code").inner_text()
    page.route(
        "https://www.youtube.com/iframe_api",
        lambda route: route.fulfill(content_type="application/javascript", body=(
            "window.YT={PlayerState:{PLAYING:1,PAUSED:2,ENDED:0},"
            "Player:function(_, options){this.loadVideoById=function(){};this.stopVideo=function(){};"
            "this.getPlayerState=function(){return -1};setTimeout(function(){options.events.onReady()},0)}};"
            "setTimeout(function(){window.onYouTubeIframeAPIReady()},0);"
        )),
    )
    page.goto(player_url)
    config_before = json.loads(page.locator("#player-config").text_content())
    page.get_by_label("Current language").select_option("ja-JP")
    expect(page.locator("html")).to_have_attribute("lang", "ja-JP")
    expect(page.get_by_role("button", name="再生を開始")).to_be_visible()
    config_after = json.loads(page.locator("#player-config").text_content())
    assert config_after == config_before
    page.get_by_role("button", name="再生を開始").click()
    expect(page.locator("#status")).to_contain_text(re.compile("キューは空です|次の項目を読み込み中"), timeout=8_000)
