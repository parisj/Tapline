"""The dashboard in a real browser, with made-up data."""

from __future__ import annotations

import hashlib
import re
import time

import pytest

pytest.importorskip("playwright")

from playwright.sync_api import Page, expect

BLOB_COUNT = "#/metrics?metric=blob_count&processor=blob_detection&version=1.0.0"
UNKNOWN = "\N{EN DASH}"
TASK = f"#/tasks?task={hashlib.sha256(b'demo 0').hexdigest()}"
PAGES = ["#/overview", "#/tasks", TASK, "#/metrics", BLOB_COUNT, "#/processors", "#/system"]


@pytest.mark.req("AC-UI-1.1")
def test_unreachable_services_show_unknown_figures(open_page) -> None:
    page = open_page("#/overview", state="down")

    assert page.locator(".figures dd").all_inner_texts() == [UNKNOWN] * 4
    expect(page.locator(".folders .when")).to_have_text(["Files over time", *[UNKNOWN] * 5])
    expect(page.locator(".folders td.latest")).to_have_text(["Unknown"] * 5)
    expect(page.get_by_text("Prometheus does not answer")).to_be_visible()
    expect(page.locator("#health")).to_have_text("3 services are down")


@pytest.mark.req("AC-UI-1.1")
def test_no_page_shows_a_figure_it_cannot_know(open_page) -> None:
    numbers = open_page("#/processors", state="down").locator("td.num").all_inner_texts()
    assert numbers
    assert set(numbers) == {UNKNOWN}
    expect(open_page("#/metrics", state="down").locator(".notice")).to_contain_text("storage does not answer")
    system = open_page("#/system", state="down")
    expect(system.get_by_text("The buckets are unknown: the storage does not answer.")).to_be_visible()
    expect(system.get_by_text("The event history is unknown: the storage does not answer.")).to_be_visible()
    expect(system.locator("td .state.unknown")).to_have_text("Unknown")


@pytest.mark.req("AC-UI-1.1")
def test_metric_without_numbers_shows_no_statistics(open_page) -> None:
    page = open_page("#/metrics")
    row = page.locator("tr").filter(has_text="centroid")
    assert row.locator("td.num").all_inner_texts() == ["240", UNKNOWN, UNKNOWN, UNKNOWN]

    row.get_by_role("link").click()

    expect(page.locator("h1")).to_have_text("centroid")
    expect(page.locator(".figures dt")).to_have_text(["Values"])


def test_a_line_leads_from_the_folder_to_the_processor_and_what_it_did(open_page) -> None:
    page = open_page("#/overview")
    lines = page.locator(".folders tbody tr")
    expect(lines).to_have_count(5)
    line = lines.filter(has_text="edge_detection")
    expect(line.locator(".folder")).to_have_text("input/edge_detection")
    expect(line).to_have_class(re.compile("stream-2"))  # the colour of its place in the configuration

    def number(name: str) -> int:
        return int(re.sub(r"\D", "", line.locator(".num").filter(has_text=name).inner_text().split()[0]))

    drawn = line.locator(".activity title").all_text_contents()
    files = sum(int(re.search(r": (\d+) file", title)[1]) for title in drawn)
    failed = sum(int(found[1]) for title in drawn if (found := re.search(r"(\d+) failed", title)))
    assert failed == number("failed") > 0
    assert files + failed == number("files")  # the bars add up to the figure

    line.get_by_role("link", name="edge_detection").focus()
    page.keyboard.press("Enter")

    page.wait_for_url("**/#/tasks?processor=edge_detection")
    expect(page.locator("#sources [aria-current]")).to_have_text("edge_detection")


def test_bars_share_one_scale(open_page) -> None:
    page = open_page("#/overview")
    top = int(re.search(r"highest bar (\d+)", page.locator(".scale").inner_text())[1])

    heights = page.locator(".folders tbody tr").evaluate_all(
        """(rows) => rows.map((row) =>
             Math.max(...[...row.querySelectorAll('.done')].map((bar) => +bar.getAttribute('height'))))""",
    )

    assert top >= 6
    assert max(heights) == 39  # the fullest minute of the busiest processor
    assert min(heights) < 10


def test_latest_result_is_shown_as_a_picture(open_page) -> None:
    page = open_page("#/overview")
    first = page.locator(".latest img").first

    expect(first).to_have_js_property("complete", value=True)
    assert first.evaluate("(image) => image.naturalWidth") == 360

    first.click()

    expect(page.locator(".detail img")).to_be_visible()


