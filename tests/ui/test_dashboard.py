"""The dashboard in a real browser, with made-up data."""

from __future__ import annotations

import hashlib
import re
import time

import pytest

pytest.importorskip("playwright")

from playwright.sync_api import Locator, Page, expect

BLOB_COUNT = "#/metrics?metric=blob_count&processor=blob_detection&version=1.0.0"
UNKNOWN = "\N{EN DASH}"
FILE = f"#/files?file={hashlib.sha256(b'demo 0').hexdigest()}"
BLOB = "#/processors?processor=blob_detection"
PAGES = [
    "#/overview",
    "#/files",
    FILE,
    "#/metrics",
    BLOB_COUNT,
    "#/processors",
    "#/processors?add=1",
    BLOB,
    f"{BLOB}&tab=settings",
    "#/pipeline",
    "#/system",
    "#/account",
]


def test_unreachable_services_show_unknown_figures(open_page) -> None:
    page = open_page("#/overview", state="down")

    expect(page.locator("h1")).to_have_text("3 problems")
    expect(page.locator(".machine strong")).to_have_text(["Kafka", "Storage", "Prometheus"])
    expect(page.locator(".facility")).to_have_count(0)  # not empty, which would look as if all was well
    expect(page.locator(".figures")).to_have_count(0)
    page = open_page("#/processors", state="down")
    expect(page.locator(".lane .reading")).to_have_text([UNKNOWN] * 5)
    expect(page.locator(".lanes .amounts strong")).to_have_text([UNKNOWN] * 5)
    expect(page.locator(".lanes .activity")).to_have_count(0)
    expect(page.locator(".lane .latest")).to_have_text(["Unknown"] * 5)
    expect(page.get_by_text("Prometheus does not answer")).to_be_visible()
    expect(page.locator("#health")).to_have_text("3 services are down")


def test_no_page_shows_a_figure_it_cannot_know(open_page) -> None:
    numbers = open_page("#/processors", state="down").locator(".amounts strong").all_inner_texts()
    assert numbers
    assert set(numbers) == {UNKNOWN}
    expect(open_page("#/metrics", state="down").locator(".notice")).to_contain_text("storage does not answer")
    system = open_page("#/system", state="down")
    expect(system.get_by_text("The buckets are unknown: the storage does not answer.")).to_be_visible()
    expect(system.locator("td .state.unknown")).to_have_text("Unknown")


def test_metric_without_numbers_shows_no_statistics(open_page) -> None:
    page = open_page("#/metrics")
    panel = page.locator(".panel").filter(has_text="Centroid")
    expect(panel.locator("dt")).to_have_text(["Centre", "Spread"])
    expect(panel.locator(".dot").first).to_be_visible()

    panel.get_by_role("link", name="Centroid").click()

    expect(page.locator("h1")).to_have_text("Centroid")
    expect(page.locator(".figures dt")).to_have_text(["Values"])


def test_a_panel_shows_what_fits_to_the_kind_of_metric(open_page) -> None:
    page = open_page("#/metrics")

    def panel(name: str) -> Locator:
        return page.get_by_role("region", name=re.compile(f"^{name} of "))

    expect(panel("Blob count").locator("dt")).to_have_text(["Latest", "Mean", "Lowest", "Highest"])
    expect(panel("Blob count")).to_contain_text("Blob detection")
    expect(panel("Blob count").locator(".band")).to_be_visible()
    expect(panel("In focus").locator("dd").first).to_contain_text("%")
    expect(panel("In focus").locator(".band")).to_have_count(0)
    assert {*panel("Shape").locator("dt").all_inner_texts()} <= {"Round", "Oval", "Open"}
    expect(panel("Shape")).to_contain_text(re.compile(r"\d+(\.\d)? %"))


