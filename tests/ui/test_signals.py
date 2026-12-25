"""The signals: from a metric over the places where it is measured to a single one."""

from __future__ import annotations

import re

import pytest

pytest.importorskip("playwright")

from playwright.sync_api import Page, expect

from tests.ui.test_control import FAILING, STRANGE, with_causes
from tests.ui.test_dashboard import CONTRAST, answer_with
from tools.demo_facility import FACILITY

LEVEL = "#/signals?metric=vibration_level&processor=vibration"
SINGLE = "#/signals?metric=loudness&folder=geneva_line_3"
ADDRESSES = ["#/signals", LEVEL, f"{LEVEL}&tab=values", SINGLE, "#/signals?group=basel"]


@pytest.fixture
def signals(open_page):
    def open_(address: str = "#/signals", **options: object) -> Page:
        return open_page(address, watched=FACILITY.folders, **options)

    return open_


def test_every_metric_has_a_row_with_its_value_and_what_is_usual(signals) -> None:
    page = signals()

    expect(page.locator("a.signal-row")).to_have_count(11)
    row = page.locator("a.signal-row").filter(has_text="Vibration level")
    expect(row.locator(".num").first).to_have_text(re.compile(r"^2\.\d+ mm/s$"))
    row.click()

    expect(page.locator("h1")).to_have_text("Vibration level")
    expect(page.locator("a.signal-row")).to_have_count(10)
    expect(page.locator("a.signal-row").filter(has_text="Machine 5")).to_have_count(2)  # in Bern and in Lugano


def test_typing_narrows_the_rows_and_the_field_keeps_the_focus(signals) -> None:
    page = signals()
    page.wait_for_load_state("networkidle")
    asked: list[str] = []
    page.on("request", lambda request: asked.append(request.url))
    page.get_by_role("searchbox", name="Filter").focus()

    page.keyboard.type("lugano 4", delay=30)

    expect(page.get_by_role("searchbox", name="Filter")).to_be_focused()
    expect(page.locator(".places a")).to_have_count(1)
    assert not [url for url in asked if "/api/signals" in url]
    page.locator(".places a").click()
    expect(page.locator("h1")).to_have_text("Vibration level, Machine 4")


def test_a_group_shows_all_its_folders_whatever_is_measured_there(signals) -> None:
    page = signals("#/signals?group=basel")

    expect(page.locator("h1")).to_have_text("Basel")
    expect(page.locator("a.signal-row")).to_have_count(10)
    expect(page.locator("a.signal-row").filter(has_text="Camera 1")).to_contain_text("Edge density")
    expect(page.locator("a.signal-row").filter(has_text="Film 1")).to_contain_text("Mean intensity")


def test_one_signal_shows_its_course_its_newest_file_and_where_it_comes_from(signals) -> None:
    page = signals(SINGLE)

    expect(page.locator(".single-figure")).to_contain_text("dB")
    expect(page.locator(".single-course .curve")).to_be_visible()
    expect(page.locator(".single-files .drawing.sound")).to_be_visible()
    expect(page.locator(".origin")).to_have_text("input/geneva/line_3 \N{RIGHTWARDS ARROW} Sound level")
    page.get_by_role("navigation", name="Metrics").get_by_role("link", name="Silence").click()
    expect(page.locator("h1")).to_have_text("Silence, Line 3")

    page.locator(".short-files a").nth(1).click()

    expect(page.locator("#inspector h2")).to_have_text(re.compile(r"^call_\d+\.wav$"))
    expect(page.locator("h1")).to_have_text("Silence, Line 3")


def test_next_and_previous_go_through_the_folders_with_the_same_processor(signals) -> None:
    page = signals(SINGLE, prepare=with_causes(STRANGE))
    page.get_by_role("link", name="Next").click()
    expect(page.locator("h1")).to_have_text("Loudness, Line 1")

    page.get_by_role("link", name="Previous").click()
    expect(page.locator("h1")).to_have_text("Loudness, Line 3")
    page.get_by_role("link", name="Geneva").click()

    expect(page.locator("h1")).to_have_text("Geneva")


def test_the_course_is_read_at_its_side_and_nothing_covers_it(signals) -> None:
    page = signals(SINGLE)
    course = page.locator(".single-course .curve")
    box = course.bounding_box()

    page.mouse.move(box["x"] + box["width"] * 0.9, box["y"] + 20)

    reading = page.locator(".single-reading")
    expect(reading).to_have_text(re.compile(r"^\d\d:\d\d .\d+\.\d dB$"))
    assert reading.bounding_box()["y"] + reading.bounding_box()["height"] <= box["y"]


def test_failing_files_say_why_at_the_folder(signals) -> None:
    page = signals("#/signals?folder=zurich_host_1", prepare=with_causes(FAILING))

    expect(page.locator(".single-figure")).to_contain_text("42 % files failed")
    expect(page.locator(".single-why")).to_have_text("Line 1 is not valid UTF-8")
    expect(page.locator(".single-files .drawing .wrong")).to_be_visible()
    expect(page.locator(".short-files .hot").first).to_have_text("Failed")
    page.get_by_role("link", name="All files").click()
    expect(page.locator(".chip")).to_contain_text("Zurich host 1")


