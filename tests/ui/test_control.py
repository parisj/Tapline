"""The control center: what is wrong with its evidence first, then every signal, on one screen."""

from __future__ import annotations

import re
import time
from itertools import pairwise

import pytest

pytest.importorskip("playwright")

from playwright.sync_api import Page, expect

from tests.ui.test_dashboard import CONTRAST, answer_with
from tools.demo_facility import FACILITY

SIZES = [(1280, 720), (1366, 650), (1440, 810), (1920, 929), (2560, 1300)]
HOSTS = ["zurich_host_1", "zurich_host_2", "zurich_host_3", "zurich_host_5"]


def cause(kind: str, folders: list[str], **more: object) -> dict:
    known = {"failed": 0, "files": 0, "scope": "folder", "name": None, "reason": None, "file": None, "metric": None}
    course = {"value": None, "usual": [1.0, 3.0], "values": [2.0] * 40 + [None] * 20}
    return {**known, **course, "kind": kind, "folders": folders, **more}


FAILING = cause(
    "failing",
    HOSTS,
    scope="kin",
    processor="log_scan",
    metric="errors_per_1000",
    failed=21,
    files=50,
    reason="Line 1 is not valid UTF-8",
)
SILENT = cause("silent", ["lugano_machine_1"], processor="vibration", metric="vibration_level")
STRANGE = cause(
    "drifting", ["geneva_line_3"], processor="sound_level", metric="loudness", value=-33.21, usual=[-25.6, -20.9]
)


def with_causes(*causes: dict, **load: object):
    def change(body: dict) -> None:
        since = time.time() - 1800  # from when it is asked: the tests may run for minutes
        states = {key: (one["kind"], one["metric"], since) for one in causes for key in one["folders"]}
        owners = {folder["key"]: folder["processor"] for folder in body["folders"]}
        for folder in body["folders"]:
            folder["state"], folder["metric"], folder["since"] = states.get(folder["key"], ("well", None, None))
        for signal in body["signals"]:
            own = [
                key
                for one in causes
                for key in one["folders"]
                if owners[key] == signal["processor"]
                and (one["kind"] != "drifting" or one["metric"] == signal["metric"])
            ]
            signal.update(wrong=len(own), since=since if own else None)
        body["attention"] = [{**one, "since": since} for one in causes]
        body["load"].update({"behind_minutes": None, **load})

    return lambda page: answer_with(page, "**/api/signals?*", change)


@pytest.fixture
def center(open_page):
    """Return open(*causes): the control center over 48 folders."""

    def open_(*causes: dict, address: str = "#/control", load: dict | None = None, **options: object) -> Page:
        page = open_page(address, prepare=with_causes(*causes, **(load or {})), watched=FACILITY.folders, **options)
        page.locator(".signal-row").first.wait_for()
        return page

    return open_


def test_every_cause_is_a_card_with_its_figure_and_leads_to_where_it_is(center) -> None:
    page = center(FAILING, SILENT, STRANGE)
    cards = page.locator(".card")

    expect(cards).to_have_count(3)
    expect(cards.nth(0)).to_contain_text(
        re.compile("42 % files failed.*Errors per 1000.*Zurich, 4 of 6.*Line 1 is not")
    )
    expect(cards.nth(1)).to_contain_text(re.compile("30 min since the last file.*Vibration level.*Lugano, Machine 1"))
    expect(cards.nth(2)).to_contain_text("\N{MINUS SIGN}33.2 dB usually \N{MINUS SIGN}25.6 to \N{MINUS SIGN}20.9")

    cards.nth(2).click()
    expect(page.locator("h1")).to_have_text("Loudness, Line 3")
    page.go_back()
    cards.nth(0).click()
    expect(page.locator("h1")).to_have_text("Errors per 1000, Zurich")
    expect(page.locator("a.signal-row")).to_have_count(6)


def test_a_failure_is_shown_by_the_file_with_the_place_marked(center) -> None:
    page = center()  # the demo has a failing group of its own
    failed = page.evaluate("fetch('/api/files?state=failed&processor=log_scan&limit=1').then((one) => one.json())")
    page = center({**FAILING, "file": failed["files"][0]})

    expect(page.locator(".card .drawing .wrong")).to_be_visible()


def test_only_what_is_wrong_has_its_colour(center) -> None:
    page = center(FAILING, STRANGE, scheme="dark")

    lit = page.evaluate(
        """() => [...document.querySelectorAll("body *")].filter((one) => one.checkVisibility()
             && [...one.childNodes].some((child) => child.nodeType === 3 && child.data.trim())
             && getComputedStyle(one).color === "rgb(229, 115, 138)").map((one) => one.textContent)"""
    )

    assert lit == ["42 %", "\N{MINUS SIGN}33.2 dB", "4 of 8", "1 of 6"]


def test_causes_without_room_for_a_card_stand_on_one_line(center) -> None:
    more = [cause("silent", [f"bern_machine_{i}"], processor="vibration", metric="vibration_level") for i in (1, 2, 3)]
    page = center(FAILING, STRANGE, SILENT, *more)

    expect(page.locator(".card")).to_have_count(3)
    expect(page.locator(".other-causes a")).to_have_count(3)
    page.locator(".other-causes a").last.click()
    expect(page.locator("h1")).to_have_text("Vibration level, Machine 3")