def test_the_course_of_a_metric_can_be_read_with_the_keyboard(open_page) -> None:
    def end_with_a_pause(body: dict) -> None:
        known = {"min": 5.0, "max": 9.0}
        for metric in body["metrics"]:
            if metric["metric_name"] == "blob_count":
                values = [{"avg": None, "min": None, "max": None}, {"avg": 7.0, **known}, {"avg": 8.0, **known}]
                for step, value in zip(metric["trend"][-3:], values, strict=True):
                    step.update(value)

    page = open_page("#/metrics", prepare=lambda page: answer_with(page, "**/api/metrics?*", end_with_a_pause))
    panel = page.get_by_role("region", name=re.compile("^Blob count of "))
    tip, dot = panel.locator(".tip"), panel.locator(".at")
    panel.locator("[tabindex]").focus()
    expect(tip).to_have_text(re.compile(r"^\d\d:\d\d\s*8$"))  # time and value, and nothing that covers the chart

    page.keyboard.press("ArrowLeft")

    expect(tip).to_have_text(re.compile(r"^\d\d:\d\d\s*7$"))
    assert tip.bounding_box()["height"] < 28
    expect(dot).to_be_visible()

    page.keyboard.press("ArrowLeft")

    expect(tip).to_contain_text(UNKNOWN)
    expect(dot).to_be_hidden()


def test_a_lane_leads_from_the_folder_to_the_processor_and_what_it_did(open_page) -> None:
    page = open_page("#/processors")
    lines = page.locator(".lane")
    expect(lines).to_have_count(5)
    line = lines.filter(has_text="Edge detection")
    expect(line.locator(".reading strong")).to_have_text(re.compile(r"^0\.\d+$"))
    expect(line.locator(".trend .line")).to_be_attached()

    def number(name: str) -> int:
        return int(re.sub(r"\D", "", line.locator(".amounts > *").filter(has_text=name).inner_text().split()[0]))

    drawn = line.locator(".activity title").all_text_contents()
    files = sum(int(re.search(r": (\d+) file", title)[1]) for title in drawn)
    failed = sum(int(found[1]) for title in drawn if (found := re.search(r"(\d+) failed", title)))
    assert failed == number("failed") > 0
    assert files + failed == number("files")  # the bars add up to the figure

    line.get_by_role("link", name="Edge detection", exact=True).focus()
    page.keyboard.press("Enter")

    page.wait_for_url("**/#/processors?processor=edge_detection")
    expect(page.locator("h1")).to_have_text("Edge detection")
    expect(page.locator("#sources [aria-current]")).to_have_attribute("title", "edge_detection")


def test_the_course_is_read_where_the_value_stands(open_page) -> None:
    page = open_page("#/processors")
    line = page.locator(".lane").filter(has_text="Edge detection")
    reading, course = line.locator(".reading"), line.locator(".trend")
    expect(course).to_be_visible()
    before = reading.inner_text()
    box = course.bounding_box()

    course.hover(position={"x": box["width"] * 0.8, "y": 20})

    expect(reading).to_contain_text(re.compile(r"\d\d:\d\d"))
    page.mouse.move(0, 0)
    expect(reading).to_have_text(re.compile(re.sub(r"\s+", r"\\s*", before)))


def test_a_point_of_the_course_leads_to_its_files(open_page) -> None:
    page = open_page("#/processors")
    course = page.locator(".lane").filter(has_text="Edge detection").locator(".trend")
    expect(course).to_be_visible()
    course.click(position={"x": course.bounding_box()["width"] * 0.8, "y": 20})

    expect(page.locator("h1")).to_have_text("Files")
    expect(page.locator("#processor")).to_have_value("edge_detection")
    expect(page.locator(".files li").first).to_contain_text("seam_")


def test_bars_share_one_scale(open_page) -> None:
    page = open_page("#/processors")
    top = int(re.search(r"highest (\d+)", page.locator(".lanes > .period").inner_text())[1])

    heights = page.locator(".lane").evaluate_all(
        """(rows) => rows.map((row) =>
             Math.max(...[...row.querySelectorAll('.done')].map((bar) => +bar.getAttribute('height'))))""",
    )

    assert top >= 6
    assert max(heights) == 39  # the fullest minute of the busiest processor
    assert min(heights) < 10


def test_latest_result_is_shown_as_a_picture(open_page) -> None:
    page = open_page("#/processors")
    first = page.locator(".latest img").first

    expect(first).to_have_js_property("complete", value=True)
    assert first.evaluate("(image) => image.naturalWidth") > 0
    assert first.evaluate("(image) => image.currentSrc").endswith("size=small")

    first.click()

    expect(page.locator("#inspector img")).to_be_visible()


