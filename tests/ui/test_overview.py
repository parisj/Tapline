"""The overview of a facility: what needs somebody first, and every station at its place."""

from __future__ import annotations

import re
import time
from itertools import pairwise

import pytest

pytest.importorskip("playwright")

from playwright.sync_api import Locator, Page, expect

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
        now = time.time()
        body["attention"] = [{**one, "since": now - 30 * 60} for one in troubles]
        body["load"].update({"behind_minutes": None, **load})
        kinds = {key: one["kind"] for one in troubles for key in one["stations"]}
        lines = {station["key"]: station["group"] for station in body["stations"]}
        for station in body["stations"]:
            station.update(state=kinds.get(station["key"], "well"), still=0, reasons=[], newest_failed=[])
        body["episodes"] = [
            {"line": lines[key], "station": key, "kind": one["kind"], "since": now - 30 * 60, "until": None}
            | {"failed": one["failed"], "files": one["files"]}
            for one in troubles
            for key in one["stations"]
        ]
        over = {"line": "paint_shop", "station": "paint_shop_film_2", "kind": "failing", "failed": 3, "files": 9}
        body["episodes"].append({**over, "since": now - 3 * 3600, "until": now - 2 * 3600})

    return lambda page: answer_with(page, "**/api/stations?*", change)


@pytest.fixture
def facility(open_page):
    """Return open(*troubles): the overview of 48 stations of which these need somebody."""

    def open_(*troubles: dict, load: dict | None = None, **options: object) -> Page:
        page = open_page(
            "#/overview", prepare=with_troubles(*troubles, **(load or {})), stations=FACILITY.stations, **options
        )
        page.locator(".facility").wait_for()
        return page

    return open_


def row(page: Page, line: str) -> Locator:
    return page.locator(".line-row").filter(has_text=line)


def test_what_needs_somebody_is_open_right_away(facility) -> None:
    page = facility(STOPPED, FAILING)

    expect(page.locator("h1")).to_have_text("9 of 48 stations need attention")
    expect(row(page, "Welding")).to_have_attribute("aria-current", "true")
    expect(row(page, "Welding")).to_contain_text("All 8 stations: no files")
    expect(row(page, "Packaging")).to_contain_text("Barcode 2: files fail")
    detail = page.locator(".detail")
    expect(detail.locator("h2")).to_have_text("Welding")
    expect(detail.locator(".wrong-now")).to_contain_text("8 stations: no files")
    expect(detail.locator(".wrong-now")).to_contain_text("for 30 min")


def test_the_whole_row_opens_its_line_and_nothing_is_loaded_again(facility) -> None:
    page = facility(STOPPED, FAILING)
    page.wait_for_load_state("networkidle")
    asked: list[str] = []
    page.on("request", lambda request: asked.append(request.url))
    box = row(page, "Packaging").bounding_box()

    page.mouse.click(box["x"] + box["width"] - 6, box["y"] + 6)

    expect(page.locator(".detail h2")).to_have_text("Packaging")
    expect(page.locator(".detail .wrong-now")).to_contain_text("Barcode 2: 6 of 9 files failed")
    assert "line=packaging" in page.url
    assert not [url for url in asked if "/api/stations" in url]
    expect(row(page, "Packaging")).to_be_focused()


def test_rows_have_one_height_and_their_figures_stand_below_each_other(facility) -> None:
    page = facility(STOPPED, FAILING)

    # Measured in one step: the page may be drawn again between two questions.
    heights, bands, edges = page.evaluate(
        """() => {
          const box = (one) => one.getBoundingClientRect();
          const rows = [...document.querySelectorAll(".line-row")];
          return [
            rows.map((row) => box(row).height),
            rows.map((row) => box(row.querySelector(".band-of-time")).height),
            rows.map((row) => [...row.querySelectorAll(".num")].map((cell) => Math.round(box(cell).right)).join()),
          ];
        }"""
    )

    assert len(heights) == 6
    assert [len(set(found)) for found in (heights, bands, edges)] == [1, 1, 1]


