"""What is connected to what, and how the stations compare."""

from __future__ import annotations

import pytest

pytest.importorskip("playwright")

from playwright.sync_api import Locator, Page, expect

from tests.ui.test_dashboard import CONTRAST, answer_with
from tools.demo_facility import FACILITY

EDGES = "#/metrics?metric=edge_density&processor=edge_detection&version=1.0.0&range=1h"
SHARPNESS = "#/metrics?metric=sharpness&processor=image_quality&version=1.0.0&range=1h"
ADDRESSES = ["#/connections", "#/connections?line=welding", EDGES]


def facet(page: Page, name: str) -> Locator:
    return page.get_by_role("group", name=name, exact=True)


def routes(page: Page) -> Locator:
    return page.locator(".route:not(.route-names)")


def test_every_folder_says_where_it_is_and_where_it_goes(open_page) -> None:
    page = open_page("#/connections", stations=FACILITY.stations)
    expect(routes(page)).to_have_count(48)

    count = routes(page).filter(has_text="Count 1")
    for text in ("Packaging", "192.0.2.20", "/data/count_1", "Blob detection", "Centroid"):
        expect(count).to_contain_text(text)


def test_a_choice_narrows_everything_that_is_connected_and_nothing_is_loaded_again(open_page) -> None:
    page = open_page("#/connections", stations=FACILITY.stations)
    page.wait_for_load_state("networkidle")
    asked: list[str] = []
    page.on("request", lambda request: asked.append(request.url))

    facet(page, "Metric").get_by_role("link", name="Sharpness").click()

    expect(facet(page, "Processor").get_by_role("link")).to_have_text(["Image quality10", "Edge detection10"])
    expect(page.locator(".routes-about")).to_contain_text("20 of 48 folders")
    facet(page, "Line").get_by_role("link", name="Welding").click()
    expect(routes(page)).to_have_count(6)
    expect(facet(page, "Line").get_by_role("link")).to_have_count(5)  # the others can still be chosen
    assert not [url for url in asked if "/api/setup" in url or "/api/stations" in url]

    facet(page, "Line").get_by_role("link", name="Welding").click()
    expect(routes(page)).to_have_count(20)
    page.get_by_role("link", name="Show all").click()
    expect(routes(page)).to_have_count(48)


def test_typing_narrows_the_folders_and_the_field_keeps_the_focus(open_page) -> None:
    page = open_page("#/connections", stations=FACILITY.stations)
    field = page.get_by_role("searchbox", name="Filter")
    field.focus()

    page.keyboard.type("seam_5 weld", delay=40)

    expect(field).to_have_value("seam_5 weld")
    expect(field).to_be_focused()
    expect(routes(page)).to_have_count(1)
    expect(routes(page)).to_contain_text("Seam 5")


def test_a_row_leads_to_its_station_and_its_processor_to_the_page_of_that(open_page) -> None:
    page = open_page("#/connections?line=welding", stations=FACILITY.stations)
    box = routes(page).filter(has_text="Seam 5").bounding_box()
    page.mouse.click(box["x"] + box["width"] - 4, box["y"] + 6)
    expect(page.locator("h1")).to_have_text("Seam 5")
    page.go_back()

    routes(page).first.get_by_role("link", name="Edge detection").click()

    expect(page.locator("h1")).to_have_text("Edge detection")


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
    page.evaluate("location.hash = '#/connections'")

    expect(facet(page, "Processor").get_by_role("link")).to_have_count(processors)
    expect(routes(page)).to_have_count(100)
    lists = page.locator(".facets").bounding_box()
    assert lists["height"] < 450, "the lists scroll and do not push the folders away"
    assert page.evaluate("document.documentElement.scrollWidth") <= 1280
    page.get_by_role("link", name="Show all 400").click()
    expect(routes(page)).to_have_count(folders)


def test_a_phone_chooses_from_menus(open_page) -> None:
    page = open_page("#/connections", width=390, stations=FACILITY.stations)
    expect(page.locator(".facets")).to_be_hidden()

    page.locator("#facet-processor").select_option("contour_analysis")

    expect(routes(page)).to_have_count(6)
    assert "processor=contour_analysis" in page.url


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