def test_a_processor_that_worked_long_ago_still_has_its_result(open_page) -> None:
    """What is older than the history that is read may still be in the storage."""

    def keep_one_processor(body: dict) -> None:
        body["files"] = [file for file in body["files"] if file["processor_name"] == "blob_detection"]

    page = open_page("#/processors", prepare=lambda page: answer_with(page, "**/api/files/latest*", keep_one_processor))

    expect(page.locator(".latest a")).to_have_count(5)


def test_a_missing_result_is_unknown_when_not_everything_was_read(open_page) -> None:
    def prepare(page: Page) -> None:
        answer_with(page, "**/api/files/latest*", lambda body: body.update(files=body["files"][:1], complete=False))
        answer_with(page, "**/api/tasks/latest*", lambda body: body.update(tasks=[]))

    page = open_page("#/processors", prepare=prepare)

    expect(page.locator(".latest").get_by_text("Unknown")).to_have_count(4)


@pytest.mark.parametrize("key", ["PageDown", "Space", "ArrowDown", "End"])
def test_a_page_can_be_scrolled_with_the_keyboard_right_away(open_page, key: str) -> None:
    page = open_page("#/processors")
    page.set_viewport_size({"width": 1280, "height": 500})

    page.keyboard.press(key)

    for _ in range(50):  # keys scroll smoothly, and the page allows no polling script
        if page.evaluate("scrollY") > 20:
            break
        page.wait_for_timeout(100)
    assert page.evaluate("scrollY") > 20


def test_opening_a_file_keeps_the_place_in_the_list(open_page) -> None:
    page = open_page("#/files?limit=60")
    page.evaluate("scrollTo(0, 1500)")
    row = page.locator(".files a").nth(24)
    row.click()

    expect(row).to_have_attribute("aria-current", "true")
    assert page.evaluate("scrollY") == 1500

    page.locator("select").select_option("contour_analysis")
    expect(page.locator(".files a")).not_to_have_count(60)
    expect(page.locator(".files a").first).to_be_in_viewport()


def test_a_focused_link_is_never_hidden_by_the_head(open_page) -> None:
    page = open_page("#/files?limit=60")
    page.locator(".files a").nth(40).focus()
    hidden = 0
    for _ in range(30):
        page.keyboard.press("Shift+Tab")
        hidden += page.evaluate(
            """() => document.activeElement.getBoundingClientRect().top
                     < document.querySelector(".head").getBoundingClientRect().bottom - 1""",
        )

    assert hidden == 0


def test_the_bars_have_a_scale_on_a_phone(open_page) -> None:
    page = open_page("#/processors", width=390)

    expect(page.locator(".lane.is-first .period")).to_have_text(
        re.compile(r"^\d\d:\d\d\s*Files per minute, highest \d+")
    )


def test_failures_nobody_could_count_are_not_shown_as_none(open_page) -> None:
    def forget(body: dict) -> None:
        body["failures"] = {}
        for point in body["series"]:
            point["failed"] = None

    page = open_page("#/processors", prepare=lambda page: answer_with(page, "**/api/overview?*", forget))

    assert "failures unknown" in page.locator(".activity title").first.text_content()


def test_the_processors_in_the_navigation_arrive_later_when_the_first_answer_failed(open_page) -> None:
    clock = Clock()

    def fail_once(page: Page) -> None:
        clock.install(page)
        # Asked twice: for the navigation and for the filter of the page.
        page.route("**/api/pipeline/names*", lambda route: route.fulfill(status=429, json={}), times=2)

    page = open_page("#/files", prepare=fail_once)
    expect(page.locator("#sources a")).to_have_count(0)

    clock.next_refresh()

    expect(page.locator("#sources a")).to_have_count(5)


def test_new_installation_says_what_to_do(open_page) -> None:
    expect(open_page("#/overview", state="empty").get_by_text("Put a file into one of the watched")).to_be_visible()


def test_old_address_opens_the_new_page(open_page) -> None:
    page = open_page("#artifacts-browser")

    expect(page.locator("h1")).to_have_text("Files")
    expect(page.locator(".pages [aria-current]")).to_have_text("Files")


@pytest.mark.parametrize("width", [320, 390])
@pytest.mark.parametrize("address", PAGES)
def test_no_sideways_scrolling_on_a_phone(open_page, address: str, width: int) -> None:
    page = open_page(address, width=width)

    assert page.evaluate("document.documentElement.scrollWidth") <= width


