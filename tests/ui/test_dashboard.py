"""The dashboard in a real browser, with made-up data."""

from __future__ import annotations

import re

import pytest

pytest.importorskip("playwright")

from playwright.sync_api import expect

BLOB_COUNT = "#/metrics?metric=blob_count&processor=blob_detection&version=1.0.0"
UNKNOWN = "\N{EN DASH}"
PAGES = ["#/overview", "#/tasks", "#/metrics", BLOB_COUNT, "#/processors", "#/system"]


@pytest.mark.req("AC-UI-1.1")
def test_unreachable_services_show_unknown_figures(open_page) -> None:
    page = open_page("#/overview", state="down")

    assert page.locator(".figures dd").all_inner_texts() == [UNKNOWN] * 4
    expect(page.get_by_text("Prometheus does not answer")).to_be_visible()
    expect(page.locator("#health")).to_have_text("3 services are down")


def test_new_installation_says_what_to_do(open_page) -> None:
    expect(open_page("#/overview", state="empty").get_by_text("Put a file into one of the watched")).to_be_visible()


@pytest.mark.req("AC-UI-2.1")
def test_old_address_opens_the_new_page(open_page) -> None:
    page = open_page("#artifacts-browser")

    expect(page.locator("h1")).to_have_text("Tasks")
    expect(page.locator(".pages [aria-current]")).to_have_text("Tasks")


@pytest.mark.req("AC-UI-2.3")
@pytest.mark.parametrize("address", PAGES)
def test_no_sideways_scrolling_on_a_phone(open_page, address: str) -> None:
    page = open_page(address, width=390)

    assert page.evaluate("document.documentElement.scrollWidth") <= 390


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