def test_colours_arrive_later_when_the_names_do(open_page) -> None:
    clock = Clock()

    def fail_once(page: Page) -> None:
        clock.install(page)
        page.route("**/api/pipeline/names*", lambda route: route.fulfill(status=429, json={}), times=1)

    page = open_page("#/tasks", prepare=fail_once)
    expect(page.locator(".list .key").first).to_have_class("key stream-other")

    clock.next_refresh()

    expect(page.locator(".list .key").first).to_have_class("key stream-1")
    expect(page.locator("#sources a")).to_have_count(5)


def test_new_installation_says_what_to_do(open_page) -> None:
    expect(open_page("#/overview", state="empty").get_by_text("Put a file into one of the watched")).to_be_visible()


@pytest.mark.req("AC-UI-2.1")
def test_old_address_opens_the_new_page(open_page) -> None:
    page = open_page("#artifacts-browser")

    expect(page.locator("h1")).to_have_text("Tasks")
    expect(page.locator(".pages [aria-current]")).to_have_text("Tasks")


@pytest.mark.req("AC-UI-2.3")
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


@pytest.mark.req("AC-UI-2.2")
@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize(("address", "state"), [*[(page, "data") for page in PAGES], ("#/system", "down")])
def test_every_text_is_readable(open_page, address: str, state: str, scheme: str) -> None:
    ratio, text = open_page(address, state=state, scheme=scheme).evaluate(CONTRAST)

    assert ratio >= 4.5, text


@pytest.mark.req("AC-UI-2.4")
def test_a_result_can_be_opened_with_the_keyboard(open_page) -> None:
    page = open_page("#/tasks")
    page.locator("#processor").focus()

    page.keyboard.press("Tab")
    page.keyboard.press("Enter")

    page.locator(".detail pre").wait_for()
    assert "task=" in page.url
    page.get_by_role("link", name="overlay.png").focus()
    page.keyboard.press("Enter")
    expect(page.locator(".detail img")).to_be_visible()
    expect(page.locator(":focus")).to_have_text("overlay.png")


@pytest.mark.req("AC-UI-2.4")
def test_chart_values_can_be_read_with_the_keyboard(open_page) -> None:
    page = open_page("#/overview")
    page.locator(".chart [tabindex]").focus()
    last = page.locator(".tip").inner_text()

    page.keyboard.press("ArrowLeft")

    assert page.locator(".tip").inner_text() != last
    assert "blob_detection" in last


@pytest.mark.req("AC-UI-2.4")
def test_skip_link_goes_to_the_content_of_the_same_page(open_page) -> None:
    page = open_page("#/tasks")

    page.keyboard.press("Tab")
    page.keyboard.press("Enter")

    expect(page.locator("main")).to_be_focused()
    expect(page.locator("h1")).to_have_text("Tasks")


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


@pytest.mark.req("AC-UI-2.4")
def test_refresh_keeps_the_place_of_the_reader(open_page) -> None:
    clock = Clock()
    page = open_page("#/overview", prepare=clock.install)
    chart = page.locator(".chart [tabindex]")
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


def test_page_stays_current_after_a_filter_was_chosen(open_page) -> None:
    clock = Clock()
    page = open_page("#/tasks", prepare=clock.install)
    page.locator("#processor").select_option("edge_detection")
    page.wait_for_url("**processor=edge_detection")

    clock.next_refresh()

    assert any("/api/tasks" in url for url in clock.requests)
    expect(page.locator("#processor")).to_have_value("edge_detection")


def test_an_open_list_of_options_is_left_alone(open_page) -> None:
    clock = Clock()
    page = open_page("#/tasks", prepare=clock.install)
    page.locator("#processor").dispatch_event("pointerdown")

    clock.next_refresh()

    assert not any("/api/tasks" in url for url in clock.requests)


def answer_with(page: Page, path: str, change) -> None:
    """Change the JSON the server answers with."""

    def handle(route) -> None:
        response = route.fetch()
        body = response.json()
        change(body)
        route.fulfill(response=response, json=body)

    page.route(path, handle)


@pytest.mark.req("AC-UI-1.1")
def test_a_partial_answer_is_marked(open_page) -> None:
    def prepare(page: Page) -> None:
        for path in ("**/api/tasks?*", "**/api/metrics?*"):
            answer_with(page, path, lambda body: body.update(complete=False))

    for address in ("#/overview", "#/tasks", "#/metrics"):
        expect(open_page(address, prepare=prepare).get_by_text("something is missing")).to_be_visible()