# The contrast of every visible text with the ground behind it, worst first.
CONTRAST = """() => {
  // Browsers write a mixed colour as color(srgb 0.9 0.9 0.8), with channels from 0 to 1.
  const scale = (colour) => (colour.startsWith("color") ? 255 : 1);
  const channels = (colour) => colour.match(/[\\d.]+/g).map((n, i) => (i < 3 ? n * scale(colour) : +n));
  const luminance = ([r, g, b]) =>
    [r, g, b].map((c) => (c /= 255) <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4)
      .reduce((sum, c, i) => sum + c * [0.2126, 0.7152, 0.0722][i], 0);
  const ground = (node) => {
    for (; node; node = node.parentElement) {
      const colour = channels(getComputedStyle(node).backgroundColor);
      if (colour[3] !== 0) return colour;
    }
  };
  const texts = [...document.querySelectorAll("body *")].filter((node) =>
    node.checkVisibility() && [...node.childNodes].some((child) => child.nodeType === 3 && child.data.trim()));
  return texts.map((node) => {
    const style = getComputedStyle(node);
    const [a, b] = [channels(node instanceof SVGElement ? style.fill : style.color), ground(node)].map(luminance);
    return [(Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05), node.textContent.slice(0, 40)];
  }).sort((one, other) => one[0] - other[0])[0];
}"""


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize(("address", "state"), [*[(page, "data") for page in PAGES], ("#/system", "down")])
def test_every_text_is_readable(open_page, address: str, state: str, scheme: str) -> None:
    ratio, text = open_page(address, state=state, scheme=scheme).evaluate(CONTRAST)

    assert ratio >= 4.5, text


def test_a_file_can_be_opened_with_the_keyboard(open_page) -> None:
    page = open_page("#/files?processor=blob_detection", width=900)
    row = page.locator(".files a").first
    row.focus()
    page.keyboard.press("Enter")

    page.locator("#inspector img").wait_for()
    assert "file=" in page.url
    download = page.get_by_role("region", name="report.json").get_by_role("link")
    download.focus()
    expect(download).to_have_attribute("download", "report.json")

    page.keyboard.press("Escape")

    expect(page.locator("#inspector")).to_be_hidden()
    assert "file=" not in page.url


def test_a_file_shows_its_picture_and_what_was_measured_at_once(open_page) -> None:
    page = open_page(FILE)

    expect(page.locator("#inspector img")).to_have_attribute("src", re.compile("/api/artifact/"))
    report = page.get_by_role("region", name="report.json")
    expect(report.locator("div").filter(has_text="Blob count").last.locator("dd")).to_have_text(re.compile(r"\d+"))

    page.get_by_role("button", name="Original").click()

    expect(page.locator("#inspector img")).to_have_attribute("src", re.compile("/api/files/.*/picture"))
    expect(page.locator("#inspector img")).to_have_js_property("naturalWidth", 720)


def test_chart_values_can_be_read_with_the_keyboard(open_page) -> None:
    page = open_page(BLOB)
    page.get_by_role("img", name=re.compile("^Files per minute")).focus()
    last = page.locator(".tip:not([hidden])").inner_text()

    page.keyboard.press("ArrowLeft")

    assert page.locator(".tip:not([hidden])").inner_text() != last
    assert "completed" in last


def test_skip_link_goes_to_the_content_of_the_same_page(open_page) -> None:
    page = open_page("#/files")

    page.keyboard.press("Tab")
    page.keyboard.press("Enter")

    expect(page.locator("main")).to_be_focused()
    expect(page.locator("h1")).to_have_text("Files")


class Clock:
    """Lets the page live through a refresh without waiting for it."""

    def __init__(self) -> None:
        self.page: Page
        self.requests: list[str] = []

    def install(self, page: Page) -> None:
        self.page = page
        page.clock.install()
        page.on("request", lambda request: self.requests.append(request.url))

    def next_refresh(self) -> None:
        self.requests.clear()
        with self.page.expect_response("**/api/status*"):
            self.page.clock.run_for(30_500)
        self.page.wait_for_load_state("networkidle")
        self.page.clock.run_for(500)


