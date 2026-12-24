"""The page about the integrity of what is stored, with every state it can report."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

import pytest

pytest.importorskip("playwright")

from playwright.sync_api import Page, expect

if TYPE_CHECKING:
    from collections.abc import Callable

HASH = "ab" * 32
TASK = "c" * 64
AT = "2026-12-24T01:00:00+00:00"


def _answer(**changed: dict[str, Any]) -> dict[str, Any]:
    answer: dict[str, dict[str, Any]] = {
        "files": {
            "status": "valid",
            "files": 480,
            "checked": 480,
            "bytes": 2048,
            "waiting": 0,
            "oldest_check_at": AT,
            "newest_check_at": AT,
            "problems": [],
            "recent": [
                {
                    "name": "report.json",
                    "task_id": TASK,
                    "processor_name": "blob_detection",
                    "hash": HASH,
                    "size": 83,
                    "stored_at": AT,
                    "checked_at": AT,
                    "matches": True,
                },
            ],
        },
        "events": {
            "status": "valid",
            "events": 1204,
            "old_events": 0,
            "missing_events": 0,
            "waiting": 0,
            "newest_at": AT,
            "newest_sequence": 1204,
            "newest_hash": HASH,
            "problems": [],
        },
        "changes": {
            "status": "valid",
            "entries": 12,
            "old_entries": 0,
            "newest_at": AT,
            "newest_hash": HASH,
            "problems": [],
        },
    }
    for part, values in changed.items():
        answer[part].update(values)
    return answer


@pytest.fixture
def security(open_page) -> Callable[..., Page]:
    def show(**changed: dict[str, Any]) -> Page:
        def prepare(page: Page) -> None:
            page.route("**/api/integrity*", lambda route: route.fulfill(json=_answer(**changed)))

        page: Page = open_page("#/security", prepare=prepare)
        return page

    return show


def test_each_part_says_whether_its_hashes_match(security) -> None:
    page = security()

    for name in ("Stored files", "Event history", "Log of changes"):
        expect(page.get_by_role("region", name=name).locator(".state")).to_have_text("Intact")
    expect(page.get_by_role("region", name="Stored files")).to_contain_text("480 of 480")
    expect(page.get_by_role("region", name="Event history")).to_contain_text("1,204")
    expect(page.get_by_role("region", name="Event history").locator("code")).to_have_text(HASH)


def test_what_is_not_checked_yet_is_not_called_intact(security) -> None:
    page = security(files={"status": "checking", "checked": 120, "waiting": 360})

    files = page.get_by_role("region", name="Stored files")
    expect(files.locator(".state")).to_have_text("Checking")
    expect(files).to_contain_text("120 of 480")
    expect(files.locator("progress")).to_have_js_property("value", 120)


def test_a_changed_file_is_named_and_leads_to_its_task(security) -> None:
    problem = {
        "name": "overlay.png",
        "task_id": TASK,
        "processor_name": "blob_detection",
        "bucket": "artifacts",
        "key": "ab/ab",
        "problem": "The content does not match its hash",
    }
    page = security(files={"status": "invalid", "problems": [problem]})

    expect(page.get_by_role("region", name="Stored files").locator(".state.down")).to_have_text("Changed")
    problems = page.get_by_role("region", name="Problems")
    expect(problems).to_contain_text("The content does not match its hash")
    expect(problems.get_by_role("link", name="overlay.png")).to_have_attribute("href", re.compile(f"task={TASK}"))


def test_problems_of_the_chains_are_listed(security) -> None:
    page = security(
        events={"status": "invalid", "problems": ["Entry 7 was changed"]},
        changes={"status": "invalid", "problems": ["Entry 3 does not follow the one before it"]},
    )

    problems = page.get_by_role("region", name="Problems")
    expect(problems.locator("tbody tr")).to_have_count(2)
    expect(problems).to_contain_text("Entry 7 was changed")


def test_a_part_that_cannot_be_read_is_unknown_and_the_others_still_show(security) -> None:
    page = security(files={"status": "unknown", "files": None, "checked": None, "waiting": None, "recent": []})

    expect(page.get_by_role("region", name="Stored files").locator(".state")).to_have_text("Unknown")
    expect(page.get_by_role("region", name="Event history").locator(".state")).to_have_text("Intact")


def test_events_known_to_be_missing_are_counted(security) -> None:
    page = security(events={"status": "incomplete", "missing_events": 4, "old_events": 2})

    events = page.get_by_role("region", name="Event history")
    expect(events.locator(".state")).to_have_text("Incomplete")
    expect(events.locator("div").filter(has_text="Missing").last).to_contain_text("4")
    expect(events.locator("div").filter(has_text="In the old format").last).to_contain_text("2")


def test_the_newest_files_show_their_hash(security) -> None:
    row = security().get_by_role("region", name="Newest files").locator("tbody tr")

    expect(row).to_contain_text("report.json")
    expect(row).to_contain_text(HASH)
    expect(row).to_contain_text("Matches")


@pytest.mark.parametrize("width", [390, 1280])
def test_the_page_fits(security, width: int) -> None:
    page = security()
    page.set_viewport_size({"width": width, "height": 800})

    assert page.evaluate("document.documentElement.scrollWidth") <= width
    for panel in page.locator(".panel").all():  # what sticks out of a panel is cut off, and does not widen the page
        assert panel.evaluate("(element) => element.scrollWidth <= element.clientWidth")


def test_the_demo_is_really_checked(open_page) -> None:
    """Nothing is made up here: the files, the events and the log of the demo have true hashes."""
    page = open_page("#/security")

    for name in ("Stored files", "Event history", "Log of changes"):
        expect(page.get_by_role("region", name=name, exact=True).locator(".state")).to_have_text("Intact")
    expect(page.get_by_role("region", name="Newest files", exact=True).locator("tbody tr")).to_have_count(25)


def test_without_the_storage_only_the_log_of_changes_is_known(open_page) -> None:
    page = open_page("#/security", state="down")

    expect(page.get_by_role("region", name="Stored files").locator(".state")).to_have_text("Unknown")
    expect(page.get_by_role("region", name="Event history").locator(".state")).to_have_text("Unknown")
    expect(page.get_by_role("region", name="Log of changes").locator(".state")).to_have_text("Intact")
