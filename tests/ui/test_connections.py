"""What is connected to what, and how the stations compare."""

from __future__ import annotations

import re

import pytest

pytest.importorskip("playwright")

from playwright.sync_api import Locator, Page, expect

from tests.ui.test_dashboard import CONTRAST, answer_with
from tools.demo_facility import FACILITY

EDGES = "#/metrics?metric=edge_density&processor=edge_detection&version=1.0.0&range=1h"
SHARPNESS = "#/metrics?metric=sharpness&processor=image_quality&version=1.0.0&range=1h"
ADDRESSES = ["#/connections", "#/connections?by=processor&name=edge_detection", EDGES]


def names(page: Page) -> Locator:
    return page.locator(".browse-list a")


def routes(page: Page) -> Locator:
    return page.locator(".route")


def belongs(page: Page, kind: str) -> Locator:
    return page.locator(".belongs > div").filter(has=page.locator("dt", has_text=re.compile(f"^{kind}s?$")))


def test_a_line_says_which_devices_processors_and_metrics_belong_to_it(open_page) -> None:
    page = open_page("#/connections", stations=FACILITY.stations)
    expect(names(page)).to_have_count(6)

    names(page).filter(has_text="Packaging").click()

    expect(page.locator(".browse-detail h2")).to_have_text("Packaging")
    expect(belongs(page, "Device")).to_contain_text("192.0.2.20")
    expect(belongs(page, "Processor").get_by_role("link")).to_have_text(["Image quality 5", "Blob detection 3"])
    expect(belongs(page, "Metric")).to_contain_text("Sharpness")
    expect(routes(page)).to_have_count(8)
    count = routes(page).filter(has_text="Count 1")
    for text in ("/data/count_1", "Blob detection"):
        expect(count).to_contain_text(text)


def test_every_name_leads_on_and_back_again_without_loading(open_page) -> None:
    page = open_page("#/connections?by=line&name=welding", stations=FACILITY.stations)
    page.wait_for_load_state("networkidle")
    asked: list[str] = []
    page.on("request", lambda request: asked.append(request.url))
    title, tab = page.locator(".browse-detail h2"), page.locator(".tabs [aria-current]")

    belongs(page, "Processor").get_by_role("link", name="Edge detection").click()
    expect(title).to_have_text("Edge detection")
    expect(tab).to_have_text("Processors")
    expect(page.locator(".browse-list [aria-current]")).to_contain_text("Edge detection")

    belongs(page, "Metric").get_by_role("link", name="Sharpness").click()
    expect(title).to_have_text("Sharpness")
    expect(belongs(page, "Processor").get_by_role("link")).to_have_count(2)
    expect(routes(page)).to_have_count(20)

    page.go_back()
    expect(title).to_have_text("Edge detection")
    page.go_back()
    expect(title).to_have_text("Welding")
    assert not [url for url in asked if "/api/setup" in url or "/api/stations" in url]


def test_the_list_stays_the_same_whatever_is_chosen(open_page) -> None:
    page = open_page("#/connections?by=processor", stations=FACILITY.stations)
    before = names(page).all_inner_texts()

    names(page).last.click()

    expect(names(page).last).to_have_attribute("aria-current", "true")
    assert names(page).all_inner_texts() == before


def test_typing_narrows_the_names_and_the_field_keeps_the_focus(open_page) -> None:
    page = open_page("#/connections", stations=FACILITY.stations)
    field = page.get_by_role("searchbox", name="Filter")
    field.focus()

    page.keyboard.type("seam_5 weld", delay=40)

    expect(field).to_have_value("seam_5 weld")
    expect(field).to_be_focused()
    expect(names(page)).to_have_count(1)
    expect(routes(page)).to_have_count(1)
    expect(routes(page)).to_contain_text("Seam 5")


def test_a_row_leads_to_its_station_and_a_metric_to_its_comparison(open_page) -> None:
    page = open_page("#/connections?by=metric&name=edge_density", stations=FACILITY.stations)
    box = routes(page).filter(has_text="Seam 5").bounding_box()
    page.mouse.click(box["x"] + box["width"] - 4, box["y"] + 6)
    expect(page.locator("h1")).to_have_text("Seam 5")
    page.go_back()

    page.get_by_role("link", name="Compare stations").click()

    expect(page.locator("h1")).to_have_text("Edge density")
    expect(page.locator("a.compared")).to_have_count(10)


