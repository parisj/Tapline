"""The dashboard in a real browser, with made-up data."""

from __future__ import annotations

import hashlib
import re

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
    expect(page.get_by_text("Prometheus does not answer")).to_be_visible()
    expect(page.locator("#health")).to_have_text("3 services are down")


@pytest.mark.req("AC-UI-1.1")
def test_no_page_shows_a_figure_it_cannot_know(open_page) -> None:
    for address in ("#/processors", "#/system"):
        numbers = open_page(address, state="down").locator("td.num").all_inner_texts()
        assert numbers
        assert set(numbers) == {UNKNOWN}
    expect(open_page("#/metrics", state="down").locator(".notice")).to_contain_text("storage does not answer")
    expect(open_page("#/system", state="down").get_by_text("The event history is unknown")).to_be_visible()


@pytest.mark.req("AC-UI-1.1")
def test_metric_without_numbers_shows_no_statistics(open_page) -> None:
    page = open_page("#/metrics")
    row = page.locator("tr").filter(has_text="centroid")
    assert row.locator("td.num").all_inner_texts() == ["240", UNKNOWN, UNKNOWN, UNKNOWN]

    row.get_by_role("link").click()

    expect(page.locator("h1")).to_have_text("centroid")
    assert page.locator(".figures dt").all_inner_texts() == ["Values"]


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
  const channels = (colour) => colour.match(/[\\d.]+/g).map(Number);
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
    assert re.search(r"\d completed", last)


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


@pytest.mark.req("AC-UI-2.4")
def test_refresh_keeps_the_place_of_the_reader(open_page) -> None:
    clock = Clock()
    page = open_page("#/overview", prepare=clock.install)
    chart = page.locator(".chart [tabindex]")
    chart.focus()
    page.locator("summary").click()
    chart.focus()

    clock.next_refresh()

    assert any("/api/overview" in url for url in clock.requests)
    expect(chart).to_be_focused()
    expect(page.locator("details")).to_have_attribute("open", "")


def test_page_stays_current_after_a_filter_was_chosen(open_page) -> None:
    clock = Clock()
    page = open_page("#/tasks", prepare=clock.install)
    page.locator("#processor").select_option("edge_detection")
    page.wait_for_url("**processor=edge_detection")

    clock.next_refresh()

    assert any("/api/tasks" in url for url in clock.requests)
    expect(page.locator("#processor")).to_have_value("edge_detection")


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
    expect(page.get_by_text("Loading", exact=True)).to_be_visible()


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
