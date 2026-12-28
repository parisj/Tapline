"""The signals: from a metric over the places where it is measured to a single one."""

from __future__ import annotations

import re
import time

import pytest

pytest.importorskip("playwright")

from playwright.sync_api import Page, expect

from tests.ui.test_control import FAILING, OVERLAPS, SILENT, STRANGE, with_causes
from tests.ui.test_dashboard import CONTRAST, answer_with
from tools.demo_facility import FACILITY

LEVEL = "#/signals?metric=vibration_level&processor=vibration"
SINGLE = "#/signals?metric=loudness&folder=geneva_line_3"
ADDRESSES = ["#/signals", LEVEL, f"{LEVEL}&tab=values", f"{LEVEL}&list=1", SINGLE, "#/signals?group=basel"]


@pytest.fixture
def signals(open_page):
    def open_(address: str = "#/signals", **options: object) -> Page:
        return open_page(address, watched=FACILITY.folders, **options)

    return open_


def test_every_signal_is_large_with_its_value_and_leads_to_its_page(signals) -> None:
    page = signals()

    expect(page.locator("a.signal")).to_have_count(11)
    one = page.locator("a.signal").filter(has_text="Vibration level")
    expect(one.locator(".signal-value")).to_have_text(re.compile(r"^2\.\d+mm/s$"))
    assert one.locator(".spark").bounding_box()["height"] > 60
    one.click()

    expect(page.locator("h1")).to_contain_text("Vibration level")
    expect(page.locator("a.place:not(.is-rest)")).not_to_have_count(0)


def test_a_signal_with_a_problem_comes_first_and_says_what_it_is(signals) -> None:
    page = signals(prepare=with_causes(FAILING, STRANGE))
    first, second = page.locator("a.signal").nth(0), page.locator("a.signal").nth(1)

    expect(first).to_contain_text("Errors per 1000Zurich, 4 of 642 % fail")
    expect(second).to_contain_text("LoudnessGeneva, Line 3")
    expect(second.locator(".signal-value")).to_have_text("\N{MINUS SIGN}33.2dB")  # of the place, and not of all of them
    expect(first.locator(".odd-line")).to_have_count(0)  # the value itself is as usual
    expect(second.locator(".odd-line")).to_have_count(1)


def test_typing_narrows_the_signals_and_the_field_keeps_the_focus(signals) -> None:
    page = signals()
    page.wait_for_load_state("networkidle")
    asked: list[str] = []
    page.on("request", lambda request: asked.append(request.url))
    page.get_by_role("searchbox", name="Filter").focus()

    page.keyboard.type("lugano 4", delay=30)

    expect(page.get_by_role("searchbox", name="Filter")).to_be_focused()
    expect(page.locator(".found-places a")).to_have_count(1)
    assert not [url for url in asked if "/api/signals" in url]
    page.locator(".found-places a").click()
    expect(page.locator("h1")).to_have_text("Vibration level Lugano, Machine 4")


def test_a_group_shows_all_its_folders_whatever_is_measured_there(signals) -> None:
    page = signals("#/signals?group=basel")

    expect(page.locator("h1")).to_have_text("Basel")
    expect(page.locator("a.signal")).to_have_count(10)
    expect(page.locator("a.signal").filter(has_text="Camera 1")).to_contain_text("Edge density")
    expect(page.locator("a.signal").filter(has_text="Film 1")).to_contain_text("Mean intensity")


def test_a_signal_shows_its_course_its_places_a_file_and_what_changed(signals) -> None:
    page = signals("#/signals?metric=loudness&processor=sound_level", prepare=with_causes(STRANGE))

    expect(page.locator("h1")).to_have_text("Loudness Geneva, Line 3")
    expect(page.locator(".subject-number")).to_have_text(re.compile("^\N{MINUS SIGN}.*dB$"))
    expect(page.locator(".is-page .plot .course")).to_be_attached()
    expect(page.locator("a.place")).to_have_count(6)
    expect(page.locator("a.place").first).to_have_text(re.compile("^Geneva, Line 3"))
    expect(page.locator(".file-of h3")).to_have_text(re.compile(r"^call_\d+\.wavGeneva, Line 3"))
    expect(page.locator(".file-of .wave-body")).to_be_visible()
    expect(page.locator(".changes h3")).to_have_text(re.compile(r"^Since \d\d:\d\d$"))
    expect(page.locator(".changes")).to_contain_text("Geneva1 of 4")
    expect(page.locator(".changes")).to_contain_text("Lugano0 of 2")


