"""Signing in, changing settings, the log and users, in a real browser."""

from __future__ import annotations

import re
from urllib.parse import quote

import pytest

pytest.importorskip("playwright")

from playwright.sync_api import Page, expect

from tools.demo import PASSWORD

BLOB = "#/processors?processor=blob_detection"
EDIT = f"{BLOB}&edit=blob_detection"


def sign_in(page: Page, name: str, password: str = PASSWORD) -> None:
    page.get_by_label("Name").fill(name)
    page.get_by_label("Password", exact=True).fill(password)
    page.get_by_role("button", name="Sign in").click()


def go(page: Page, address: str) -> None:
    page.evaluate("(address) => { location.hash = address; }", address)


@pytest.fixture
def signed_in(open_page):
    """Return signed_in(name, address): the page after signing in there."""

    def open_as(name: str, address: str, **options: object) -> Page:
        page = open_page(f"#/account?next={quote(address, safe='')}", **options)
        sign_in(page, name)
        expect(page.locator("#account")).to_have_text(name)
        page.get_by_role("form", name="Sign in").wait_for(state="detached")  # it has a field for a name too
        return page

    return open_as


def test_from_looking_to_a_change_in_the_log(open_page) -> None:
    page = open_page(BLOB)
    page.get_by_role("link", name="Sign in to edit").click()
    sign_in(page, "editor")

    expect(page.locator("h1")).to_have_text("Edit settings")  # where the link wanted to go
    save = page.get_by_role("button", name="Save")
    expect(save).to_be_disabled()
    page.get_by_label("detector.min_area").fill("250")
    page.get_by_label("detector.filter_by_color").select_option("false")
    page.get_by_label("Reason").fill("Dust was counted")
    expect(save).to_have_text("Save 2 changes")
    save.click()

    expect(page.locator("h1")).to_have_text("blob_detection")
    expect(page.locator(".value.is-changed")).to_have_text(["250", "false"])
    expect(page.get_by_text("Restart the pipeline to use what is shown here")).to_be_visible()

    go(page, "#/setup?view=log")
    newest = page.locator(".log tbody tr").first
    expect(newest).to_contain_text("editor")
    expect(newest).to_contain_text(re.compile(r"detector\.filter_by_color\s*true → false"))
    expect(newest).to_contain_text("Dust was counted")


def test_a_wrong_value_is_said_next_to_it_and_nothing_is_lost(signed_in) -> None:
    page = signed_in("editor", EDIT)
    page.get_by_label("detector.min_area").fill("250")
    circularity = page.get_by_label("detector.min_circularity")
    circularity.fill("3")

    page.get_by_role("button", name="Save").click()

    expect(page.get_by_text("Must be at most 1, not 3")).to_be_visible()
    expect(page.get_by_text("Nothing was saved")).to_be_visible()
    expect(circularity).to_be_focused()
    expect(page.get_by_label("detector.min_area")).to_have_value("250")

    circularity.fill("0.3")
    page.get_by_role("button", name="Save").click()
    expect(page.locator(".value.is-changed")).to_have_text(["250", "0.3"])


def test_someone_elses_change_is_not_overwritten(signed_in) -> None:
    page = signed_in("editor", EDIT)
    page.get_by_label("detector.min_area").fill("250")
    page.evaluate(
        """() => fetch("/api/settings", { method: "POST",
             headers: { "Content-Type": "application/json", "X-Requested-By": "tapline" },
             body: JSON.stringify({ reason: "",
               changes: [
                 { file: "algorithms/blob_detection.toml", name: "detector.min_area", before: 100, after: 300 },
               ] }) })""",
    )

    page.get_by_role("button", name="Save").click()

    expect(page.get_by_text("Someone changed this to 300")).to_be_visible()


def test_a_refresh_does_not_empty_the_form(signed_in) -> None:
    page = signed_in("editor", EDIT, prepare=lambda page: page.clock.install())
    page.get_by_label("detector.min_area").fill("250")

    page.clock.run_for(65_000)

    expect(page.get_by_label("detector.min_area")).to_have_value("250")


def test_general_settings_can_be_changed_and_connections_cannot(signed_in) -> None:
    page = signed_in("editor", "#/setup?edit=pipeline")
    page.get_by_label("workers.max_workers").fill("4")
    page.get_by_label("windows.tumbling_size_sec").fill("30")
    expect(page.get_by_label("broker.bootstrap_servers")).to_have_count(0)

    page.get_by_role("button", name="Save 2 changes").click()

    general = page.get_by_role("region", name="Pipeline and connections")
    expect(general.locator("tr").filter(has_text="max_workers").locator(".value")).to_have_text("4")
    expect(general.locator("tr").filter(has_text="tumbling_size_sec").locator(".value")).to_have_text("30")


