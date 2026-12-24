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
TASK = f"#/tasks?task={hashlib.sha256(b'demo 0').hexdigest()}"
BLOB = "#/processors?processor=blob_detection"
PAGES = [
    "#/overview",
    "#/tasks",
    TASK,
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

    assert page.locator(".figures dd").all_inner_texts() == [UNKNOWN] * 4
    expect(page.locator(".lanes .amounts strong")).to_have_text([UNKNOWN] * 5)
    expect(page.locator(".lanes .activity")).to_have_count(0)
    expect(page.locator(".lanes td.latest")).to_have_text(["Unknown"] * 5)
    expect(page.get_by_text("Prometheus does not answer")).to_be_visible()
    expect(page.locator("#health")).to_have_text("3 services are down")


def test_no_page_shows_a_figure_it_cannot_know(open_page) -> None:
    numbers = open_page("#/processors", state="down").locator("td.num").all_inner_texts()
    assert numbers
    assert set(numbers) == {UNKNOWN}
    expect(open_page("#/metrics", state="down").locator(".notice")).to_contain_text("storage does not answer")
    system = open_page("#/system", state="down")
    expect(system.get_by_text("The buckets are unknown: the storage does not answer.")).to_be_visible()
    expect(system.locator("td .state.unknown")).to_have_text("Unknown")


def test_metric_without_numbers_shows_no_statistics(open_page) -> None:
    page = open_page("#/metrics")
    panel = page.locator(".panel").filter(has_text="centroid")
    expect(panel.locator("dt")).to_have_text(["Centre", "Spread"])
    expect(panel.locator(".dot").first).to_be_visible()

    panel.get_by_role("link", name="centroid").click()

    expect(page.locator("h1")).to_have_text("centroid")
    expect(page.locator(".figures dt")).to_have_text(["Values"])


def test_a_panel_shows_what_fits_to_the_kind_of_metric(open_page) -> None:
    page = open_page("#/metrics")

    def panel(name: str) -> Locator:
        return page.get_by_role("region", name=re.compile(f"^{name} of "))

    expect(panel("blob_count").locator("dt")).to_have_text(["Latest", "Mean", "Lowest", "Highest"])
    expect(panel("blob_count")).to_contain_text("blob_detection")
    expect(panel("blob_count").locator(".band")).to_be_visible()
    expect(panel("in_focus").locator("dd").first).to_contain_text("%")
    expect(panel("in_focus").locator(".band")).to_have_count(0)
    expect(panel("shape").locator("dt")).to_have_text(["round", "oval", "open"])
    expect(panel("shape")).to_contain_text(re.compile(r"\d+(\.\d)? %"))


def test_the_course_of_a_metric_can_be_read_with_the_keyboard(open_page) -> None:
    page = open_page("#/metrics")
    panel = page.get_by_role("region", name=re.compile("^blob_count of "))
    panel.locator("[tabindex]").focus()
    last = panel.locator(".tip").inner_text()

    page.keyboard.press("ArrowLeft")

    assert panel.locator(".tip").inner_text() != last
    assert re.fullmatch(r"\d\d:\d\d\s+[\d.]+", last), "time and value, and nothing that covers the chart"
    assert panel.locator(".tip").bounding_box()["height"] < 28
    expect(panel.locator(".at")).to_be_visible()


def test_a_lane_leads_from_the_folder_to_the_processor_and_what_it_did(open_page) -> None:
    page = open_page("#/overview")
    lines = page.locator(".lanes tbody tr")
    expect(lines).to_have_count(5)
    line = lines.filter(has_text="edge_detection")
    expect(line.locator(".from")).to_have_text("input/edge_detection")

    def number(name: str) -> int:
        return int(re.sub(r"\D", "", line.locator(".amounts span").filter(has_text=name).inner_text().split()[0]))

    drawn = line.locator(".activity title").all_text_contents()
    files = sum(int(re.search(r": (\d+) file", title)[1]) for title in drawn)
    failed = sum(int(found[1]) for title in drawn if (found := re.search(r"(\d+) failed", title)))
    assert failed == number("failed") > 0
    assert files + failed == number("files")  # the bars add up to the figure

    line.get_by_role("link", name="edge_detection").focus()
    page.keyboard.press("Enter")

    page.wait_for_url("**/#/processors?processor=edge_detection")
    expect(page.locator("h1")).to_have_text("edge_detection")
    expect(page.locator("#sources [aria-current]")).to_have_text("edge_detection")


def test_bars_share_one_scale(open_page) -> None:
    page = open_page("#/overview")
    top = int(re.search(r"highest (\d+)", page.locator(".lanes thead").inner_text())[1])

    heights = page.locator(".lanes tbody tr").evaluate_all(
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


def test_a_processor_that_worked_long_ago_still_has_its_result(open_page) -> None:
    """The latest result does not depend on how busy the other processors were."""

    def keep_one_processor(body: dict) -> None:
        body["tasks"] = [task for task in body["tasks"] if task["processor_name"] == "blob_detection"]

    page = open_page("#/overview", prepare=lambda page: answer_with(page, "**/api/tasks?*", keep_one_processor))

    expect(page.locator(".latest a")).to_have_count(5)


def test_a_missing_result_is_unknown_when_not_everything_was_read(open_page) -> None:
    def cut(body: dict) -> None:
        body.update(tasks=body["tasks"][:1], complete=False)

    page = open_page("#/overview", prepare=lambda page: answer_with(page, "**/api/tasks/latest*", cut))

    expect(page.locator(".latest").get_by_text("Unknown")).to_have_count(4)


@pytest.mark.parametrize("key", ["PageDown", "Space", "ArrowDown", "End"])
def test_a_page_can_be_scrolled_with_the_keyboard_right_away(open_page, key: str) -> None:
    page = open_page("#/overview")
    page.set_viewport_size({"width": 1280, "height": 500})

    page.keyboard.press(key)

    page.wait_for_timeout(300)  # keys scroll smoothly
    assert page.evaluate("scrollY") > 20


def test_choosing_a_task_keeps_the_place_in_the_list(open_page) -> None:
    page = open_page("#/tasks?limit=60")
    row = page.locator(".list a").nth(44)
    row.click()
    expect(row).to_have_attribute("aria-current", "true")
    expect(row).to_be_in_viewport(ratio=0.9)

    def scrolled() -> int:
        return page.locator(".tasks").evaluate("(pane) => pane.scrollTop")

    page.locator(".tasks").evaluate("(pane) => pane.scrollTo(0, 1500)")
    page.locator(".list a").nth(38).click()
    expect(page.locator(".list a").nth(38)).to_have_attribute("aria-current", "true")
    assert scrolled() == 1500

    page.locator("select").select_option("image_quality")
    expect(page.locator(".list a")).not_to_have_count(60)
    assert scrolled() == 0


def test_a_focused_link_is_never_hidden_by_the_head(open_page) -> None:
    page = open_page("#/tasks?limit=60")
    page.locator(".list a").nth(40).focus()
    hidden = 0
    for _ in range(30):
        page.keyboard.press("Shift+Tab")
        hidden += page.evaluate(
            """() => document.activeElement.getBoundingClientRect().top
                     < document.querySelector(".head").getBoundingClientRect().bottom - 1""",
        )

    assert hidden == 0


def test_the_bars_have_a_scale_on_a_phone(open_page) -> None:
    page = open_page("#/overview", width=390)

    expect(page.get_by_text(re.compile(r"Files per minute, highest \d+"))).to_be_visible()


def test_failures_nobody_could_count_are_not_shown_as_none(open_page) -> None:
    def forget(body: dict) -> None:
        body["failures"] = {}
        for point in body["series"]:
            point["failed"] = None

    page = open_page("#/overview", prepare=lambda page: answer_with(page, "**/api/overview?*", forget))

    assert "failures unknown" in page.locator(".activity title").first.text_content()


def test_the_processors_in_the_navigation_arrive_later_when_the_first_answer_failed(open_page) -> None:
    clock = Clock()

    def fail_once(page: Page) -> None:
        clock.install(page)
        page.route("**/api/pipeline/names*", lambda route: route.fulfill(status=429, json={}), times=1)

    page = open_page("#/tasks", prepare=fail_once)
    expect(page.locator("#sources a")).to_have_count(0)

    clock.next_refresh()

    expect(page.locator("#sources a")).to_have_count(5)


def test_new_installation_says_what_to_do(open_page) -> None:
    expect(open_page("#/overview", state="empty").get_by_text("Put a file into one of the watched")).to_be_visible()


def test_old_address_opens_the_new_page(open_page) -> None:
    page = open_page("#artifacts-browser")

    expect(page.locator("h1")).to_have_text("Tasks")
    expect(page.locator(".pages [aria-current]")).to_have_text("Tasks")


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


def test_a_result_can_be_opened_with_the_keyboard(open_page) -> None:
    page = open_page("#/tasks")
    page.locator("#processor").focus()

    page.keyboard.press("Tab")
    page.keyboard.press("Enter")

    page.locator(".detail img").wait_for()
    assert "task=" in page.url
    page.get_by_role("region", name="overlay.png").get_by_role("link").focus()
    page.keyboard.press("Tab")
    expect(page.locator(":focus")).to_have_attribute("download", "report.json")


def test_a_task_shows_everything_it_produced_at_once(open_page) -> None:
    page = open_page(TASK)

    expect(page.get_by_role("region", name="overlay.png").locator("img")).to_be_visible()
    report = page.get_by_role("region", name="report.json")
    expect(report.locator("div").filter(has_text="blob_count").last.locator("dd")).to_have_text(re.compile(r"\d+"))


def test_chart_values_can_be_read_with_the_keyboard(open_page) -> None:
    page = open_page(BLOB)
    page.locator(".chart [tabindex]").focus()
    last = page.locator(".tip").inner_text()

    page.keyboard.press("ArrowLeft")

    assert page.locator(".tip").inner_text() != last
    assert "completed" in last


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


def test_refresh_keeps_the_place_of_the_reader(open_page) -> None:
    clock = Clock()
    page = open_page(BLOB, prepare=clock.install)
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


def test_a_partial_answer_is_marked(open_page) -> None:
    def prepare(page: Page) -> None:
        for path in ("**/api/tasks?*", "**/api/metrics?*"):
            answer_with(page, path, lambda body: body.update(complete=False))

    for address in ("#/tasks", "#/metrics"):
        expect(open_page(address, prepare=prepare).get_by_text("something is missing")).to_be_visible()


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

    page = open_page("#/overview", prepare=lambda page: answer_with(page, "**/api/overview?*", forget))

    # A lane has no baseline where nothing was recorded.
    expect(page.locator(".lanes tbody tr").first.locator(".base")).to_have_count(60 - 10)
    expect(page.get_by_text("Some figures could not be read")).to_be_visible()


def test_long_names_wrap_on_a_phone(open_page) -> None:
    def rename(body: dict) -> None:
        body["artifacts"][0]["name"] = "n" * 90

    page = open_page(TASK, width=390, prepare=lambda page: answer_with(page, "**/artifacts", rename))
    assert page.evaluate("document.documentElement.scrollWidth") <= 390

    page = open_page(f"#/metrics?metric={'m' * 90}&processor={'p' * 90}&version=1", width=390)
    assert page.evaluate("document.documentElement.scrollWidth") <= 390


def test_a_long_report_is_summed_up_and_can_be_read_whole(open_page) -> None:
    def lengthen(body: dict) -> None:
        body["data"] = {"lines": list(range(500))}
        body["render_type"] = "json"

    page = open_page(TASK, prepare=lambda page: answer_with(page, "**/api/artifacts/view/**", lengthen))
    report = page.get_by_role("region", name="report.json")
    expect(report.locator("dd")).to_have_text("500 entries")
    expect(report.locator("pre")).to_be_hidden()

    report.get_by_text("Show the whole file").click()

    expect(report.locator("pre")).to_contain_text("499")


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
    page.route("**/api/tasks/latest*", lambda _route: None)  # never answered

    page.locator(".pages a").first.click()

    expect(page.locator(".figures dd").first).to_have_text(re.compile(r"\d"))
    expect(page.locator(".lanes td.latest")).to_have_text(["Loading"] * 5)


def test_the_history_of_events_says_what_is_known_about_it(open_page) -> None:
    history = open_page("#/system").locator("section[aria-label='Event history']")
    expect(history).to_contain_text("The stored events match their hashes, and none is missing.")
    expect(history).to_contain_text("180 events, the newest")

    def damage(body: dict) -> None:
        body.update(status="invalid", old_events=2, missing_events=1, errors=["Entry 7 was changed"])

    page = open_page("#/system", prepare=lambda page: answer_with(page, "**/api/audit/verify*", damage))
    history = page.locator("section[aria-label='Event history']")
    expect(history).to_contain_text("The stored event history was changed or is damaged.")
    expect(history).to_contain_text("1 event missing")
    expect(history).to_contain_text("2 events from before this version")
    expect(history.locator("li")).to_have_text("Entry 7 was changed")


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


COLOURS_OF_DATA = """() => [...new Set([...document.querySelectorAll(".activity rect, .chart rect")]
  .filter((mark) => !mark.matches(".touch, .hit, .base")).map((mark) => getComputedStyle(mark).fill))]"""


def test_data_has_one_colour_and_failures_another(open_page) -> None:
    assert len(open_page("#/overview").evaluate(COLOURS_OF_DATA)) == 2
    assert len(open_page(BLOB).evaluate(COLOURS_OF_DATA)) == 1  # it had no failures


def test_a_processor_shows_its_settings_and_where_they_are(open_page) -> None:
    page = open_page(f"{BLOB}&tab=settings")

    setting = page.locator(".settings tr").filter(has_text="detector.min_area")
    expect(setting).to_contain_text("Smallest blob, in square pixels")
    expect(setting.locator(".value")).to_have_text(["100", "100"])
    expect(page.get_by_text("src/config/algorithms/blob_detection.toml")).to_be_visible()

    page.get_by_role("link", name="image_quality").click()
    expect(page.locator("h1")).to_have_text("image_quality")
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
        page.route("**/artifacts?*", lambda route: route.fulfill(status=503, json={}), times=1)

    page = open_page(TASK, prepare=fail_once)
    expect(page.get_by_text("The files are unknown")).to_be_visible()

    clock.next_refresh()

    expect(page.locator(".detail img")).to_be_visible()