def test_signals_with_a_problem_come_first_and_lead_to_their_folders(center) -> None:
    page = center(STRANGE)
    rows = page.locator("a.signal-row")

    expect(rows.first).to_contain_text("Loudness")
    expect(rows.first).to_contain_text("1 of 6")
    expect(rows.first.locator(".curve .since")).to_be_attached()
    expect(rows.nth(1).locator(".curve .wrong, .curve .since")).to_have_count(0)
    rows.first.click()

    expect(page.locator("h1")).to_have_text("Loudness")
    expect(page.locator("a.signal-row")).to_have_count(6)


def test_while_all_is_well_the_newest_files_are_shown(center) -> None:
    page = center()

    expect(page.locator(".card")).to_have_count(3)
    expect(page.locator(".card").first).to_contain_text(re.compile(r"\d.*Edge density.*Camera"))
    expect(page.locator(".hot")).to_have_count(0)
    expect(page.locator("#wrong")).to_have_text("")


def test_the_navigation_counts_what_is_wrong_and_shows_those_signals(center) -> None:
    page = center(FAILING, STRANGE)

    expect(page.locator("#wrong")).to_have_text("5")
    expect(page.locator("#tree a")).to_have_text([re.compile("Errors per 1000.*4"), re.compile("Loudness.*1")])
    page.locator("#tree a").last.click()
    expect(page.locator("h1")).to_have_text("Loudness")
    expect(page.locator("#tree [aria-current]")).to_contain_text("Loudness")


def test_the_machine_that_falls_behind_stands_above_everything(center) -> None:
    page = center(FAILING, load={"waiting": 420, "behind_minutes": 12.2})

    expect(page.locator(".machine")).to_have_text("12 min behindAll files420 files waiting")

    page = center(FAILING, load={"waiting": 5000, "is_stuck": True})
    expect(page.locator(".machine")).to_have_text("Nothing finishedAll files5,000 files waiting for 10 min")


@pytest.mark.parametrize("size", SIZES)
def test_it_fits_on_one_screen_and_nothing_is_cut_off(center, size: tuple[int, int]) -> None:
    page = center(FAILING, SILENT, STRANGE)
    page.set_viewport_size({"width": size[0], "height": size[1]})
    page.wait_for_timeout(200)

    assert page.evaluate("document.documentElement.scrollHeight - innerHeight") == 0
    rows = page.locator("a.signal-row:visible").count()
    assert rows >= 3
    if rows < 11:
        expect(page.locator(".more-signals")).to_have_text(f"{11 - rows} more")


def test_two_thousand_folders_stay_one_screen(open_page) -> None:
    def grow(body: dict) -> None:
        signal, folder = body["signals"][0], body["folders"][0]
        body["signals"] = [{**signal, "metric": f"metric_{i}", "processor": f"check_{i}"} for i in range(30)]
        body["folders"] = [
            {**folder, "key": f"s{i}", "group": f"site_{i % 20}", "processor": f"check_{i % 30}"} for i in range(2000)
        ]
        body["attention"] = []

    page = open_page("#/control", prepare=lambda page: answer_with(page, "**/api/signals?*", grow))

    expect(page.locator("a.signal-row")).to_have_count(30)
    expect(page.locator(".more-signals")).to_have_text(re.compile(r"^\d+ more$"))
    assert page.evaluate("document.documentElement.scrollHeight - innerHeight") == 0
    expect(page.locator("#tree a")).to_have_count(0)  # so many are only named while something is wrong


def test_a_phone_shows_the_first_cause_as_wide_as_it_is(center) -> None:
    page = center(FAILING, SILENT, width=390)
    first, second = page.locator(".card").nth(0), page.locator(".card").nth(1)

    assert first.locator(".evidence").bounding_box()["width"] == 390
    assert second.bounding_box()["height"] < 120
    expect(page.locator("a.signal-row:visible")).to_have_count(8)
    expect(page.locator(".more-signals")).to_have_text("3 more")
    page.get_by_role("navigation", name="Main").get_by_role("link", name="Signals").click()
    expect(page.locator("h1")).to_have_text("Signals")


@pytest.mark.parametrize("width", [390, 800, 1100, 1280, 1920])
def test_the_times_of_the_axis_have_room_at_every_time_of_the_day(open_page, width: int) -> None:
    """Where a round time stands on the axis changes with the clock, so one look says little."""
    page = open_page("#/system", width=width)
    collisions = []
    for minutes in range(0, 240, 20):

        def later(body: dict, seconds: int = minutes * 60) -> None:
            body["times"] = [at + seconds for at in body["times"]]

        page.unroute_all(behavior="wait")
        answer_with(page, "**/api/signals?*", later)
        page.evaluate("location.hash = '#/system'")
        expect(page.locator("h1")).to_have_text("System")
        page.evaluate("location.hash = '#/control?range=6h'")
        page.locator(".signal-row").first.wait_for()
        ends = page.evaluate(
            """() => [...document.querySelectorAll(".axis-of-time > span")].map((name) => name.getBoundingClientRect())
              .filter(({ width }) => width).map(({ left, right }) => [left, right]).sort((a, b) => a[0] - b[0])"""
        )
        if any(end + 4 > begin for (_, end), (begin, _) in pairwise(ends)):
            collisions.append(minutes)

    assert collisions == []


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_every_text_is_readable(center, scheme: str) -> None:
    ratio, text = center(FAILING, SILENT, STRANGE, scheme=scheme).evaluate(CONTRAST)

    assert ratio >= 4.5, text


@pytest.mark.parametrize("width", [320, 390, 900, 1100])
def test_nothing_sticks_out(center, width: int) -> None:
    page = center(FAILING, SILENT, STRANGE, width=width)

    assert page.evaluate("document.documentElement.scrollWidth") <= width
