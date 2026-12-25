"""The control center: what is wrong with its evidence first, then every signal, on one screen."""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from itertools import pairwise

import pytest

pytest.importorskip("playwright")

from playwright.sync_api import Page, expect

from tests.ui.test_dashboard import CONTRAST, UNKNOWN, Clock, answer_with
from tools.demo_facility import FACILITY

SIZES = [(1280, 720), (1366, 650), (1440, 810), (1920, 929), (2560, 1300)]
HOSTS = ["zurich_host_1", "zurich_host_2", "zurich_host_3", "zurich_host_5"]


def cause(kind: str, folders: list[str], **more: object) -> dict:
    known = {"failed": 0, "files": 0, "scope": "folder", "name": None, "reason": None, "file": None, "metric": None}
    course = {"value": None, "usual": [1.0, 3.0], "values": [2.0] * 40 + [None] * 20}
    around = {"kind_of_value": "number", "unit": "", "others": {"count": 0, "now": None, "lines": [], "middle": []}}
    around["others"].update(low=[], high=[])
    return {**known, **course, **around, "kind": kind, "folders": folders, **more}


def failures() -> dict:
    """Return the failed files of six hours, which began half an hour ago."""
    now = time.time()
    return {
        "times": [now - i * 360 for i in range(59, -1, -1)],
        "counts": [0] * 55 + [6, 3, 4, 3, 5],
        "failed_before": 0,
    }


FAILING = cause(
    "failing",
    HOSTS,
    scope="kin",
    processor="log_scan",
    metric="errors_per_1000",
    failed=21,
    files=50,
    reason="Line 1 is not valid UTF-8",
    failures=failures(),
    elsewhere={"group": "bern", "wrong": 0, "of": 2},
)
SILENT = cause(
    "silent", ["lugano_machine_1"], processor="vibration", metric="vibration_level", unit="mm/s", every=63.0, missing=29
)
STRANGE = cause(
    "drifting",
    ["geneva_line_3"],
    processor="sound_level",
    metric="loudness",
    unit="dB",
    value=-33.21,
    usual=[-25.6, -20.9],
    values=[-23.0] * 55 + [-33.21] * 5,
    before=-23.0,
    took=360.0,
    others={
        "count": 5,
        "now": [-24.4, -22.5],
        "lines": [[-24.0] * 60] * 5,
        "low": [],
        "high": [],
        "middle": [-24.0] * 60,
    },
)
MORE = [
    cause("silent", [f"bern_machine_{i}"], processor="vibration", metric="vibration_level") for i in (1, 2, 3, 4, 5)
]


def concerned(one: dict, body: dict) -> list[dict]:
    """Return the signals of a cause as the server names them: every one that is measured in its folders."""
    owners = {folder["key"]: (folder["processor"], folder["version"]) for folder in body["folders"]}
    own = {owners[key] for key in one["folders"] if key in owners}
    found = [
        {name: signal[name] for name in ("metric", "processor", "version")}
        for signal in body["signals"]
        if (signal["processor"], signal["version"]) in own
        and (one["kind"] != "drifting" or signal["metric"] == one["metric"])
    ]
    return sorted(found, key=lambda signal: signal["metric"] != one["metric"])


def places_of(rows: list[dict], metric: str, folders: list[str]) -> list[str]:
    return [row["folder"] for row in rows if row["metric"] == metric and row["folder"] in folders]