def test_hundreds_of_folders_and_dozens_of_processors_stay_usable(open_page) -> None:
    lines, processors, folders = 25, 30, 400

    def grow(body: dict) -> None:
        if "stations" in body:
            one = body["stations"][0]
            body["stations"] = [
                {**one, "key": f"s{i}", "group": f"line_{i % lines}", "processor": f"check_{i % processors}"}
                for i in range(folders)
            ]
        elif "folders" in body:
            body["folders"] = [{**body["folders"][0], "key": f"s{i}"} for i in range(folders)]

    page = open_page("#/overview")
    answer_with(page, "**/api/stations?*", grow)
    answer_with(page, "**/api/setup", grow)
    page.evaluate("location.hash = '#/connections?by=processor&name=check_29'")

    expect(names(page)).to_have_count(processors)
    expect(names(page).first).to_contain_text("Check 0")
    expect(names(page).nth(9)).to_contain_text("Check 9")  # and not check 17
    assert page.locator(".browse-list").bounding_box()["height"] < 800, "the list scrolls on its own"
    page.get_by_role("link", name="Devices", exact=True).click()
    expect(routes(page)).to_have_count(100)
    page.get_by_role("link", name="Show all 400").click()
    expect(routes(page)).to_have_count(folders)
    assert page.evaluate("document.documentElement.scrollWidth") <= 1280


def test_a_phone_shows_first_the_list_and_then_the_chosen_name(open_page) -> None:
    page = open_page("#/connections", width=390, stations=FACILITY.stations)
    expect(page.locator(".browse-detail")).to_be_hidden()

    names(page).filter(has_text="Welding").click()

    expect(page.locator(".browse-detail h2")).to_be_visible()
    expect(page.locator(".browse-list")).to_be_hidden()
    page.locator(".browse-back a").click()
    expect(page.locator(".browse-list")).to_be_visible()


def test_stations_stand_on_one_scale_and_the_odd_one_is_marked(open_page) -> None:
    page = open_page(EDGES, stations=FACILITY.stations)
    rows = page.locator("a.compared")
    expect(rows).to_have_count(10)

    odd = rows.filter(has=page.locator(".needs"))
    expect(odd).to_have_count(1)
    expect(odd).to_contain_text("Seam 5")
    expect(odd).to_contain_text("+")
    odd.click()

    expect(page.locator("h1")).to_have_text("Seam 5")
    panel = page.get_by_role("region", name="Edge density")
    expect(panel).to_contain_text("To the median of all")
    expect(panel.locator(".needs")).to_have_count(1)


def test_the_same_metric_of_another_processor_is_a_group_of_its_own(open_page) -> None:
    page = open_page(SHARPNESS, stations=FACILITY.stations)
    groups = page.locator(".comparison > section")

    expect(groups).to_have_count(2)
    expect(groups.first.locator("h3")).to_contain_text("Image quality")  # the one that was opened
    expect(groups.last.locator("h3")).to_contain_text("Edge detection")
    scales = [group.locator(".scale-of-values").inner_text() for group in groups.all()]
    assert scales[0] == scales[1]


def test_categories_are_compared_by_their_shares(open_page) -> None:
    address = "#/metrics?metric=shape&processor=contour_analysis&version=1.0.0&range=1h"
    page = open_page(address, stations=FACILITY.stations)

    expect(page.locator(".compared-names")).to_contain_text("Round")
    expect(page.locator("a.compared")).to_have_count(6)


@pytest.mark.parametrize("width", [320, 390, 1100, 1280])
@pytest.mark.parametrize("address", ADDRESSES)
def test_nothing_sticks_out(open_page, address: str, width: int) -> None:
    page = open_page(address, width=width, stations=FACILITY.stations)

    assert page.evaluate("document.documentElement.scrollWidth") <= width


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("address", ADDRESSES)
def test_every_text_is_readable(open_page, address: str, scheme: str) -> None:
    ratio, text = open_page(address, scheme=scheme, stations=FACILITY.stations).evaluate(CONTRAST)

    assert ratio >= 4.5, text
