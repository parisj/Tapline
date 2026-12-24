"""The overview of a facility: what needs somebody first, and every station at its place."""

from __future__ import annotations

import re
import time

import pytest

pytest.importorskip("playwright")

from playwright.sync_api import Page, expect

from tests.ui.test_dashboard import CONTRAST, answer_with
from tools.demo_facility import FACILITY

LINE = [station for station in FACILITY.stations if station.group == "welding"]


def trouble(kind: str, stations: list[str], **more: object) -> dict:
    nothing = {"failed": 0, "files": 0, "scope": "station", "name": None, "group": None, "reason": None, "file": None}
    return {**nothing, "kind": kind, "stations": stations, **more}


STOPPED = trouble("silent", [station.key for station in LINE], scope="group", name="welding")
FAILING = trouble(
    "failing",
    ["packaging_barcode_2"],
    name="barcode_2",
    group="packaging",
    failed=6,
    files=9,
    reason="There is no label in the picture",
)


def with_troubles(*troubles: dict, **load: object):
    def change(body: dict) -> None:
        body["attention"] = [{**one, "since": time.time() - 30 * 60} for one in troubles]
        body["load"].update({"behind_minutes": None, **load})
        kinds = {key: one["kind"] for one in troubles for key in one["stations"]}
        for station in body["stations"]:
            station["state"] = kinds.get(station["key"], "well")

    return lambda page: answer_with(page, "**/api/stations?*", change)


@pytest.fixture
def facility(open_page):
    """Return open(*troubles): the overview of 48 stations of which these need somebody."""

    def open_(*troubles: dict, load: dict | None = None, **options: object) -> Page:
        page = open_page(
            "#/overview", prepare=with_troubles(*troubles, **(load or {})), stations=FACILITY.stations, **options
        )
        page.locator(".station").first.wait_for()
        return page

    return open_


def test_what_needs_somebody_is_said_first_with_place_time_and_reason(facility) -> None:
    page = facility(STOPPED, FAILING)

    expect(page.locator("h1")).to_have_text("9 of 48 stations need attention")
    stopped, failing = page.locator(".problem").all()
    for text in ("Welding", "8 stations", "No files", "30 min"):
        expect(stopped).to_contain_text(text)
    for text in ("Barcode 2", "Packaging", "6 of 9 files failed", "There is no label in the picture"):
        expect(failing).to_contain_text(text)

    failing.click()

    expect(page.locator("h1")).to_have_text("Barcode 2")
    expect(page.locator(".wrong-here")).to_contain_text("6 of 9 files failed since")


def test_a_calm_facility_says_so(facility) -> None:
    page = facility()

    expect(page.locator("h1")).to_have_text("All 48 stations are running")
    expect(page.locator(".attention")).to_have_count(0)


def test_many_problems_do_not_push_the_stations_away(facility) -> None:
    page = facility(*[{**FAILING, "stations": [station.key], "name": station.name} for station in LINE])

    expect(page.locator("h1")).to_have_text("8 of 48 stations need attention")
    assert page.locator(".problem:visible").count() == 3
    page.get_by_text("5 more").click()
    assert page.locator(".problem:visible").count() == 8


def test_the_machine_that_falls_behind_is_a_problem_too(facility) -> None:
    page = facility(FAILING, load={"waiting": 420, "behind_minutes": 12.2})

    expect(page.locator(".problem").first).to_contain_text("Files come faster than they are finished")
    expect(page.locator(".problem").first).to_contain_text("420 are waiting, 12 min of work")


def test_every_station_fits_on_one_screen_and_leads_to_its_page(facility) -> None:
    page = facility(STOPPED, FAILING)
    page.set_viewport_size({"width": 1440, "height": 900})

    expect(page.locator(".station")).to_have_count(48)
    expect(page.locator(".plant h2")).to_have_count(6)
    last = page.locator(".station").last.bounding_box()
    assert last["y"] + last["height"] <= 900
    expect(page.locator(".station[data-state=silent]")).to_have_count(8)
    expect(page.locator(".plant").filter(has_text="Welding")).to_contain_text("All 8 with a problem")
    expect(page.locator(".plant").filter(has_text="Packaging")).to_contain_text("1 of 8 with a problem")

    page.get_by_role("link", name="Washers 1: Running").click()

    expect(page.locator("h1")).to_have_text("Washers 1")
    page.get_by_role("link", name="All files").click()
    page.wait_for_url("**station=incoming_goods_washers_1**")
    expect(page.locator(".files li").first).to_be_visible()
    expect(page.locator(".chip")).to_contain_text("Incoming goods washers 1")


def test_a_station_can_be_hit_with_a_finger_on_a_phone(facility) -> None:
    page = facility(STOPPED, width=390)
    tiles = [tile.bounding_box() for tile in page.locator(".plant").first.locator(".station").all()]

    assert len({tile["y"] for tile in tiles}) == 1
    assert min(tile["width"] for tile in tiles) > 32
    assert min(tile["height"] for tile in tiles) >= 32
    assert page.evaluate("document.documentElement.scrollWidth") <= 390


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_every_text_of_a_troubled_facility_is_readable(facility, scheme: str) -> None:
    ratio, text = facility(STOPPED, FAILING, scheme=scheme).evaluate(CONTRAST)

    assert ratio >= 4.5, text


def test_every_page_shows_what_is_wrong_now(facility) -> None:
    page = facility(FAILING)
    page.get_by_role("link", name="Metrics").first.click()
    expect(page.locator("h1")).to_have_text("Metrics")

    expect(page.locator("#sources .failures")).to_have_text(["", "1", "", "", ""])


def test_the_chart_marks_when_each_problem_began(facility) -> None:
    page = facility(STOPPED, FAILING)
    marks = page.locator(".mark")

    expect(marks).to_have_text(["Welding", "Barcode 2"])
    chart = page.locator(".pulse-chart").bounding_box()
    middle = marks.first.bounding_box()["x"] - chart["x"]
    assert 0.45 < middle / chart["width"] < 0.55, "it began in the middle of the hour"
    first, second = (mark.locator("span").bounding_box() for mark in marks.all())
    assert second["y"] >= first["y"] + first["height"], "names do not cover each other"


def test_a_moment_of_the_chart_is_read_above_it(facility) -> None:
    page = facility()
    name = page.locator(".pulse dt").first
    expect(name).to_have_text("Files per minute")

    page.locator(".pulse-chart").hover(position={"x": 60, "y": 60})

    expect(name).to_have_text(re.compile(r"^Files per minute, \d\d:\d\d$"))


def test_every_line_shows_what_it_saw_last(facility) -> None:
    page = facility()

    expect(page.locator(".plant .line-picture img")).to_have_count(6)


def test_a_station_is_found_by_its_name(facility) -> None:
    page = facility()
    page.keyboard.press("Control+k")
    page.keyboard.type("gasket 3")
    expect(page.get_by_role("group", name="Stations").get_by_role("option")).to_have_count(1)
    page.keyboard.press("Enter")

    expect(page.locator("h1")).to_have_text("Gasket 3")