def with_causes(*causes: dict, also: Callable[[dict], None] | None = None, **load: object):
    def change(body: dict) -> None:
        since = time.time() - 1800  # from when it is asked: the tests may run for minutes
        states = {key: (one["kind"], one["metric"], since) for one in causes for key in one["folders"]}
        for folder in body["folders"]:
            folder["state"], folder["metric"], folder["since"] = states.get(folder["key"], ("well", None, None))
        body["attention"] = [{**one, "since": since, "signals": concerned(one, body)} for one in causes]
        places = {folder["key"]: (folder["processor"], folder["version"]) for folder in body["folders"]}
        for signal in body["signals"]:
            name = {key: signal[key] for key in ("metric", "processor", "version")}
            own = {
                key
                for one in body["attention"]
                if name in one["signals"]
                for key in one["folders"]
                if places[key] == (signal["processor"], signal["version"])
            }
            signal.update(wrong=len(own), since=since if own else None)
            if signal["kind"] == "number" and signal["value"] is not None:  # the demo is too young here to know
                signal["usual"] = signal["usual"] or sorted([signal["value"] * 0.5, signal["value"] * 1.5])
            elif signal["value"] is not None:
                signal["usual"] = [0.0, 1.0]
        body["load"].update({"behind_minutes": None, **load})
        if also:
            also(body)

    def of_a_signal(body: dict) -> None:
        body["affected"] = [
            {**one, "since": time.time() - 1800, "folders": keys, "metric": row["metric"], "version": row["version"]}
            for one in causes
            for row in {(row["metric"], row["version"]): row for row in body["rows"]}.values()
            if (keys := places_of(body["rows"], row["metric"], one["folders"]))
            and (one["kind"] != "drifting" or one["metric"] == row["metric"])
        ]

    def prepare(page: Page) -> None:
        answer_with(page, "**/api/signals?*", change)
        answer_with(page, "**/api/signals/values?*", of_a_signal)

    return prepare


@pytest.fixture
def center(open_page):
    """Return open(*causes): the control center over 48 folders."""

    def open_(
        *causes: dict,
        address: str = "#/control",
        load: dict | None = None,
        also: Callable[[dict], None] | None = None,
        **options: object,
    ) -> Page:
        prepare = with_causes(*causes, also=also, **(load or {}))
        page = open_page(address, prepare=prepare, watched=FACILITY.folders, **options)
        page.locator(".calm .signal").first.wait_for()
        return page

    return open_


def scrolls(page: Page) -> int:
    return page.evaluate("document.documentElement.scrollHeight - innerHeight")


def test_every_cause_says_how_much_compared_with_what_and_since_when(center) -> None:
    page = center(FAILING, SILENT, STRANGE)
    subjects = page.locator(".subject")

    expect(subjects).to_have_count(3)
    lead, second, third = (subjects.nth(i) for i in range(3))
    expect(lead.locator("h2")).to_have_text("Loudness Geneva, Line 3")
    expect(lead.locator(".subject-number")).to_have_text("\N{MINUS SIGN}33.2dB")
    expect(lead.locator(".subject-statement")).to_have_text(re.compile(r"^7\.6\sdB below usual since \d\d:\d\d$"))
    expect(lead.locator(".subject-facts dt")).to_have_text(["Before", "Change in 6 min", "5 others"])
    expect(second.locator("h2")).to_have_text("Errors per 1000 Zurich, 4 of 6")
    expect(second.locator(".subject-number")).to_have_text("42%")
    expect(second.locator(".whole")).to_have_text(re.compile(r"^21 of 50 files failed since \d\d:\d\d$"))
    expect(third.locator("h2")).to_have_text("Vibration level, Main frequency Lugano, Machine 1")
    expect(third.locator(".subject-number")).to_have_text(re.compile("^(29|30)min$"))


def test_a_course_says_its_scale_its_usual_range_and_how_far_the_value_is_outside(center) -> None:
    page = center(STRANGE)
    chart = page.locator(".is-hero .plot").first

    for text in (
        "dB",
        "Usually \N{MINUS SIGN}25.6 to \N{MINUS SIGN}20.9 dB",
        "\N{MINUS SIGN}30",
        "5 others",
        "7.6 dB",
        "now",
    ):
        expect(chart.locator("text").get_by_text(re.compile(f"^{text}$".replace(" ", r"\s"))).first).to_be_visible()


def test_a_cause_leads_to_its_page_and_escape_leads_back(center) -> None:
    page = center(FAILING, SILENT, STRANGE)

    page.locator(".subject").first.click()
    expect(page.locator("h1")).to_have_text("Loudness Geneva, Line 3")
    page.keyboard.press("Escape")
    expect(page.locator(".subject")).to_have_count(3)
    page.locator(".subject").nth(1).click()

    expect(page.locator("h1")).to_have_text("Errors per 1000 Zurich, 4 of 6")