@pytest.mark.req("AC-UI-1.1")
def test_the_line_breaks_where_nothing_was_recorded(open_page) -> None:
    def forget(body: dict) -> None:
        body["failed"] = None
        for point in body["series"]:
            point["failed"] = None
        for step in range(20, 30):
            body["series"][step]["completed"] = None
            for values in body["streams"].values():
                values[step] = None

    page = open_page("#/overview", prepare=lambda page: answer_with(page, "**/api/overview?*", forget))

    # The chart has no column and a folder has no baseline where nothing was recorded.
    expect(page.locator(".folders tbody tr").first.locator(".base")).to_have_count(60 - 10)
    columns = page.locator(".chart .bar").evaluate_all(
        "(bars) => new Set(bars.map((bar) => bar.getAttribute('x'))).size"
    )
    assert columns <= 60 - 10
    expect(page.get_by_text("Some figures could not be read")).to_be_visible()


@pytest.mark.req("AC-UI-2.3")
def test_long_names_wrap_on_a_phone(open_page) -> None:
    def rename(body: dict) -> None:
        body["artifacts"][0]["name"] = "n" * 90

    page = open_page(TASK, width=390, prepare=lambda page: answer_with(page, "**/artifacts", rename))
    assert page.evaluate("document.documentElement.scrollWidth") <= 390

    page = open_page(f"#/metrics?metric={'m' * 90}&processor={'p' * 90}&version=1", width=390)
    assert page.evaluate("document.documentElement.scrollWidth") <= 390


def test_another_file_opens_at_its_top(open_page) -> None:
    def lengthen(body: dict) -> None:
        body["data"] = {"lines": list(range(500))}
        body["render_type"] = "json"

    page = open_page(TASK, prepare=lambda page: answer_with(page, "**/api/artifacts/view/**", lengthen))
    page.locator("pre").evaluate("(area) => area.scrollTo(0, 900)")

    page.get_by_role("link", name="overlay.png").click()

    page.wait_for_url("**file=*")
    expect(page.locator(".choice [aria-current]")).to_have_text("overlay.png")
    assert page.locator("pre").evaluate("(area) => area.scrollTop") == 0


def test_times_stay_current_when_nothing_else_changes(open_page) -> None:
    clock = Clock()
    page = open_page("#/tasks", prepare=clock.install)
    newest = page.locator("time").first
    before = newest.inner_text()

    for _ in range(4):
        clock.next_refresh()

    assert before != newest.inner_text()


def test_a_service_that_hangs_does_not_hold_up_the_rest(open_page) -> None:
    page = open_page("#/system")
    page.route("**/api/tasks*", lambda _route: None)  # never answered

    page.locator(".pages a").first.click()

    expect(page.locator(".figures dd").first).to_have_text(re.compile(r"\d"))
    expect(page.get_by_role("paragraph").filter(has_text="Loading")).to_be_visible()


def test_going_back_during_a_slow_page_shows_the_first_page_again(open_page) -> None:
    page = open_page("#/system")
    page.route("**/api/tasks*", lambda _route: None)
    page.get_by_role("link", name="Tasks").click()
    page.get_by_text("Loading", exact=True).wait_for()

    page.go_back()

    expect(page.locator("h1")).to_have_text("System")
    expect(page.get_by_role("cell", name="aggregates")).to_be_visible()


def test_a_filter_that_no_longer_exists_is_named(open_page) -> None:
    page = open_page("#/tasks?processor=gone")

    expect(page.locator("#processor")).to_have_value("gone")
    expect(page.get_by_text("No results yet")).to_be_visible()


def test_filter_is_part_of_the_address(open_page) -> None:
    page = open_page("#/tasks")

    page.locator("#processor").select_option("edge_detection")

    page.wait_for_url("**/#/tasks?processor=edge_detection")
    expect(page.locator(".list li").filter(has_text="blob_detection")).to_have_count(0)
    expect(page.locator(".list li").first).to_contain_text("edge_detection")


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("address", [*PAGES, "#/metrics?metric=centroid&processor=blob_detection&version=1.0.0"])
def test_pages_render_without_errors(open_page, address: str, scheme: str) -> None:
    expect(open_page(address, scheme=scheme).locator("main .notice")).to_have_count(0)