def test_one_place_says_where_it_comes_from_and_opens_its_file(signals) -> None:
    page = signals(SINGLE)

    expect(page.locator(".changes")).to_contain_text("Frominput/geneva/line_3")
    expect(page.locator(".changes")).to_contain_text("ProcessorSound level")
    page.locator(".changes").get_by_role("link", name=re.compile("%$")).click()
    expect(page.locator("h1")).to_have_text("Silence Geneva, Line 3")

    page.locator(".file-of h3 a").click()

    expect(page.locator("#inspector h2")).to_have_text(re.compile(r"^call_\d+\.wav$"))
    expect(page.locator("h1")).to_have_text("Silence Geneva, Line 3")


def test_next_and_previous_go_through_the_places_with_the_same_processor(signals) -> None:
    page = signals(SINGLE, prepare=with_causes(STRANGE))
    page.get_by_role("link", name="Next").click()
    expect(page.locator("h1")).to_have_text("Loudness Geneva, Line 1")

    page.get_by_role("link", name="Previous").click()
    expect(page.locator("h1")).to_have_text("Loudness Geneva, Line 3")
    page.locator(".crumbs").get_by_role("link", name="Loudness").click()

    expect(page.locator("a.place[aria-current]")).to_have_count(0)


def test_pointing_at_a_place_draws_its_line_in_the_chart(signals) -> None:
    page = signals("#/signals?metric=loudness&processor=sound_level", prepare=with_causes(STRANGE))
    expect(page.locator(".is-page .highlight")).to_have_count(0)

    page.locator("a.place").filter(has_text="Lugano, Line 2").hover()
    expect(page.locator(".is-page .highlight")).to_have_count(1)
    expect(page.locator(".is-page .bright")).to_have_text("Line 2")
    name, distance = (page.locator(f".is-page {one}").bounding_box() for one in (".bright", ".distance"))
    limit = page.locator(".is-page .usual").bounding_box()
    assert name["y"] + name["height"] <= limit["y"] + limit["height"] + 2  # above the measure, which begins there
    assert distance["y"] > name["y"]
    page.locator("h1").hover()

    expect(page.locator(".is-page .highlight")).to_have_count(0)


def test_failing_files_have_a_course_and_say_why(signals) -> None:
    page = signals("#/signals?metric=errors_per_1000&processor=log_scan", prepare=with_causes(FAILING))

    expect(page.locator(".subject-number")).to_have_text("42%")
    expect(page.locator(".is-failures")).to_contain_text("Failed files in 6 min")
    expect(page.locator(".is-failures")).to_contain_text("5 files")
    expect(page.locator(".is-page .plot").last.locator(".odd-area")).to_have_count(0)  # the values are as usual
    expect(page.locator(".file-of .reason")).to_have_text("Line 1 is not valid UTF-8")
    expect(page.locator(".file-of .is-wrong")).to_be_visible()
    page.get_by_role("link", name="All files").click()
    expect(page.locator("h1")).to_have_text("Files")


def test_one_of_several_failing_places_has_its_own_share(open_page) -> None:
    page = open_page("#/signals?folder=zurich_host_1", watched=FACILITY.folders)
    place = page.locator(".whole, .subject-statement").first.inner_text()
    page.locator(".crumbs").get_by_role("link", name="Errors per 1000").click()
    expect(page.locator("h1")).to_have_text("Errors per 1000 Zurich, 4 of 6")

    failed = [int(re.search(r"(\d+) of (\d+)", text)[1]) for text in (place, page.locator(".whole").inner_text())]

    assert 0 < failed[0] < failed[1]