def test_the_keyboard_goes_through_everything_and_opens_it(center) -> None:
    page = center(FAILING, STRANGE)

    page.keyboard.press("ArrowDown")
    page.keyboard.press("ArrowDown")
    expect(page.locator(".subject h2 a").nth(1)).to_be_focused()
    page.keyboard.press("ArrowDown")
    expect(page.locator("a.signal").first).to_be_focused()
    page.keyboard.press("ArrowUp")
    page.keyboard.press("ArrowUp")
    page.keyboard.press("Enter")

    expect(page.locator("h1")).to_have_text("Loudness Geneva, Line 3")


def test_the_large_number_reads_the_chart_where_the_pointer_is(center) -> None:
    page = center(STRANGE)
    number, statement = page.locator(".subject-number"), page.locator(".subject-statement")
    box = page.locator(".is-hero .plot").bounding_box()

    page.mouse.move(box["x"] + 40, box["y"] + box["height"] / 2)
    expect(number).to_have_text("\N{MINUS SIGN}23.0dB")
    expect(statement).to_have_text(re.compile(r"^\d\d:\d\d$"))
    page.mouse.move(box["x"] + 40, box["y"] - 60)
    expect(number).to_have_text("\N{MINUS SIGN}33.2dB")

    page.locator(".subject h2 a").focus()
    page.keyboard.press("Shift+ArrowLeft")
    expect(number).to_have_text("\N{MINUS SIGN}23.0dB")


def test_what_is_read_stays_when_the_page_is_drawn_again(open_page) -> None:
    clock = Clock()
    turns: list[int] = []

    def other(body: dict) -> None:
        turns.append(1)
        body["pace"]["now"] = float(len(turns))  # so that the next answer differs

    def prepare(page: Page) -> None:
        clock.install(page)
        with_causes(STRANGE, also=other)(page)

    page = open_page("#/control", prepare=prepare, watched=FACILITY.folders)
    number, drawn = page.locator(".subject-number"), page.locator(".pace dd").nth(1)
    page.locator(".subject h2 a").focus()
    page.keyboard.press("Shift+ArrowLeft")
    expect(number).to_have_text("\N{MINUS SIGN}23.0dB")
    before = drawn.inner_text()

    clock.next_refresh()
    expect(drawn).not_to_have_text(before)
    expect(number).to_have_text("\N{MINUS SIGN}23.0dB")

    page.locator(".subject h2 a").blur()
    expect(number).to_have_text("\N{MINUS SIGN}33.2dB")
    box = page.locator(".is-hero .plot").bounding_box()
    page.mouse.move(box["x"] + 40, box["y"] + box["height"] / 2)
    before = drawn.inner_text()
    clock.next_refresh()
    expect(drawn).not_to_have_text(before)
    expect(number).to_have_text("\N{MINUS SIGN}23.0dB")


def test_a_failure_is_shown_by_the_file_with_the_line_marked(center) -> None:
    page = center()  # the demo has a failing group of its own
    failed = page.evaluate("fetch('/api/files?state=failed&processor=log_scan&limit=1').then((one) => one.json())")
    page = center({**FAILING, "file": failed["files"][0]})

    expect(page.locator(".evidence li.is-wrong")).to_be_visible()
    expect(page.locator(".evidence-head")).to_contain_text("Line 1 is not valid UTF-8")


def test_only_what_is_irregular_has_its_colour(center) -> None:
    page = center(FAILING, STRANGE, scheme="dark")

    lit = page.evaluate(
        """() => [...document.querySelectorAll("body *")].filter((one) => one.checkVisibility()
             && [...one.childNodes].some((child) => child.nodeType === 3 && child.data.trim())
             && getComputedStyle(one)[one.namespaceURI.endsWith("svg") ? "fill" : "color"] === "rgb(229, 115, 138)")
             .map((one) => one.textContent.replace(/\\d\\d:\\d\\d/, "time").replaceAll("\\u00a0", " "))"""
    )

    assert lit == ["\N{MINUS SIGN}33.2dB", "dB", "7.6 dB", "time", "42%", "%", "5 files", "time"]


