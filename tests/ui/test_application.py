"""One application instead of single pages: what is open stays open, and everything is one step away."""

from __future__ import annotations

import re

import pytest

pytest.importorskip("playwright")

from playwright.sync_api import Page, expect

FAILED = "#/files?state=failed"


def opened(page: Page) -> str:
    return page.locator("#inspector h2").inner_text()


def test_the_arrow_keys_go_from_file_to_file(open_page) -> None:
    page = open_page("#/files")
    names = page.locator(".files .key").all_inner_texts()
    expect(page.locator("#inspector h2")).to_have_text(names[0])

    page.keyboard.press("ArrowDown")
    page.keyboard.press("j")
    expect(page.locator("#inspector h2")).to_have_text(names[2])
    page.keyboard.press("ArrowUp")

    expect(page.locator("#inspector h2")).to_have_text(names[1])
    expect(page.locator(".files [aria-current] .key")).to_have_text(names[1])


def test_going_back_leaves_the_files_and_not_only_the_last_one(open_page) -> None:
    page = open_page("#/control")
    page.locator(".pages").get_by_role("link", name="Files").click()
    page.locator("#inspector img").wait_for()
    for _ in range(3):
        page.keyboard.press("ArrowDown")
    page.locator(".files a").nth(5).click()

    page.go_back()

    expect(page.locator("h1")).to_have_text("Control center")


def test_a_file_that_was_closed_stays_closed(open_page) -> None:
    page = open_page("#/files")
    page.locator("#inspector img").wait_for()

    page.get_by_role("button", name="Close").click()
    page.evaluate("dispatchEvent(new Event('tapline:changed'))")
    page.wait_for_load_state("networkidle")

    expect(page.locator("#inspector")).to_be_hidden()


def test_a_failed_file_says_why_and_shows_what_came(open_page) -> None:
    page = open_page(FAILED)

    expect(page.locator(".files li").first).to_contain_text(re.compile("threshold|border"))
    expect(page.locator("#inspector .why-failed")).to_have_text(re.compile("threshold|border"))
    expect(page.locator("#inspector .state")).to_have_text("Failed")
    expect(page.locator("#inspector img")).to_have_js_property("naturalWidth", 720)


def test_the_settings_open_beside_the_picture(open_page) -> None:
    page = open_page(FAILED)
    name = opened(page)

    page.locator("#inspector").get_by_role("link", name="Settings").click()

    expect(page.locator("h1")).to_have_text("Edge detection")
    expect(page.locator(".settings, table").first).to_be_visible()
    expect(page.locator("#inspector h2")).to_have_text(name)


@pytest.mark.parametrize(
    ("typed", "group", "leads_to"),
    [
        ("secur", "Pages", "Security"),
        ("min_area", "Settings", "Blob detection"),
        ("blob_count", "Signals", "Blob count"),
        ("blob count", "Signals", "Blob count"),
    ],
)
def test_search_leads_everywhere(open_page, typed: str, group: str, leads_to: str) -> None:
    page = open_page("#/control")
    page.keyboard.press("Control+k")
    page.keyboard.type(typed)
    expect(page.get_by_role("group", name=group).get_by_role("option").first).to_be_visible()

    page.keyboard.press("Enter")

    expect(page.locator("h1")).to_have_text(leads_to)
    expect(page.locator("dialog")).to_have_count(0)


def test_search_finds_a_file_by_a_part_of_its_name(open_page) -> None:
    page = open_page("#/control")
    page.locator("#search").click()
    page.keyboard.type("SEAM_")
    found = page.get_by_role("group", name="Files").get_by_role("option")
    expect(found).to_have_count(6)
    name = found.nth(1).locator("span").first.inner_text()

    page.keyboard.press("ArrowDown")
    page.keyboard.press("Enter")

    expect(page.locator("#inspector h2")).to_have_text(name)


def test_search_closes_without_a_trace(open_page) -> None:
    page = open_page("#/files")
    page.locator("#inspector img").wait_for()
    before = page.url
    page.keyboard.press("/")
    expect(page.get_by_role("combobox", name="Search")).to_be_focused()

    page.keyboard.press("Escape")

    expect(page.locator("dialog")).to_have_count(0)
    expect(page.locator("#inspector")).to_be_visible()  # the key closed the search and nothing else
    assert page.url == before


def test_a_phone_shows_the_file_over_the_page_and_returns(open_page) -> None:
    page = open_page("#/files", width=390)
    page.locator(".files a").nth(3).click()
    panel = page.locator("#inspector")
    expect(panel).to_be_visible()
    assert panel.bounding_box() == {"x": 0, "y": 0, "width": 390, "height": 900}

    page.get_by_role("button", name="Close").click()

    expect(panel).to_be_hidden()
    expect(page.locator(".files a").nth(3)).to_be_in_viewport()


