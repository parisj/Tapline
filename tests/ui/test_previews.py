"""Files that are no pictures: a table, a text and a sound look like what they are."""

from __future__ import annotations

import json

import pytest

pytest.importorskip("playwright")

from playwright.sync_api import Page, Route, expect

FILES = {"export_1.csv": None, "host_7.log": "Line 2 is not valid UTF-8", "call_3.wav": None, "report.pdf": None}
FOUND = {
    "export_1.csv": {"kind": "table", "columns": ["time", "value"], "first": 1, "mark": None, "rows": [["1", "2.5"]]},
    "host_7.log": {"kind": "text", "first": 1, "mark": 2, "lines": ["fine", "<b>\ufffd\ufffd</b>", "fine"]},
    "call_3.wav": {"kind": "sound", "seconds": 2, "curve": [[-0.5, 0.4], [-0.2, 0.3], [-0.9, 0.8]]},
}


def described(name: str) -> dict:
    error = FILES[name]
    return {
        "task_id": name,
        "name": name,
        "state": "failed" if error else "done",
        "error": error,
        "at": "2026-01-31T12:00:00+00:00",
        "artifacts": [],
        "processor_name": "any",
        "processor_version": "1.0.0",
        "folder": "any",
        "duration_ms": None if error else 12.0,
    }


def with_files(page: Page) -> None:
    def answer(route: Route) -> None:
        name = route.request.url.split("/api/files/")[-1].split("?")[0].split("/")[0]
        if "/api/files?" in route.request.url:
            body: object = {"files": [described(one) for one in FILES], "complete": True}
        elif "/preview" not in route.request.url:
            body = described(name)
        elif name not in FOUND:
            route.fulfill(status=404, json={"error": "none"})
            return
        else:
            body = FOUND[name]
        route.fulfill(body=json.dumps(body), content_type="application/json")

    page.route("**/api/files**", answer)


def test_every_kind_of_file_is_drawn_in_the_list(open_page) -> None:
    page = open_page("#/files", prepare=with_files)
    rows = page.locator(".files li")

    expect(rows.nth(0).locator(".drawing.table text")).to_have_text(["time", "value", "1", "2.5"])
    expect(rows.nth(1).locator(".drawing .wrong")).to_have_text("<b>\ufffd\ufffd</b>")
    expect(rows.nth(2).locator(".drawing.sound path")).to_have_count(1)
    expect(rows.nth(3).locator(".document svg")).to_be_visible()


def test_the_open_file_is_drawn_large(open_page) -> None:
    page = open_page("#/files?file=host_7.log", prepare=with_files)
    stage = page.locator("#inspector .stage")

    expect(stage).to_have_accessible_name("The file host_7.log")
    expect(stage.locator(".wrong")).to_be_visible()
    page.keyboard.press("ArrowDown")
    expect(page.locator("#inspector .stage .body-of-file")).to_be_visible()
    page.keyboard.press("ArrowDown")
    expect(page.locator("#inspector h2")).to_have_text("report.pdf")
    expect(page.locator("#inspector .stage")).to_have_count(0)