def test_what_is_as_usual_stands_beside_it_with_its_usual_range(center) -> None:
    page = center(STRANGE)
    rows = page.locator(".calm a.signal")

    expect(rows).to_have_count(10)  # all but the one that is irregular
    expect(page.locator(".calm-head")).to_have_text("As usual 106 husuallynow")
    row = rows.filter(has_text="Vibration level")
    expect(row.locator(".signal-value")).to_have_text(re.compile(r"^2\.\d+mm/s$"))
    expect(row.locator(".spark text")).to_have_text([re.compile(r"^3\.\d$"), re.compile(r"^1\.\d$")])
    row.click()
    expect(page.locator("h1")).to_have_text("Vibration level 10 places")


ZURICH = cause(
    "silent",
    [*(f"zurich_host_{i}" for i in range(1, 7)), *(f"zurich_tray_{i}" for i in (1, 2, 3))],
    scope="group",
    name="zurich",
    metric="errors_per_1000",
)


def test_every_signal_is_named_or_counted(center) -> None:
    for causes in ((), (STRANGE,), (FAILING, SILENT, STRANGE), (ZURICH,), (ZURICH, STRANGE)):
        page = center(*causes)
        named = 0
        for title in page.locator(".subject h2 a").all_inner_texts():
            more = re.search(r"and (\d+) more$", title)
            named += 1 + int(more[1]) if more else len(title.split(", "))
        assert named + page.locator(".calm a.signal").count() == 11, causes
        page.context.close()


def test_a_cause_of_a_whole_group_says_what_and_where(center) -> None:
    drift = {**STRANGE, "folders": [f"geneva_line_{i}" for i in (1, 2, 3, 4)], "scope": "group", "name": "geneva"}

    expect(center(drift).locator("h2").first).to_have_text(re.compile("^Loudness Geneva, 4 of "))


def test_a_value_outside_of_its_range_is_not_called_usual(center) -> None:
    def low(body: dict) -> None:
        one = next(signal for signal in body["signals"] if signal["metric"] == "in_focus")
        one.update(usual=[0.55, 1.0], values=[0.9] * 59 + [0.1])  # a share is never a cause of its own

    page = center(also=low)

    first = page.locator(".calm a.signal").first
    expect(first).to_contain_text("In focus")
    expect(first.locator("em")).to_have_text("below usual")
    expect(page.locator(".calm-head h2")).to_have_text("As usual 10")


def test_an_old_value_says_when_it_was_measured_and_none_is_a_dash(center) -> None:
    def pause(body: dict) -> None:
        for signal in body["signals"]:
            signal["values"] = [None] * 60 if signal["metric"] == "sharpness" else [1.0] * 30 + [None] * 30
            signal["usual"] = [0.5, 1.5]

    page = center(also=pause)

    expect(page.locator(".calm a.signal").filter(has_text="Sharpness").locator(".signal-value")).to_have_text(UNKNOWN)
    expect(page.locator(".calm a.signal").filter(has_text="Blob count").locator("em")).to_have_text(
        re.compile(r"^at \d\d:\d\d$")
    )


def test_whoever_cannot_see_the_page_hears_what_is_wrong(open_page) -> None:
    page = open_page("#/signals", prepare=with_causes(FAILING), watched=FACILITY.folders)

    one = page.locator("a.signal").first
    expect(one).to_have_accessible_name(re.compile("^Errors per 1000, Zurich, 4 of 6, 42 % fail, .*, usually"))


def test_causes_without_room_stand_short_below_and_the_rest_is_counted(center) -> None:
    page = center(FAILING, STRANGE, SILENT, *MORE)

    expect(page.locator(".subject")).to_have_count(3)
    expect(page.locator(".further a")).to_have_count(4)
    expect(page.locator(".further a").last).to_contain_text("2 more")
    page.locator(".further a").first.click()
    expect(page.locator("h1")).to_have_text("Vibration level Bern, Machine 1")