def test_what_was_typed_stays_when_another_file_is_opened(open_page) -> None:
    page = open_page("#/account?next=x")
    page.locator("main input").first.fill("editor")
    page.locator("main input[type=password]").fill("tapline-demo")
    page.keyboard.press("Enter")
    expect(page.locator("#account")).to_contain_text("editor")
    page.goto(page.url.split("#")[0] + "#/files?processor=blob_detection")
    page.locator("#inspector").get_by_role("link", name="Settings").click()
    page.locator("main").get_by_role("link", name="Edit").click()
    field = page.locator("main form input").first
    field.fill("42")

    page.get_by_role("button", name="Close").click()

    expect(page.locator("#inspector")).to_be_hidden()
    expect(field).to_have_value("42")


def test_the_main_pages_are_at_the_bottom_of_a_phone(open_page) -> None:
    page = open_page("#/control", width=390)
    dock = page.get_by_role("navigation", name="Main")

    dock.get_by_role("link", name="Files").click()
    expect(page.locator("h1")).to_have_text("Files")
    expect(dock.locator("[aria-current]")).to_have_text("Files")

    dock.get_by_role("button", name="Search").click()
    expect(page.get_by_role("combobox", name="Search")).to_be_focused()


@pytest.mark.parametrize("width", [320, 390])
def test_every_word_at_the_bottom_of_a_phone_is_visible(open_page, width: int) -> None:
    page = open_page("#/control", width=width)

    last = page.locator(".dock > *").last.bounding_box()

    assert last["x"] + last["width"] <= width


def test_files_are_an_album_on_a_phone(open_page) -> None:
    page = open_page("#/files", width=390)
    one, two = (page.locator(".files li").nth(i).bounding_box() for i in (0, 1))

    assert one["y"] == two["y"]
    assert page.locator(".files .thumb").first.bounding_box()["width"] > 160


def test_a_finger_goes_from_file_to_file(open_page) -> None:
    page = open_page("#/files", width=390)
    names = page.locator(".files .key").all_inner_texts()
    page.locator(".files a").first.click()
    swipe = """(panel, [x, y]) => {
        const touch = (at) => [new Touch({ identifier: 1, target: panel, clientX: at[0], clientY: at[1] })];
        panel.dispatchEvent(new TouchEvent("touchstart", { touches: touch([200, 300]) }));
        panel.dispatchEvent(new TouchEvent("touchend", { changedTouches: touch([200 + x, 300 + y]) }));
    }"""
    panel = page.locator("#inspector")

    panel.evaluate(swipe, [-120, 10])
    expect(panel.locator("h2")).to_have_text(names[1])
    panel.evaluate(swipe, [-80, 200])  # that was scrolling
    expect(panel.locator("h2")).to_have_text(names[1])
    panel.evaluate(swipe, [120, 0])
    expect(panel.locator("h2")).to_have_text(names[0])


def test_a_file_opens_beside_the_page_it_was_found_on(open_page) -> None:
    page = open_page("#/processors?processor=edge_detection")
    page.wait_for_load_state("networkidle")
    asked: list[str] = []
    page.on("request", lambda request: asked.append(request.url))

    page.locator(".strip a").nth(1).click()

    expect(page.locator("#inspector h2")).to_have_text(re.compile("seam_"))
    expect(page.locator("h1")).to_have_text("Edge detection")

    page.go_back()
    expect(page.locator("#inspector")).to_be_hidden()
    assert not [url for url in asked if "/api/overview" in url], "the page itself is not loaded again"


def test_the_time_range_holds_on_every_page(open_page) -> None:
    page = open_page("#/processors")
    page.get_by_role("link", name="24 hours").click()

    page.locator(".processor-row").filter(has_text="Blob detection").click()
    expect(page.locator("h1")).to_have_text("Blob detection")
    expect(page.locator(".head .choice [aria-current]")).to_have_text("24 hours")

    page.locator(".pages").get_by_role("link", name="Signals").click()
    expect(page.locator(".head .choice [aria-current]")).to_have_text("24 hours")


def test_the_signals_are_set_in_below_their_page(open_page) -> None:
    page = open_page("#/control")
    parent = page.locator(".pages").get_by_role("link", name="Signals").bounding_box()
    expect(page.locator("#tree a")).to_have_count(6)

    for child in page.locator("#tree a span:first-child").all():
        assert child.bounding_box()["x"] >= parent["x"] + 20