def about(time_of_day: str) -> re.Pattern[str]:
    """The same minute or one next to it: the steps of the axis move with the clock, the reader's moment does not."""
    hour, minute = map(int, time_of_day.split(":"))
    minutes = [(hour * 60 + minute + offset) % 1440 for offset in (-1, 0, 1)]
    return re.compile("|".join(f"{m // 60:02}:{m % 60:02}" for m in minutes))


def test_refresh_keeps_the_place_of_the_reader(open_page) -> None:
    clock = Clock()
    page = open_page(BLOB, prepare=clock.install)
    chart = page.get_by_role("img", name=re.compile("^Files per minute"))
    page.locator("summary").click()
    chart.focus()
    for _ in range(10):
        page.keyboard.press("ArrowLeft")
    read = page.locator(".moment").inner_text()
    page.evaluate("document.querySelector('.figures').dataset.old = 'yes'")
    time.sleep(1.1)  # The series starts at the current second, so the next answer differs.

    clock.next_refresh()

    expect(page.locator(".figures[data-old]")).to_have_count(0)  # drawn again
    expect(chart).to_be_focused()
    expect(page.locator(".moment")).to_have_text(about(read))
    for _ in range(3):  # and it does not wander off with every refresh
        time.sleep(1.1)
        clock.next_refresh()
    expect(page.locator(".moment")).to_have_text(about(read))
    expect(page.locator("details")).to_have_attribute("open", "")


def test_pictures_do_not_blink_when_the_page_is_drawn_again(open_page) -> None:
    clock = Clock()
    page = open_page("#/processors", prepare=clock.install)
    page.evaluate("document.querySelectorAll('.latest img').forEach((image) => (image.dataset.old = 'yes'))")
    page.evaluate("document.querySelector('.lanes').dataset.old = 'yes'")
    time.sleep(1.1)  # The series starts at the current second, so the next answer differs.

    clock.next_refresh()

    expect(page.locator(".lanes[data-old]")).to_have_count(0)  # drawn again
    expect(page.locator(".latest img[data-old]")).to_have_count(5)


LATE_CHARTS = """
  const Observer = window.ResizeObserver;
  window.ResizeObserver = class extends Observer {
    constructor(callback) { super((...found) => setTimeout(() => callback(...found), 200)); }
  };
"""


def test_a_chart_that_is_drawn_late_gets_the_focus_back(open_page) -> None:
    """A chart is drawn some time after it was inserted. On a slow machine that takes many frames."""
    clock = Clock()

    def prepare(page: Page) -> None:
        clock.install(page)
        page.add_init_script(LATE_CHARTS)

    page = open_page(BLOB, prepare=prepare)
    page.clock.run_for(400)
    chart = page.get_by_role("img", name=re.compile("^Files per minute"))
    chart.focus()
    page.evaluate("document.querySelector('.figures').dataset.old = 'yes'")
    time.sleep(1.1)  # The series starts at the current second, so the next answer differs.

    clock.next_refresh()

    expect(page.locator(".figures[data-old]")).to_have_count(0)  # drawn again
    expect(chart).to_be_focused()


def test_page_stays_current_after_a_filter_was_chosen(open_page) -> None:
    clock = Clock()
    page = open_page("#/files", prepare=clock.install)
    page.locator("#processor").select_option("edge_detection")
    page.wait_for_url("**processor=edge_detection*")

    clock.next_refresh()

    assert any("/api/files?" in url for url in clock.requests)
    expect(page.locator("#processor")).to_have_value("edge_detection")


def test_an_open_list_of_options_is_left_alone(open_page) -> None:
    clock = Clock()
    page = open_page("#/files", prepare=clock.install)
    page.locator("#processor").dispatch_event("pointerdown")

    clock.next_refresh()

    assert not any("/api/files?" in url for url in clock.requests)


def answer_with(page: Page, path: str | re.Pattern[str], change) -> None:
    """Change the JSON the server answers with."""

    def handle(route) -> None:
        response = route.fetch()
        body = response.json()
        change(body)
        route.fulfill(response=response, json=body)

    page.route(path, handle)


def test_a_partial_answer_is_marked(open_page) -> None:
    def prepare(page: Page) -> None:
        answer_with(page, "**/api/files?*", lambda body: body.update(files=body["files"][:3], complete=False))
        answer_with(page, "**/api/metrics?*", lambda body: body.update(complete=False))

    expect(open_page("#/files", prepare=prepare).get_by_text("Older files are not listed")).to_be_visible()
    expect(open_page("#/metrics", prepare=prepare).get_by_text("something is missing")).to_be_visible()