def test_while_all_is_well_every_signal_has_a_large_chart(center) -> None:
    page = center()

    expect(page.locator(".subject")).to_have_count(0)
    expect(page.locator(".calm a.signal")).to_have_count(11)
    assert page.locator(".calm .spark").first.bounding_box()["width"] > 300
    expect(page.locator(".hot")).to_have_count(0)


def test_the_machine_says_what_it_does_now_and_did_before(center) -> None:
    pace = center(STRANGE).locator(".pace")

    expect(pace.locator("dt")).to_have_text(["Files per minute", "Failed per hour", "Places as usual"])
    expect(pace.locator(".before").first).to_have_text(re.compile(r"^before \d"))
    expect(pace.locator("dd").last).to_have_text("47 of 48")


def test_the_machine_that_falls_behind_stands_above_everything(center) -> None:
    page = center(FAILING, load={"waiting": 420, "behind_minutes": 12.2})

    expect(page.locator(".machine")).to_have_text("12 min behindAll files420 files waiting")
    expect(page.locator(".pace")).to_contain_text("Waiting files420")

    page = center(FAILING, load={"waiting": 5000, "is_stuck": True})
    expect(page.locator(".machine")).to_have_text("Nothing finishedAll files5,000 files waiting for 10 min")
    assert scrolls(page) == 0


@pytest.mark.parametrize("size", SIZES)
def test_it_fits_on_one_screen_and_nothing_is_cut_off(center, size: tuple[int, int]) -> None:
    for causes in ((), (FAILING,), (FAILING, STRANGE), (FAILING, SILENT, STRANGE), (FAILING, SILENT, STRANGE, *MORE)):
        page = center(*causes)
        page.set_viewport_size({"width": size[0], "height": size[1]})
        page.wait_for_timeout(200)

        assert scrolls(page) == 0, len(causes)
        assert page.evaluate(OUTSIDE) == [], len(causes)
        rows = page.locator(".calm a.signal:not(.is-all)").count()
        assert rows >= 4
        page.context.close()


# What is larger than the part of the page it belongs to, or lies on its neighbour.
OUTSIDE = """() => {
  const box = (one) => one.getBoundingClientRect();
  const all = (names) => [...document.querySelectorAll(names)].filter((one) => one.checkVisibility());
  const main = box(document.querySelector("main"));
  const out = all(".subject, .signals > li, .pace, .further a, .subject-read > *")
    .filter((one) => box(one).right > main.right + 1 || box(one).bottom > main.bottom + 1);
  const small = all(".subject > .plot").filter((one) => box(one).height < 50);
  const covered = all(".subject-read").filter((one) => {
    const parts = [...one.children].filter((part) => part.checkVisibility());
    const isOver = parts.some((part, i) => i && box(parts[i - 1]).right > box(part).left + 1);
    return isOver || one.scrollWidth > one.clientWidth + 1;
  });
  const [last, pace] = [all(".signals > li").at(-1), all(".pace")[0]];
  const isLong = last && pace && box(last).bottom > box(pace).top + 1;
  return [
    ...out.map((one) => one.className),
    ...small.map(() => "a chart without room"),
    ...covered.map((one) => `words on words: ${one.textContent}`),
    ...(isLong ? ["the list lies on the figures"] : []),
  ];
}"""


def test_two_thousand_folders_stay_one_screen(open_page) -> None:
    def grow(body: dict) -> None:
        signal, folder = body["signals"][0], body["folders"][0]
        body["signals"] = [
            {**signal, "wrong": 0, "metric": f"metric_{i}", "processor": f"check_{i}"} for i in range(30)
        ]
        body["folders"] = [
            {**folder, "key": f"s{i}", "group": f"site_{i % 20}", "processor": f"check_{i % 30}"} for i in range(2000)
        ]
        body["attention"] = []

    page = open_page("#/control", prepare=lambda page: answer_with(page, "**/api/signals?*", grow))
    expect(page.locator(".calm .is-all")).to_have_text(re.compile(r"^\d+ more$"))
    assert scrolls(page) == 0

    def strange(body: dict) -> None:
        grow(body)
        body["attention"] = [{**STRANGE, "since": time.time() - 1800, "folders": ["s1"], "signals": []}]

    page = open_page("#/control", prepare=lambda page: answer_with(page, "**/api/signals?*", strange))
    shown = page.locator(".calm a.signal:not(.is-all)").count()
    assert shown < 30
    expect(page.locator(".calm .is-all")).to_have_text(f"{30 - shown} more")
    assert scrolls(page) == 0


