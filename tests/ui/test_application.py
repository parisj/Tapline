"""One application instead of single pages: what is open stays open, and everything is one step away."""

from __future__ import annotations

import re

import pytest

pytest.importorskip("playwright")

from playwright.sync_api import Page, expect

FAILED = "#/files?state=failed"
OVERVIEW = re.compile(r"^\d+ files failed$")  # its heading says what matters first


def opened(page: Page) -> str:
    return page.locator("#inspector h2").inner_text()


def test_a_file_opens_beside_the_page_it_was_found_on(open_page) -> None:
    page = open_page("#/overview?range=6h")
    page.wait_for_load_state("networkidle")
    asked: list[str] = []
    page.on("request", lambda request: asked.append(request.url))

    page.locator(".latest a").nth(1).click()

    expect(page.locator("#inspector h2")).to_have_text(re.compile("seam_"))
    expect(page.locator("h1")).to_have_text(OVERVIEW)

    page.go_back()
    expect(page.locator("#inspector")).to_be_hidden()
    assert not [url for url in asked if "/api/overview" in url], "the page itself is not loaded again"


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
    page = open_page("#/overview")
    page.locator(".pages").get_by_role("link", name="Files").click()
    page.locator("#inspector img").wait_for()
    for _ in range(3):
        page.keyboard.press("ArrowDown")
    page.locator(".files a").nth(5).click()

    page.go_back()

    expect(page.locator("h1")).to_have_text(OVERVIEW)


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


def test_figures_and_bars_lead_to_the_files_they_count(open_page) -> None:
    page = open_page("#/overview")
    lane = page.locator(".lane").filter(has_text="Edge detection")
    failed = int(lane.get_by_role("link", name=re.compile(r"^\d+ failed")).inner_text().split()[0])
    lane.get_by_role("link", name=re.compile(r"^\d+ failed")).click()
    expect(page.locator(".files li")).to_have_count(failed)

    page.go_back()
    bar = page.locator(".lane").filter(has_text="Image quality").locator(".can").first
    files = int(re.search(r": (\d+) file", bar.locator("title").text_content())[1])
    bar.click()
    expect(page.locator(".files li")).to_have_count(files)

    page.locator(".chip").click()
    expect(page.locator(".chip")).to_have_count(0)
    expect(page.locator("#processor")).to_have_value("image_quality")


def test_the_time_range_holds_on_every_page(open_page) -> None:
    page = open_page("#/overview")
    page.get_by_role("link", name="6 hours").click()

    page.locator("#sources a").first.click()
    expect(page.locator("h1")).to_have_text("Blob detection")
    expect(page.locator(".head .choice [aria-current]")).to_have_text("6 hours")

    page.locator(".pages").get_by_role("link", name="Metrics").click()
    expect(page.locator(".head .choice [aria-current]")).to_have_text("6 hours")


def test_failures_are_seen_from_every_page(open_page) -> None:
    page = open_page("#/system")

    expect(page.locator("#sources a").nth(1).locator(".failures")).to_have_text(re.compile(r"^\d+$"))
    expect(page.locator("#sources a").first.locator(".failures")).to_have_text("")


@pytest.mark.parametrize(
    ("typed", "group", "leads_to"),
    [
        ("secur", "Pages", "Security"),
        ("min_area", "Settings", "Blob detection"),
        ("blob_count", "Metrics", "Blob count"),
        ("blob count", "Metrics", "Blob count"),
    ],
)
def test_search_leads_everywhere(open_page, typed: str, group: str, leads_to: str) -> None:
    page = open_page("#/overview")
    page.keyboard.press("Control+k")
    page.keyboard.type(typed)
    expect(page.get_by_role("group", name=group).get_by_role("option").first).to_be_visible()

    page.keyboard.press("Enter")

    expect(page.locator("h1")).to_have_text(leads_to)
    expect(page.locator("dialog")).to_have_count(0)


def test_search_finds_a_file_by_a_part_of_its_name(open_page) -> None:
    page = open_page("#/overview")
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


def test_a_phone_shows_every_processor_at_a_glance(open_page) -> None:
    page = open_page("#/overview", width=390)
    page.set_viewport_size({"width": 390, "height": 844})
    dock = page.locator(".dock").bounding_box()

    rows = page.locator(".lane")
    expect(rows).to_have_count(5)
    last = rows.last.bounding_box()

    assert last["y"] + last["height"] <= dock["y"]


def test_the_main_pages_are_at_the_bottom_of_a_phone(open_page) -> None:
    page = open_page("#/overview", width=390)
    dock = page.get_by_role("navigation", name="Main")

    dock.get_by_role("link", name="Files").click()
    expect(page.locator("h1")).to_have_text("Files")
    expect(dock.locator("[aria-current]")).to_have_text("Files")

    dock.get_by_role("button", name="Search").click()
    expect(page.get_by_role("combobox", name="Search")).to_be_focused()


def test_a_phone_shows_the_processor_that_needs_somebody_large_and_first(open_page) -> None:
    page = open_page("#/overview", width=390)
    urgent = page.locator(".lane.is-first")
    expect(urgent).to_contain_text("Edge detection")  # the only one with failures

    assert urgent.locator("img").bounding_box()["width"] == 390
    assert urgent.locator("img").evaluate("(image) => image.currentSrc").endswith("size=medium")  # sharp, not a stamp
    others = page.locator(".lane:not(.is-first)")
    assert urgent.bounding_box()["y"] < min(lane.bounding_box()["y"] for lane in others.all())
    expect(others.first.locator(".course")).to_be_hidden()


@pytest.mark.parametrize("width", [320, 390])
def test_every_word_at_the_bottom_of_a_phone_is_visible(open_page, width: int) -> None:
    page = open_page("#/overview", width=width)

    last = page.locator(".dock > *").last.bounding_box()

    assert last["x"] + last["width"] <= width


def test_files_are_an_album_on_a_phone(open_page) -> None:
    page = open_page("#/files", width=390)
    one, two = (page.locator(".files li").nth(i).bounding_box() for i in (0, 1))

    assert one["y"] == two["y"]
    assert page.locator(".files .thumb").first.bounding_box()["width"] > 160


def test_the_bars_of_a_phone_lead_to_the_processor(open_page) -> None:
    """They are too thin for a finger, so the whole row is one target. The picture and the failures keep their own."""
    page = open_page("#/overview", width=390)
    row = page.locator(".lane").nth(1)

    row.get_by_role("link", name=re.compile(r"^\d+ failed")).click()
    expect(page.locator("h1")).to_have_text("Files")
    page.go_back()

    box = row.locator(".activity").bounding_box()
    page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    expect(page.locator("h1")).to_have_text("Edge detection")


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


def test_the_processors_are_set_in_below_their_page(open_page) -> None:
    page = open_page("#/overview")
    parent = page.locator(".tree > a").first.bounding_box()

    for child in page.locator("#sources a span:first-child").all():
        assert child.bounding_box()["x"] >= parent["x"] + 20