def test_both_charts_of_a_failing_signal_have_the_same_axis(open_page) -> None:
    for period in ("1h", "6h", "24h"):
        address = f"#/signals?metric=errors_per_1000&processor=log_scan&range={period}"
        page = open_page(address, watched=FACILITY.folders)
        expect(page.locator(".is-page .plot .rule")).to_have_count(2)

        above, below = page.evaluate(
            """() => [...document.querySelectorAll(".is-page .plot")].map((plot) => [...plot.querySelectorAll("text")]
              .filter((one) => /^(\\d\\d:\\d\\d|now)$/.test(one.textContent))
              .map((one) => `${one.textContent} ${Math.round(one.getBoundingClientRect().left / 4)}`))"""
        )
        assert above == below, period
        page.context.close()


def test_the_charts_of_a_page_are_read_with_the_keyboard(signals) -> None:
    page = signals("#/signals?metric=errors_per_1000&processor=log_scan", prepare=with_causes(FAILING))
    charts = page.locator(".is-page .plot")
    expect(charts).to_have_count(2)

    for chart in charts.all():
        expect(chart).to_have_accessible_name(re.compile("^Chart . of Errors per 1000"))
        chart.focus()
        page.keyboard.press("ArrowLeft")
        expect(chart.locator(".cursor-of-plot line")).to_have_count(1)
    expect(charts.first.locator(".cursor-of-plot line")).to_have_count(0)


def test_files_that_cannot_be_read_are_not_called_none(signals) -> None:
    def refuse(page: Page) -> None:
        page.route("**/api/files?*", lambda route: route.fulfill(status=503, json={"error": "away"}))

    page = signals(SINGLE, prepare=refuse)

    expect(page.locator(".file-of")).to_contain_text("The files are")
    expect(page.locator(".file-of")).not_to_contain_text("No file yet")


def test_a_value_outside_of_its_range_is_not_called_usual(signals) -> None:
    def low(body: dict) -> None:
        for row in body["rows"]:
            row.update(usual=[-20.0, -10.0], values=[-15.0] * 59 + [-30.0])

    def prepare(page: Page) -> None:
        with_causes()(page)
        answer_with(page, "**/api/signals/values?*", low)

    page = signals("#/signals?metric=loudness&folder=geneva_line_1", prepare=prepare)

    expect(page.locator(".subject-statement")).to_have_text(re.compile(r"^10\.0\sdB below usual$"))


@pytest.mark.parametrize("period", ["1h", "6h", "24h"])
@pytest.mark.parametrize("cause", [FAILING, SILENT, STRANGE], ids=["failing", "silent", "strange"])
def test_every_period_has_a_page_on_one_screen(signals, cause: dict, period: str) -> None:
    address = f"#/signals?metric={cause['metric']}&processor={cause['processor']}&range={period}"
    page = signals(address, prepare=with_causes(cause), width=1440)

    expect(page.locator(".signal-tools [aria-current]")).to_have_text(re.compile(f"^{period[:-1]} hour"))
    expect(page.locator(".is-page .rule").first).to_be_attached()
    assert page.evaluate("document.documentElement.scrollHeight - innerHeight") == 0
    assert page.evaluate(OVERLAPS) == []


def test_the_values_put_all_folders_on_one_scale(signals) -> None:
    page = signals(LEVEL)
    page.get_by_role("link", name="Values").click()

    expect(page.locator("a.compared")).to_have_count(10)
    expect(page.locator(".figures")).to_contain_text("95th percentile")
    expect(page.get_by_role("heading", name="Distribution")).to_be_visible()
    page.locator("a.compared").first.click()
    expect(page.locator("h1")).to_have_text(re.compile("Vibration level.*, Machine"))