def test_a_viewer_reads_the_log_and_changes_nothing(signed_in) -> None:
    page = signed_in("viewer", BLOB)
    expect(page.locator(".settings")).to_be_visible()
    expect(page.get_by_role("link", name="Edit", exact=True)).to_have_count(0)
    go(page, EDIT)
    expect(page.get_by_text("Your role is Viewer")).to_be_visible()
    go(page, "#/setup?view=log")
    expect(page.locator(".log")).to_contain_text("Blurred images passed")
    expect(page.get_by_role("link", name="Users")).to_have_count(0)
    go(page, "#/setup?view=users")
    expect(page.get_by_text("Only administrators can manage users")).to_be_visible()


def test_an_administrator_adds_someone_who_chooses_a_password(signed_in) -> None:
    page = signed_in("admin", "#/setup?view=users")
    page.get_by_label("Name").fill("eve")
    page.get_by_label("Role", exact=True).select_option("editor")
    page.get_by_role("button", name="Add", exact=True).click()
    first = page.get_by_role("status", name="First password").locator("code").inner_text()
    page.get_by_role("button", name="Done").click()
    expect(page.get_by_text(first)).to_have_count(0)
    expect(page.get_by_label("Role of eve")).to_have_value("editor")
    page.get_by_role("button", name="Switch admin off").click()
    expect(page.get_by_text("admin is the last administrator")).to_be_visible()

    go(page, "#/account")
    page.get_by_role("button", name="Sign out").click()
    sign_in(page, "eve", first)

    expect(page.locator("h1")).to_have_text("Choose a password")
    page.get_by_label("Current password").fill(first)
    page.get_by_label("New password", exact=True).fill("another long password")
    page.get_by_label("New password again").fill("something different")
    page.get_by_role("button", name="Save the password").click()
    expect(page.get_by_text("typed in two different ways")).to_be_visible()
    page.get_by_label("New password again").fill("another long password")
    page.get_by_role("button", name="Save the password").click()
    expect(page.get_by_role("region", name="User")).to_contain_text("eve Editor")


def test_a_new_password_for_someone_is_shown_once(signed_in) -> None:
    page = signed_in("admin", "#/setup?view=users")
    page.on("dialog", lambda dialog: dialog.accept())

    page.get_by_role("button", name="New password for viewer").click()

    expect(page.get_by_role("status", name="First password")).to_contain_text("First password of viewer")
    go(page, "#/setup?view=log&kind=users")
    expect(page.locator(".log tbody tr").first).to_contain_text("Gave viewer a new first password")
    go(page, "#/setup?view=users")
    expect(page.get_by_role("status", name="First password")).to_have_count(0)


def test_a_wrong_password_is_said_and_the_field_is_emptied(open_page) -> None:
    page = open_page("#/account")
    sign_in(page, "editor", "not the password")

    expect(page.get_by_text("The name or the password is wrong")).to_be_visible()
    expect(page.get_by_label("Password", exact=True)).to_have_value("")
    expect(page.get_by_label("Name")).to_have_value("editor")


def test_signing_in_leads_only_to_a_page_of_the_dashboard(signed_in) -> None:
    assert signed_in("viewer", "https://example.org").url.startswith("http://127.0.0.1")


@pytest.mark.parametrize("width", [320, 390])
def test_the_new_pages_fit_on_a_phone(signed_in, width: int) -> None:
    page = signed_in("admin", "#/account", width=width)
    for address in ("#/account", EDIT, "#/setup?view=log", "#/setup?view=log&kind=users", "#/setup?view=users"):
        go(page, address)
        page.wait_for_timeout(400)
        assert page.evaluate("document.documentElement.scrollWidth") <= width, address


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_new_pages_are_readable(signed_in, scheme: str) -> None:
    from tests.ui.test_dashboard import CONTRAST

    page = signed_in("admin", EDIT, scheme=scheme)
    for address in (EDIT, "#/setup?view=log", "#/setup?view=users", "#/account"):
        go(page, address)
        page.wait_for_timeout(400)
        ratio, text = page.evaluate(CONTRAST)
        assert ratio >= 4.5, text