@pytest.mark.parametrize("address", ["#/metrics", BLOB_COUNT])
def test_older_results_that_are_not_shown_are_mentioned(open_page, address: str) -> None:
    def prepare(page: Page) -> None:
        for path in ("**/api/metrics?*", "**/api/metrics/*/data?*"):
            answer_with(page, path, lambda body: body.update(older_results=True))

    expect(open_page(address, prepare=prepare).get_by_text("pixi run migrate-storage")).to_be_visible()


def test_the_line_breaks_where_nothing_was_recorded(open_page) -> None:
    def forget(body: dict) -> None:
        body["failed"] = None
        for point in body["series"]:
            point["failed"] = None
        for step in range(20, 30):
            body["series"][step]["completed"] = None
            for values in body["streams"].values():
                values[step] = None

    page = open_page("#/processors", prepare=lambda page: answer_with(page, "**/api/overview?*", forget))

    # A lane has no baseline where nothing was recorded.
    expect(page.locator(".lane").first.locator(".base")).to_have_count(60 - 10)
    expect(page.get_by_text("Some figures could not be read")).to_be_visible()


def test_long_names_wrap_on_a_phone(open_page) -> None:
    def rename(body: dict) -> None:
        for file in body.get("files", [body]):
            file["name"] = "n" * 90

    page = open_page(FILE, width=390, prepare=lambda page: answer_with(page, re.compile(r"/api/files/\w+\?"), rename))
    assert page.evaluate("document.documentElement.scrollWidth") <= 390
    assert page.locator("#inspector").evaluate("(panel) => panel.scrollWidth") <= 390

    page = open_page("#/files", width=390, prepare=lambda page: answer_with(page, "**/api/files?*", rename))
    assert page.evaluate("document.documentElement.scrollWidth") <= 390

    page = open_page(f"#/metrics?metric={'m' * 90}&processor={'p' * 90}&version=1", width=390)
    assert page.evaluate("document.documentElement.scrollWidth") <= 390


def test_a_long_report_is_summed_up_and_can_be_read_whole(open_page) -> None:
    def lengthen(body: dict) -> None:
        body["data"] = {"lines": list(range(500))}
        body["render_type"] = "json"

    page = open_page(FILE, prepare=lambda page: answer_with(page, "**/api/artifacts/view/**", lengthen))
    report = page.get_by_role("region", name="report.json")
    expect(report.locator("dd")).to_have_text("500 entries")
    expect(report.locator("pre")).to_be_hidden()

    report.get_by_text("Show the whole file").click()

    expect(report.locator("pre")).to_contain_text("499")


def test_times_stay_current_when_nothing_else_changes(open_page) -> None:
    clock = Clock()
    page = open_page("#/files", prepare=clock.install)
    newest = page.locator("time").first
    before = newest.inner_text()

    for _ in range(4):
        clock.next_refresh()

    assert before != newest.inner_text()


def test_a_service_that_hangs_does_not_hold_up_the_rest(open_page) -> None:
    page = open_page("#/system")
    page.route("**/api/files/latest*", lambda _route: None)  # never answered

    page.locator(".tree > a").first.click()

    expect(page.locator(".lane .reading strong").first).to_have_text(re.compile(r"\d"))
    expect(page.locator(".lane .latest")).to_have_text(["Loading"] * 5)


def test_going_back_during_a_slow_page_shows_the_first_page_again(open_page) -> None:
    page = open_page("#/system")
    page.route("**/api/files*", lambda _route: None)
    page.get_by_role("link", name="Files").click()
    page.get_by_text("Loading", exact=True).wait_for()

    page.go_back()

    expect(page.locator("h1")).to_have_text("System")
    expect(page.get_by_role("cell", name="aggregates")).to_be_visible()


def test_a_filter_that_no_longer_exists_is_named(open_page) -> None:
    page = open_page("#/files?processor=gone")

    expect(page.locator("#processor")).to_have_value("gone")
    expect(page.get_by_text("No files.")).to_be_visible()