def test_the_band_shows_when_something_was_wrong(facility) -> None:
    page = facility(STOPPED)
    band, part = row(page, "Welding").locator(".band-of-time"), row(page, "Welding").locator(".band-of-time i")
    whole, wrong = band.bounding_box(), part.bounding_box()

    assert 0.07 < wrong["width"] / whole["width"] < 0.1, "30 minutes of 6 hours"
    assert abs(wrong["x"] + wrong["width"] - whole["x"] - whole["width"]) < 2, "it lasts until now"


def test_what_happened_is_listed_in_words_the_newest_first(facility) -> None:
    page = facility(STOPPED, FAILING)
    entries = page.locator(".happened a")

    expect(entries).to_have_count(3)
    stopped = entries.filter(has_text="Welding, 8 stations")
    expect(stopped).to_contain_text(re.compile(r"since \d\d:\d\d.*No files.*30 min"))
    expect(entries.last).to_contain_text(
        re.compile(r"\d\d:\d\d to \d\d:\d\d.*Film 2, Paint shop.*3 of 9 files failed.*1 h")
    )

    entries.last.click()

    expect(page.locator("h1")).to_have_text("Film 2")


def test_a_station_of_the_line_leads_to_its_page(facility) -> None:
    page = facility(FAILING)
    page.get_by_role("link", name="Barcode 2: Files fail", exact=True).click()

    expect(page.locator("h1")).to_have_text("Barcode 2")
    expect(page.locator(".wrong-here")).to_contain_text("6 of 9 files failed since")
    page.get_by_role("link", name="All files").click()
    page.wait_for_url("**station=packaging_barcode_2**")
    expect(page.locator(".files li").first).to_be_visible()
    expect(page.locator(".chip")).to_contain_text("Packaging barcode 2")


def test_a_calm_facility_says_so(facility) -> None:
    page = facility()

    expect(page.locator("h1")).to_have_text("All 48 stations are running")
    expect(page.locator(".detail h2")).to_have_text("Incoming goods")


def test_the_machine_that_falls_behind_stands_above_the_lines(facility) -> None:
    page = facility(FAILING, load={"waiting": 420, "behind_minutes": 12.2})

    expect(page.locator(".machine")).to_contain_text("Files come faster than they are finished")
    expect(page.locator(".machine")).to_contain_text("420 are waiting, 12 min of work")


@pytest.mark.parametrize("width", [390, 800, 1100, 1280, 1440, 1920])
def test_the_times_of_the_axis_never_cover_each_other(facility, width: int) -> None:
    page = facility(STOPPED, width=width)

    for hours in ("1 hour", "6 hours", "24 hours"):
        page.get_by_role("link", name=hours, exact=True).click()
        expect(page.locator(".head .choice [aria-current]")).to_have_text(hours)
        page.locator(".line-row").first.wait_for()
        ends, band = page.evaluate(
            """() => [
              [...document.querySelectorAll(".axis-of-time > span")].map((name) => name.getBoundingClientRect())
                .filter(({ width }) => width).map(({ left, right }) => [left, right]).sort((a, b) => a[0] - b[0]),
              document.querySelector(".band-of-time").getBoundingClientRect().width,
            ]"""
        )
        assert all(end + 4 <= begin for (_, end), (begin, _) in pairwise(ends)), hours
        assert band >= 96


@pytest.mark.parametrize("width", [390, 1100, 1280, 1440])
def test_the_times_of_the_axis_have_room_at_every_time_of_the_day(open_page, width: int) -> None:
    """Where a round time stands on the axis changes with the clock, so one look says little."""
    page = open_page("#/system", width=width, stations=FACILITY.stations)
    collisions = []
    for minutes in range(0, 240, 10):

        def later(body: dict, seconds: int = minutes * 60) -> None:
            body["times"] = [time + seconds for time in body["times"]]

        page.unroute_all(behavior="wait")
        answer_with(page, "**/api/stations?*", later)
        page.evaluate("location.hash = '#/system'")
        expect(page.locator("h1")).to_have_text("System")
        page.evaluate("location.hash = '#/overview?range=6h'")
        page.locator(".line-row").first.wait_for()
        ends = page.evaluate(
            """() => [...document.querySelectorAll(".axis-of-time > span")].map((name) => name.getBoundingClientRect())
              .filter(({ width }) => width).map(({ left, right }) => [left, right]).sort((a, b) => a[0] - b[0])"""
        )
        if any(end + 4 > begin for (_, end), (begin, _) in pairwise(ends)):
            collisions.append(minutes)

    assert collisions == []


