"""What is connected to what, and how the stations compare."""

from __future__ import annotations

import pytest

pytest.importorskip("playwright")

from playwright.sync_api import Page, expect

from tests.ui.test_dashboard import CONTRAST
from tools.demo_facility import FACILITY

EDGES = "#/metrics?metric=edge_density&processor=edge_detection&version=1.0.0&range=1h"
SHARPNESS = "#/metrics?metric=sharpness&processor=image_quality&version=1.0.0&range=1h"
ADDRESSES = ["#/connections", "#/connections?open=welding", EDGES]


def place(page: Page, name: str):
    return page.locator(f'[data-place="{name}"]')


def test_every_line_leads_to_its_processors_and_these_to_their_measurements(open_page) -> None:
    page = open_page("#/connections", stations=FACILITY.stations)
    page.locator(".wires path").first.wait_for(state="attached")

    expect(page.locator("section[aria-label=Folders] li")).to_have_count(6)
    expect(place(page, "line packaging")).to_contain_text("8 folders on 192.0.2.20")
    expect(place(page, "line welding")).to_contain_text("8 folders on this machine")
    expect(page.locator('.wires [data-from="line welding"]')).to_have_count(2)
    expect(page.locator('.wires [data-from="processor image_quality"]')).to_have_count(2)


def test_what_belongs_to_a_processor_stands_out(open_page) -> None:
    page = open_page("#/connections", stations=FACILITY.stations)
    page.locator(".wires path").first.wait_for(state="attached")

    place(page, "processor contour_analysis").locator(".node").hover()

    lit = {one.get_attribute("data-place") for one in page.locator("[data-place].is-on").all()}
    assert lit == {
        "processor contour_analysis",
        "line incoming_goods",
        "line assembly",
        "metric contour_analysis 1.0.0 shape",
    }


def test_a_line_opens_to_its_folders_and_a_folder_leads_to_its_station(open_page) -> None:
    page = open_page("#/connections", stations=FACILITY.stations)
    page.get_by_role("link", name="Welding").click()
    folder = place(page, "folder welding_seam_5")

    expect(folder).to_contain_text("input/welding/seam_5")
    expect(page.locator('.wires [data-from="folder welding_seam_5"]')).to_have_count(1)
    folder.get_by_role("link").click()

    expect(page.locator("h1")).to_have_text("Seam 5")


def test_few_folders_are_shown_one_by_one(open_page) -> None:
    page = open_page("#/connections")

    expect(page.locator('[data-place^="folder"]')).to_have_count(5)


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
