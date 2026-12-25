"""What is connected to what, and how the stations compare."""

from __future__ import annotations

import re

import pytest

pytest.importorskip("playwright")

from playwright.sync_api import Locator, Page, expect

from tests.ui.test_dashboard import CONTRAST
from tools.demo_facility import FACILITY

EDGES = "#/metrics?metric=edge_density&processor=edge_detection&version=1.0.0&range=1h"
SHARPNESS = "#/metrics?metric=sharpness&processor=image_quality&version=1.0.0&range=1h"
ADDRESSES = ["#/connections", "#/connections?open=welding", EDGES]


def row(page: Page, name: str) -> Locator:
    return page.locator(".matrix tbody tr").filter(has=page.get_by_role("link", name=name, exact=True))


def test_a_line_shows_how_many_folders_go_to_which_processor(open_page) -> None:
    page = open_page("#/connections", stations=FACILITY.stations)

    expect(page.locator(".matrix tbody tr")).to_have_count(6)
    expect(row(page, "Packaging")).to_contain_text("192.0.2.20")
    welding = row(page, "Welding")
    expect(welding).to_contain_text("This machine")
    expect(welding.locator(".meets")).to_have_text(["2", "6"])
    expect(welding.get_by_role("img", name=re.compile("^6 folders to Edge detection"))).to_be_visible()


def test_a_number_stands_below_its_processor_and_what_that_measures(open_page) -> None:
    page = open_page("#/connections", stations=FACILITY.stations)
    head = page.locator(".matrix thead th").filter(has_text="Contour analysis")
    expect(head.get_by_role("link", name="Shape")).to_be_visible()

    number = row(page, "Assembly").get_by_role("img", name=re.compile("Contour analysis")).bounding_box()
    above = head.bounding_box()

    assert above["x"] < number["x"] < above["x"] + above["width"]


def test_a_line_opens_to_its_folders_and_a_folder_leads_to_its_station(open_page) -> None:
    page = open_page("#/connections", stations=FACILITY.stations)
    page.get_by_role("link", name="Welding", exact=True).click()
    folder = row(page, "Seam 5")

    expect(folder).to_contain_text("input/welding/seam_5")
    expect(folder.get_by_role("img", name="Edge detection")).to_be_visible()
    folder.get_by_role("link").click()

    expect(page.locator("h1")).to_have_text("Seam 5")


def test_few_folders_are_shown_one_by_one(open_page) -> None:
    page = open_page("#/connections")

    expect(page.locator(".matrix tbody tr")).to_have_count(5)
    expect(page.locator(".meets.is-one")).to_have_count(5)


def test_a_phone_names_the_processors_below_each_line(open_page) -> None:
    page = open_page("#/connections", width=390, stations=FACILITY.stations)
    meets = row(page, "Press shop").locator(".meets").first

    expect(page.locator(".matrix thead")).to_be_hidden()
    assert "Histogram analysis" in meets.evaluate("(one) => getComputedStyle(one, '::after').content")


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