def test_a_phone_shows_every_cause_before_the_bar_at_the_bottom(center) -> None:
    page = center(FAILING, SILENT, STRANGE, width=390)
    page.set_viewport_size({"width": 390, "height": 844})
    bar = page.locator(".dock").bounding_box()["y"]

    last = page.locator(".subject").last.bounding_box()
    assert last["y"] + last["height"] <= bar
    expect(page.locator(".brief")).to_have_text(re.compile(r"^21 of 50 failed since"))
    expect(page.locator(".calm a.signal")).to_have_count(7)
    page.get_by_role("navigation", name="Main").get_by_role("link", name="Signals").click()
    expect(page.locator("h1")).to_have_text("Signals")


@pytest.mark.parametrize("width", [390, 1100, 1280, 1920])
def test_the_words_in_a_chart_have_room_at_every_time_of_the_day(open_page, width: int) -> None:
    """Where a round time stands on the axis changes with the clock, so one look says little."""
    page = open_page("#/system", width=width, watched=FACILITY.folders)
    collisions = []
    for minutes in range(0, 240, 20):

        def later(body: dict, seconds: int = minutes * 60) -> None:
            body["times"] = [at + seconds for at in body["times"]]
            for one in body["attention"]:
                one["since"] = one["since"] and one["since"] + seconds
                if "failures" in one:
                    one["failures"]["times"] = [at + seconds for at in one["failures"]["times"]]

        page.unroute_all(behavior="wait")
        answer_with(page, "**/api/signals?*", later)
        page.evaluate("location.hash = '#/system'")
        expect(page.locator("h1")).to_have_text("System")
        page.evaluate("location.hash = '#/control'")
        page.locator(".subject .rule").last.wait_for(state="attached")
        collisions += [(minutes, *pair) for pair in page.evaluate(OVERLAPS)]

    assert collisions == []


# Two texts of one chart that cover each other.
OVERLAPS = """() => [...document.querySelectorAll(".plot")].flatMap((plot) => {
  const all = [...plot.querySelectorAll("text")].map((one) => [one.textContent, one.getBoundingClientRect()]);
  const isOver = (one, other) => one.left < other.right && other.left < one.right
    && one.top + 3 < other.bottom - 3 && other.top + 3 < one.bottom - 3;
  return all.flatMap(([a, one], i) => all.slice(i + 1).filter(([, other]) => one.width && isOver(one, other))
    .map(([b]) => [a, b]));
})"""


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_every_text_is_readable(center, scheme: str) -> None:
    ratio, text = center(FAILING, SILENT, STRANGE, scheme=scheme).evaluate(CONTRAST)

    assert ratio >= 4.5, text


@pytest.mark.parametrize("width", [320, 390, 900, 1100])
def test_nothing_sticks_out(center, width: int) -> None:
    page = center(FAILING, SILENT, STRANGE, width=width)

    assert page.evaluate("document.documentElement.scrollWidth") <= width


def test_unknown_measurements_are_said_beside_a_cause(open_page) -> None:
    def forget(body: dict) -> None:
        cause = {**STRANGE, "since": time.time() - 1800, "folders": [body["folders"][0]["key"]], "signals": []}
        body.update(complete=False, signals=[], attention=[cause])

    page = open_page("#/control", prepare=lambda page: answer_with(page, "**/api/signals?*", forget))

    expect(page.locator(".subject")).to_have_count(1)
    expect(page.locator(".calm").get_by_role("status")).to_have_text(re.compile("^What was measured is unknown"))
    expect(page.get_by_role("heading", name="Signals 0")).to_have_count(0)