def test_hundreds_of_places_are_drawn_as_how_many_there_are_and_can_all_be_listed(open_page) -> None:
    rows: list[dict] = []

    def grow(body: dict) -> None:
        if "rows" in body:
            rows.extend(body["rows"][:1])
            body["rows"] = [{**rows[0], "folder": f"s{i}", "value": i % 50, "usual": [0, 49]} for i in range(400)]
            return
        one = next(folder for folder in body["folders"] if folder["processor"] == "blob_detection")
        body["folders"] = [{**one, "key": f"s{i}", "name": f"tray_{i}", "group": f"site_{i % 8}"} for i in range(400)]

    def prepare(page: Page) -> None:
        answer_with(page, re.compile(r"/api/signals(/values)?\?"), grow)

    page = open_page("#/signals?metric=blob_count&processor=blob_detection", prepare=prepare)
    expect(page.locator(".places-of h3")).to_contain_text("400 places")
    shown = page.locator("a.place:not(.is-rest)").count()
    assert shown < 20
    expect(page.locator("a.is-rest .place-name")).to_have_text(f"{400 - shown} more")
    expect(page.locator("a.is-rest .crowd-bar, a.is-rest .crowd-mark")).not_to_have_count(0)
    expect(page.locator(".is-page .other")).to_have_count(0)  # so many lines would hide each other
    expect(page.locator(".is-page .others-band")).to_have_count(1)

    page.locator("a.is-rest").click()

    expect(page.locator("a.signal")).to_have_count(200)
    page.get_by_role("link", name="200 more").click()
    expect(page.locator("a.signal")).to_have_count(400)
    page.get_by_role("searchbox", name="Filter").fill("tray 399")
    expect(page.locator("a.signal")).to_have_count(1)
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
    expect(page.locator("a.signal .signal-name")).to_have_text(["Blob count 1.0.0", "Blob count 2.0.0"])

    page.locator("a.signal").last.click()

    page.wait_for_url("**version=2.0.0*")


def test_trouble_of_one_version_is_not_that_of_the_other(open_page) -> None:
    def split(body: dict) -> None:
        one = next(signal for signal in body["signals"] if signal["metric"] == "loudness")
        body["signals"] = [{**one, "version": version, "wrong": 0} for version in ("1.0.0", "2.0.0")]
        body["signals"][1]["wrong"] = 1
        for folder in body["folders"]:
            folder["version"] = "2.0.0" if folder["key"] == "geneva_line_3" else "1.0.0"
        name = {"metric": "loudness", "processor": "sound_level", "version": "2.0.0"}
        body["attention"] = [{**STRANGE, "since": time.time() - 1800, "signals": [name]}]

    def of_two(body: dict) -> None:
        for row in body["rows"]:
            row["version"] = "2.0.0" if row["folder"] == "geneva_line_3" else "1.0.0"

    def prepare(page: Page) -> None:
        answer_with(page, "**/api/signals?*", split)
        answer_with(page, "**/api/signals/values?*", of_two)

    page = open_page("#/signals", prepare=prepare, watched=FACILITY.folders)

    expect(page.locator("a.signal").nth(0)).to_contain_text("2.0.0Geneva, Line 3")
    expect(page.locator("a.signal").nth(1).locator(".odd-line")).to_have_count(0)
    page.goto(page.url.split("#")[0] + "#/control")
    page.locator(".subject").first.click()
    expect(page.locator("h1")).to_have_text("Loudness Geneva, Line 3")


def test_a_phone_goes_down_and_back_again(signals) -> None:
    page = signals("#/signals", width=390)
    page.locator("a.signal").filter(has_text="Loudness").click()
    expect(page.locator("h1")).to_contain_text("Loudness")
    page.locator("a.place").filter(has_text="Line 4").click()
    expect(page.locator("h1")).to_have_text("Loudness Geneva, Line 4")

    page.locator(".crumbs a:visible").click()
    expect(page.locator("h1")).not_to_contain_text("Line 4")
    expect(page.locator("h1")).to_contain_text("Loudness")
    page.locator(".crumbs a:visible").click()
    expect(page.locator("h1")).to_have_text("Signals")


@pytest.mark.parametrize("old", ["#/metrics?metric=loudness&processor=sound_level", "#/connections", "#/overview"])
def test_former_addresses_lead_to_the_same_thing(signals, old: str) -> None:
    page = signals(old)

    expect(page.locator("a.signal, a.place").first).to_be_visible()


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