OUTSIDE = """() => {
  const rows = [...document.querySelectorAll(".line-row, .happened li, .detail > *, .detail a.station")];
  return {
    scrolls: document.documentElement.scrollHeight - innerHeight,
    cut: rows.filter((one) => !one.hidden && one.offsetHeight && one.getBoundingClientRect().bottom > innerHeight)
      .map((one) => one.textContent.slice(0, 30)),
  };
}"""


@pytest.mark.parametrize(
    "size", [(1280, 720), (1366, 650), (1440, 780), (1440, 900), (1920, 929), (1920, 1080), (2560, 1300)]
)
def test_the_overview_fits_on_one_screen_and_nothing_is_cut_off(facility, size: tuple[int, int]) -> None:
    page = facility(STOPPED, FAILING)
    page.set_viewport_size({"width": size[0], "height": size[1]})
    page.wait_for_timeout(200)

    assert page.evaluate(OUTSIDE) == {"scrolls": 0, "cut": []}
    expect(page.locator(".line-row:visible")).to_have_count(6)
    assert page.locator(".happened li:visible").count() >= 2
    expect(page.locator(".detail a.station:visible")).to_have_count(8)


def test_many_lines_scroll_in_their_table_and_not_the_page(open_page) -> None:
    def grow(body: dict) -> None:
        one = body["stations"][0]
        body["stations"] = [{**one, "key": f"s{i}", "group": f"line_{i // 20}"} for i in range(600)]

    page = open_page("#/overview", prepare=lambda page: answer_with(page, "**/api/stations?*", grow))
    page.set_viewport_size({"width": 1440, "height": 900})
    page.wait_for_timeout(200)

    expect(page.locator(".line-row")).to_have_count(30)
    assert page.evaluate(OUTSIDE)["scrolls"] == 0
    table = page.locator(".lines")
    assert table.evaluate("(one) => one.scrollHeight > one.clientHeight")
    page.locator(".line-row").last.scroll_into_view_if_needed()
    expect(page.locator(".lines-names")).to_be_in_viewport()

    page.get_by_role("link", name="All 20 stations").click()

    expect(page.locator("h1")).to_have_text("Connections")
    expect(page.locator(".route")).to_have_count(20)


def test_a_phone_shows_all_lines_and_opens_the_chosen_one_below_its_row(facility) -> None:
    page = facility(STOPPED, width=390)
    page.set_viewport_size({"width": 390, "height": 844})
    expect(page.locator(".detail")).to_be_hidden()
    last, dock = page.locator(".line-row").last.bounding_box(), page.locator(".dock").bounding_box()
    assert last["y"] + last["height"] <= dock["y"]

    row(page, "Press shop").click()
    expect(page.locator(".detail h2")).to_have_text("Press shop")

    chosen, detail, below, station, width = page.evaluate(
        """() => {
          const box = (one) => one.getBoundingClientRect();
          const rows = [...document.querySelectorAll(".line-row")];
          const at = rows.findIndex((row) => row.ariaCurrent);
          const detail = document.querySelector(".detail");
          return [box(rows[at]).top, box(detail).top, box(rows[at + 1]).top,
            box(detail.querySelector("a.station")).height, document.documentElement.scrollWidth];
        }"""
    )

    assert chosen < detail < below
    assert station >= 40
    assert width <= 390


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_every_text_of_a_troubled_facility_is_readable(facility, scheme: str) -> None:
    ratio, text = facility(STOPPED, FAILING, scheme=scheme).evaluate(CONTRAST)

    assert ratio >= 4.5, text


def test_every_page_shows_what_is_wrong_now(facility) -> None:
    page = facility(FAILING)
    page.get_by_role("link", name="Metrics").first.click()
    expect(page.locator("h1")).to_have_text("Metrics")

    expect(page.locator("#sources .failures")).to_have_text(["", "1", "", "", ""])


def test_a_station_is_found_by_its_name(facility) -> None:
    page = facility()
    page.keyboard.press("Control+k")
    page.keyboard.type("gasket 3")
    expect(page.get_by_role("group", name="Stations").get_by_role("option")).to_have_count(1)
    page.keyboard.press("Enter")

    expect(page.locator("h1")).to_have_text("Gasket 3")