def test_the_values_put_all_folders_on_one_scale(signals) -> None:
    page = signals(LEVEL)
    page.get_by_role("link", name="Values").click()

    expect(page.locator("a.compared")).to_have_count(10)
    expect(page.locator(".figures")).to_contain_text("95th percentile")
    expect(page.get_by_role("heading", name="Distribution")).to_be_visible()
    page.locator("a.compared").first.click()
    expect(page.locator("h1")).to_have_text(re.compile("Vibration level, Machine"))


def test_hundreds_of_folders_are_shown_by_their_groups_first(open_page) -> None:
    rows: list[dict] = []

    def grow(body: dict) -> None:
        if "rows" in body:
            rows.extend(body["rows"][:1])
            body["rows"] = [{**rows[0], "folder": f"s{i}"} for i in range(400)]
            return
        one = next(folder for folder in body["folders"] if folder["processor"] == "blob_detection")
        body["folders"] = [{**one, "key": f"s{i}", "name": f"tray_{i}", "group": f"site_{i % 8}"} for i in range(400)]
        body["folders"][0].update(group=None, name="alone")

    def prepare(page: Page) -> None:
        answer_with(page, re.compile(r"/api/signals(/values)?\?"), grow)

    page = open_page("#/signals?metric=blob_count&processor=blob_detection", prepare=prepare)
    expect(page.locator("a.signal-row")).to_have_count(9)
    expect(page.locator("a.signal-row").first).to_have_attribute("href", re.compile("folder=s0$"))  # it has no group
    expect(page.locator("a.signal-row").nth(1)).to_contain_text("50")

    page.locator("a.signal-row").nth(1).click()

    expect(page.locator("h1")).to_have_text("Blob count, Site 1")
    expect(page.locator("a.signal-row")).to_have_count(200)  # the made-up answer ignores the group
    page.get_by_role("link", name="200 more").click()
    expect(page.locator("a.signal-row")).to_have_count(400)
    assert page.evaluate("document.documentElement.scrollWidth") <= 1280


def test_what_cannot_be_read_is_not_called_unmeasured(open_page) -> None:
    def forget(body: dict) -> None:
        body.update(complete=False)
        body.update({"rows": []} if "rows" in body else {"signals": []})

    def prepare(page: Page) -> None:
        answer_with(page, re.compile(r"/api/signals(/values)?\?"), forget)

    for address in ("#/control", "#/signals", "#/signals?folder=blob_detection", "#/signals?metric=blob_count"):
        page = open_page(address, prepare=prepare)
        expect(page.locator("main").get_by_text("What was measured is unknown")).to_be_visible()
        expect(page.get_by_text("measured yet")).to_have_count(0)


def test_two_versions_of_a_processor_are_two_signals(open_page) -> None:
    def split(body: dict) -> None:
        one = next(signal for signal in body["signals"] if signal["metric"] == "blob_count")
        body["signals"] = [{**one, "version": version} for version in ("1.0.0", "2.0.0")]

    page = open_page("#/signals", prepare=lambda page: answer_with(page, "**/api/signals?*", split))
    expect(page.locator("a.signal-row .signal-name")).to_have_text(
        ["Blob countBlob detection 1.0.0", "Blob countBlob detection 2.0.0"]
    )

    page.locator("a.signal-row").last.click()

    page.wait_for_url("**version=2.0.0*")
    expect(page.locator("#tree [aria-current]")).to_have_count(1)


def test_a_phone_goes_down_and_back_again(signals) -> None:
    page = signals("#/signals", width=390)
    page.locator("a.signal-row").filter(has_text="Loudness").click()
    expect(page.locator("h1")).to_have_text("Loudness")
    page.locator("a.signal-row").filter(has_text="Line 4").click()
    expect(page.locator("h1")).to_have_text("Loudness, Line 4")

    page.locator(".crumbs a:visible").click()
    expect(page.locator("h1")).to_have_text("Geneva")
    page.locator(".crumbs a:visible").click()
    expect(page.locator("h1")).to_have_text("Signals")


@pytest.mark.parametrize("old", ["#/metrics?metric=loudness&processor=sound_level", "#/connections", "#/overview"])
def test_former_addresses_lead_to_the_same_thing(signals, old: str) -> None:
    page = signals(old)

    expect(page.locator("a.signal-row").first).to_be_visible()


@pytest.mark.parametrize("width", [320, 390, 1100, 1280])
@pytest.mark.parametrize("address", ADDRESSES)
def test_nothing_sticks_out(signals, address: str, width: int) -> None:
    page = signals(address, width=width)

    assert page.evaluate("document.documentElement.scrollWidth") <= width


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("address", ADDRESSES)
def test_every_text_is_readable(signals, address: str, scheme: str) -> None:
    ratio, text = signals(address, scheme=scheme).evaluate(CONTRAST)

    assert ratio >= 4.5, text