def test_filter_is_part_of_the_address(open_page) -> None:
    page = open_page("#/files")

    page.locator("#processor").select_option("edge_detection")

    page.wait_for_url("**/#/files?processor=edge_detection*")
    expect(page.locator(".files li").filter(has_text="washer_")).to_have_count(0)
    expect(page.locator(".files li").first).to_contain_text("seam_")


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("address", [*PAGES, "#/metrics?metric=centroid&processor=blob_detection&version=1.0.0"])
def test_pages_render_without_errors(open_page, address: str, scheme: str) -> None:
    expect(open_page(address, scheme=scheme).locator("main .notice")).to_have_count(0)


COLOURS_OF_DATA = """() => [...new Set([...document.querySelectorAll(".activity rect, .chart rect")]
  .filter((mark) => !mark.matches(".touch, .hit, .base")).map((mark) => getComputedStyle(mark).fill))]"""


def test_data_has_one_colour_and_failures_another(open_page) -> None:
    assert len(open_page("#/processors").evaluate(COLOURS_OF_DATA)) == 2
    assert len(open_page(BLOB).evaluate(COLOURS_OF_DATA)) == 1  # it had no failures


def test_a_processor_shows_its_settings_and_where_they_are(open_page) -> None:
    page = open_page(f"{BLOB}&tab=settings")

    setting = page.locator(".settings tr").filter(has_text="detector.min_area")
    expect(setting).to_contain_text("Smallest blob, in square pixels")
    expect(setting.locator(".value")).to_have_text(["100", "100"])
    expect(page.get_by_text("src/config/algorithms/blob_detection.toml")).to_be_visible()

    page.get_by_role("link", name="Image quality").click()
    expect(page.locator("h1")).to_have_text("Image quality")
    page.get_by_role("link", name="Settings", exact=True).click()

    expect(page.locator(".value.is-changed")).to_have_text(["0"])  # min_saturation, 0.1 by default


def test_a_processor_without_a_folder_shows_its_defaults(open_page) -> None:
    page = open_page("#/processors?processor=model_yolo_segmentation&tab=settings")

    expect(page.get_by_text("No folder uses it", exact=True)).to_be_visible()
    expect(page.locator(".settings")).to_contain_text("model.confidence_threshold")
    expect(page.locator(".command")).to_contain_text("watch-folder")


def test_the_pipeline_page_names_folders_settings_and_connections(open_page) -> None:
    page = open_page("#/pipeline")

    expect(page.get_by_text("The pipeline runs with these settings.")).to_be_visible()
    expect(page.locator(".scroll[aria-label=Folders] tbody tr")).to_have_count(5)
    expect(page.locator(".scroll[aria-label=Behaviour]")).to_contain_text("workers.max_workers")
    expect(page.locator(".scroll[aria-label=Connections]")).to_contain_text("broker.bootstrap_servers")


@pytest.mark.parametrize("address", ["#/pipeline", f"{BLOB}&tab=settings"])
def test_a_change_the_pipeline_does_not_use_yet_is_said(open_page, address: str) -> None:
    page = open_page(
        address,
        prepare=lambda page: answer_with(page, "**/api/setup*", lambda body: body.update(state="changed")),
    )

    expect(page.get_by_text("Restart the pipeline to use what is shown here")).to_be_visible()


def test_what_is_wrong_is_shown_with_its_file(open_page) -> None:
    problem = {"file": "routes.toml", "message": "[route.x]: there is no processor y 1.0.0"}

    page = open_page(
        "#/pipeline",
        prepare=lambda page: answer_with(
            page, "**/api/setup*", lambda body: body.update(state="invalid", problems=[problem])
        ),
    )

    expect(page.get_by_text("The pipeline does not start with these files.")).to_be_visible()
    expect(page.locator(".problems li")).to_contain_text("there is no processor y 1.0.0")
    expect(page.locator(".problems li")).to_contain_text("src/config/routes.toml")


def test_files_that_could_not_be_listed_at_first_appear_with_the_next_refresh(open_page) -> None:
    clock = Clock()

    def fail_once(page: Page) -> None:
        clock.install(page)
        page.route(
            f"**/api/files/{FILE.partition('file=')[2]}?*", lambda route: route.fulfill(status=503, json={}), times=1
        )

    page = open_page(FILE, prepare=fail_once)
    expect(page.get_by_text("What became of the file is unknown")).to_be_visible()

    clock.next_refresh()

    expect(page.locator("#inspector img")).to_be_visible()
