"""Signing in, changing settings, the log and users, in a real browser."""

from __future__ import annotations

import re
from collections.abc import Callable
from urllib.parse import quote

import pytest

pytest.importorskip("playwright")

from playwright.sync_api import Page, expect

from src.access.accounts import COMMAND_LINE, Role
from src.visualization import api_server
from src.visualization.reading import SIGN_IN_KEY
from src.visualization.routes.access import ACCESS_KEY
from tests.ui.test_dashboard import answer_with
from tools.demo import PASSWORD

BLOB = "#/processors?processor=blob_detection"
SETTINGS = f"{BLOB}&tab=settings"
EDIT = f"{SETTINGS}&edit=blob_detection"


def sign_in(page: Page, name: str, password: str = PASSWORD) -> None:
    form = page.locator(".entry form")  # other pages have fields for a name too
    form.get_by_label("Name").fill(name)
    form.get_by_role("textbox", name="Password", exact=True).fill(password)
    page.get_by_role("button", name="Sign in").click()


def go(page: Page, address: str) -> None:
    page.evaluate("(address) => { location.hash = address; }", address)


def leave_form(page: Page, move: Callable[[], object]) -> None:
    """Go to another address that shows a form as well, and wait until it is the new one."""
    page.locator("form").evaluate("(form) => form.setAttribute('data-before', '')")
    move()
    expect(page.locator("form[data-before]")).to_have_count(0)


@pytest.fixture
def signed_in(open_page):
    """Return signed_in(name, address): the page after signing in there."""

    def open_as(name: str, address: str, **options: object) -> Page:
        page = open_page(f"#/account?next={quote(address, safe='')}", **options)
        sign_in(page, name)
        expect(page.locator("#account")).to_contain_text(name)
        page.locator(".entry").wait_for(state="detached")
        return page

    return open_as


def test_from_looking_to_a_change_in_the_log(open_page) -> None:
    page = open_page(SETTINGS)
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

    expect(page.locator("h1")).to_have_text("Blob detection")
    expect(page.locator(".value.is-changed")).to_have_text(["250", "false"])
    expect(page.get_by_text("Restart the pipeline to use what is shown here")).to_be_visible()

    go(page, "#/log")
    newest = page.locator(".log tbody tr:not(.group)").first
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
    page = signed_in("editor", "#/pipeline?edit=1")
    page.get_by_label("workers.max_workers").fill("4")
    page.get_by_label("windows.tumbling_size_sec").fill("30")
    expect(page.get_by_label("broker.bootstrap_servers")).to_have_count(0)

    page.get_by_role("button", name="Save 2 changes").click()

    general = page.locator(".scroll[aria-label=Behaviour]")
    expect(general.locator("tr").filter(has_text="max_workers").locator(".value")).to_have_text("4")
    expect(general.locator("tr").filter(has_text="tumbling_size_sec").locator(".value")).to_have_text("30")


def test_a_viewer_reads_the_log_and_changes_nothing(signed_in) -> None:
    page = signed_in("viewer", SETTINGS)
    expect(page.locator(".settings")).to_be_visible()
    expect(page.get_by_role("link", name="Edit", exact=True)).to_have_count(0)
    go(page, EDIT)
    expect(page.get_by_text("To change settings you need to be Editor or Developer or Administrator")).to_be_visible()
    go(page, "#/log")
    expect(page.locator(".log")).to_contain_text("Blurred images passed")
    expect(page.get_by_role("link", name="Users")).to_be_hidden()
    go(page, "#/users")
    expect(page.get_by_text("To manage users you need to be Administrator")).to_be_visible()


def test_an_administrator_adds_someone_who_chooses_a_password(signed_in) -> None:
    page = signed_in("admin", "#/users")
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
    page.get_by_role("textbox", name="New password", exact=True).fill("another long password")
    page.get_by_label("New password again").fill("something different")
    page.get_by_role("button", name="Save the password").click()
    expect(page.get_by_text("typed in two different ways")).to_be_visible()
    page.get_by_label("New password again").fill("another long password")
    page.get_by_role("button", name="Save the password").click()
    expect(page.locator("h1")).to_have_text("Control center")
    expect(page.locator("#account")).to_have_text("eveEditor")


def test_a_new_password_for_someone_is_shown_once(signed_in) -> None:
    page = signed_in("admin", "#/users")
    page.on("dialog", lambda dialog: dialog.accept())

    page.get_by_role("button", name="New password for viewer").click()

    expect(page.get_by_role("status", name="First password")).to_contain_text("First password of viewer")
    go(page, "#/log?kind=users")
    expect(page.locator(".log tbody tr:not(.group)").first).to_contain_text("Gave viewer a new first password")
    go(page, "#/users")
    expect(page.get_by_role("status", name="First password")).to_have_count(0)


def test_a_wrong_password_is_said_and_the_field_is_emptied(open_page) -> None:
    page = open_page("#/account")
    sign_in(page, "editor", "not the password")

    expect(page.get_by_text("The name or the password is wrong")).to_be_visible()
    expect(page.get_by_role("textbox", name="Password", exact=True)).to_have_value("")
    expect(page.get_by_label("Name")).to_have_value("editor")


def test_signing_in_leads_only_to_a_page_of_the_dashboard(signed_in) -> None:
    assert signed_in("viewer", "https://example.org").url.startswith("http://127.0.0.1")


@pytest.mark.parametrize("width", [320, 390])
def test_the_new_pages_fit_on_a_phone(signed_in, width: int) -> None:
    page = signed_in("admin", "#/account", width=width)
    for address in (
        "#/account",
        EDIT,
        SETTINGS,
        "#/log",
        "#/log?kind=users",
        "#/users",
        "#/pipeline",
        "#/processors?add=1",
    ):
        go(page, address)
        page.wait_for_timeout(400)
        assert page.evaluate("document.documentElement.scrollWidth") <= width, address


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_new_pages_are_readable(signed_in, scheme: str) -> None:
    from tests.ui.test_dashboard import CONTRAST

    page = signed_in("admin", EDIT, scheme=scheme)
    for address in (EDIT, "#/log", "#/users", "#/account"):
        go(page, address)
        page.wait_for_timeout(400)
        ratio, text = page.evaluate(CONTRAST)
        assert ratio >= 4.5, text


def test_the_sign_in_page_stands_alone_and_shows_the_password_on_request(open_page) -> None:
    page = open_page("#/account")

    expect(page.locator(".side")).to_be_hidden()
    secret = page.get_by_role("textbox", name="Password", exact=True)
    secret.fill("abc")
    page.get_by_role("button", name="Show").click()
    expect(secret).to_have_attribute("type", "text")
    page.get_by_role("button", name="Hide").click()
    expect(secret).to_have_attribute("type", "password")
    page.get_by_role("link", name="Look around without signing in").click()
    expect(page.locator("h1")).to_have_text("Control center")
    expect(page.locator(".side")).to_be_visible()
    expect(page.get_by_role("link", name="Log", exact=True)).to_be_hidden()  # it needs a user


def test_new_settings_can_be_tried_before_they_are_saved(signed_in) -> None:
    page = signed_in("editor", EDIT)
    attempt = page.get_by_role("button", name="Try it")
    expect(attempt).to_be_disabled()
    page.get_by_label("detector.min_area").fill("250")

    attempt.click()

    result = page.get_by_role("status", name="Result of the trial")
    expect(result).to_contain_text("Tried on 5 files", timeout=20_000)
    now, then = (
        float(text.split()[0])
        for text in result.locator("tr").filter(has_text="blob_count").locator("td.num").all_inner_texts()
    )
    assert then < now
    expect(page.get_by_label("detector.min_area")).to_have_value("250")
    go(page, SETTINGS)
    expect(page.locator(".value.is-changed")).to_have_count(0)  # nothing was saved


def test_a_trial_that_is_refused_says_why(signed_in) -> None:
    page = signed_in("editor", EDIT)
    page.get_by_label("detector.min_circularity").fill("7")

    page.get_by_role("button", name="Try it").click()

    expect(page.get_by_text("must be at most 1, not 7")).to_be_visible(timeout=20_000)


def test_a_key_for_claude_is_shown_once_with_the_command(signed_in) -> None:
    page = signed_in("editor", "#/account")
    roles = page.get_by_label("What it may do").locator("option").all_inner_texts()
    assert [role.split(":")[0] for role in roles] == ["Viewer", "Editor"]  # not more than one has
    page.get_by_label("What it may do").select_option("editor")
    page.get_by_role("button", name="Create a key").click()

    command = page.get_by_role("status", name="New access key").locator("code").inner_text()
    assert command.startswith("claude mcp add --transport http tapline http://127.0.0.1")
    key = re.search(r"Bearer (tapline_[\w-]+)", command)[1]
    answer = page.request.post(
        page.url.split("#")[0] + "mcp",
        headers={"Authorization": f"Bearer {key}"},
        data={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
    )
    assert "change_settings" in answer.text()

    page.get_by_role("button", name="Done").click()
    expect(page.get_by_text(key)).to_have_count(0)
    page.get_by_role("button", name="Remove Claude").click()
    expect(page.get_by_role("button", name="Remove Claude")).to_have_count(0)


def test_a_developer_reads_code_and_an_editor_does_not(signed_in) -> None:
    page = signed_in("developer", f"{BLOB}&tab=code")
    expect(page.locator(".source")).to_contain_text("class BlobDetectionProcessor(Processor)")

    page = signed_in("editor", BLOB)
    expect(page.get_by_role("link", name="Results", exact=True)).to_be_visible()
    expect(page.get_by_role("link", name="Code", exact=True)).to_have_count(0)


def test_a_phone_reaches_the_settings_from_the_control_center(open_page) -> None:
    page = open_page("#/control", width=390)
    settings = page.get_by_role("navigation", name="Settings")
    expect(settings.get_by_role("link", name="System")).to_be_hidden()

    settings.get_by_role("link", name="Settings").click()
    expect(page.locator("h1")).to_have_text("Pipeline")
    settings.get_by_role("link", name="System").click()

    expect(page.locator("h1")).to_have_text("System")
    expect(settings.locator("[aria-current]").last).to_have_text("System")


def test_where_there_is_room_the_newest_file_is_open(open_page) -> None:
    page = open_page("#/files")
    expect(page.locator("#inspector img")).to_be_visible()  # its picture comes first
    assert "file=" in page.url

    expect(open_page("#/files", width=390).locator("#inspector")).to_be_hidden()


def test_a_slow_answer_does_not_empty_the_sign_in_form(open_page) -> None:
    page = open_page("#/account")
    drawn = page.evaluate(
        """async () => {
             const form = document.querySelector("form");
             await new Promise((resolve) => setTimeout(resolve, 800));
             return form === document.querySelector("form");
           }""",
    )
    assert drawn


def test_a_folder_can_be_added_and_left_again(signed_in) -> None:
    page = signed_in("developer", "#/pipeline")
    page.on("dialog", lambda dialog: dialog.accept())
    folders = page.locator(".scroll[aria-label=Folders] tbody tr")
    expect(folders).to_have_count(5)
    page.get_by_role("link", name="Add a folder").click()
    page.get_by_label("Folder", exact=True).fill("/etc")
    page.get_by_label("Processor", exact=True).select_option("edge_detection")
    page.get_by_role("button", name="Add the folder").click()
    expect(page.get_by_text("The folder has to be below input")).to_be_visible()
    expect(page.get_by_label("Processor", exact=True)).to_have_value("edge_detection")  # nothing typed is lost

    page.get_by_label("Folder", exact=True).fill("input/line2")
    page.get_by_role("button", name="Add the folder").click()

    expect(folders).to_have_count(6)
    expect(folders.last).to_contain_text("Edge detection")
    expect(page.get_by_text("Restart the pipeline to use what is shown here")).to_be_visible()
    page.get_by_role("button", name="Stop watching input/line2").click()
    expect(folders).to_have_count(5)
    go(page, "#/log")
    expect(page.locator(".log")).to_contain_text("route.line2.algorithm")


def test_an_editor_sees_folders_and_clients_and_cannot_add_any(signed_in) -> None:
    page = signed_in("editor", "#/pipeline")
    expect(page.locator(".scroll[aria-label=Folders] tbody tr")).to_have_count(5)
    expect(page.get_by_role("link", name="Add a folder")).to_have_count(0)
    expect(page.get_by_role("button", name="Stop")).to_have_count(0)
    go(page, "#/pipeline?add=client")
    expect(page.get_by_text("To add folders and clients you need to be Developer or Administrator")).to_be_visible()


def test_the_demo_says_that_it_connects_to_no_device(signed_in) -> None:
    page = signed_in("developer", "#/pipeline?add=client")
    page.get_by_label("IP address").fill("192.0.2.7")
    page.get_by_label("Name", exact=True).fill("line_pc")
    page.get_by_label("User").fill("camera")
    page.get_by_role("button", name="Add the client").click()
    expect(page.get_by_text("Other devices cannot be connected in the demo")).to_be_visible()
    expect(page.get_by_label("IP address")).to_have_value("192.0.2.7")


CLIENT = {
    "name": "line_pc",
    "address": "192.0.2.7",
    "port": 22,
    "user": "camera",
    "fingerprint": "SHA256:abc",
    "folders": ["line_pc_scans"],
    "is_up": True,
}


@pytest.mark.parametrize("width", [390, 1280])
def test_a_client_shows_how_to_let_tapline_in_and_whether_it_works(signed_in, width: int) -> None:
    def add_client(page: Page) -> None:
        def change(body: dict) -> None:
            folder = {
                **body["folders"][0],
                "key": "line_pc_scans",
                "client": "line_pc",
                "remote_path": "/home/camera/scans",
            }
            body.update(clients=[CLIENT], folders=[*body["folders"], folder])

        answer_with(page, "**/api/setup*", change)
        page.route(
            "**/api/clients?*", lambda route: route.fulfill(json={"public_key": "restrict ssh-ed25519 AAAA tapline"})
        )
        checked = {"is_connected": False, "message": "line_pc does not know the key of Tapline"}
        page.route("**/api/clients/line_pc/check", lambda route: route.fulfill(json=checked))

    page = signed_in("developer", "#/pipeline", prepare=add_client, width=width)
    expect(page.locator(".scroll[aria-label=Clients]")).to_contain_text("Connected")
    expect(page.locator(".scroll[aria-label=Folders]")).to_contain_text("/home/camera/scans")
    page.locator(".scroll[aria-label=Clients]").get_by_role("link", name="line_pc").click()

    expect(page.get_by_text("SHA256:abc")).to_be_visible()
    expect(page.locator(".command").first).to_contain_text("restrict ssh-ed25519 AAAA tapline")
    page.get_by_role("button", name="Check the connection").click()
    expect(page.get_by_text("line_pc does not know the key of Tapline")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth") <= width


@pytest.fixture
def open_closed(open_page, monkeypatch):
    """Return open_closed(address): a dashboard that shows nothing without a sign-in."""

    def open_(address: str, prepare: Callable[[Page], None] = lambda _page: None) -> Page:
        def close(page: Page) -> None:
            prepare(page)
            monkeypatch.setitem(api_server.app.extensions, SIGN_IN_KEY, value=True)

        return open_page(address, prepare=close)

    return open_


@pytest.mark.parametrize("address", ["#/files?processor=blob_detection", "#/signals", "#/system", SETTINGS])
def test_a_stranger_is_led_to_the_sign_in_and_back_to_where_they_were(open_closed, address: str) -> None:
    page = open_closed(address)
    expect(page.locator(".entry h1")).to_have_text("Sign in")
    expect(page.get_by_text("Look around")).to_have_count(0)
    expect(page.locator(".side")).to_be_hidden()

    sign_in(page, "viewer")

    expect(page.locator(".entry")).to_have_count(0)
    assert page.url.split("#")[1].startswith(address[1:])
    expect(page.locator("#health")).to_have_attribute("data-state", "up")
    expect(page.locator("#tree a")).to_have_count(6)
    expect(page.get_by_text("unknown:")).to_have_count(0)


def test_signing_out_closes_a_dashboard_that_needs_a_user(open_closed) -> None:
    page = open_closed("#/account")
    sign_in(page, "viewer")
    expect(page.locator("h1")).to_have_text("Control center")
    expect(page.locator("#account")).to_contain_text("viewer")

    go(page, "#/account")
    page.get_by_role("button", name="Sign out").click()
    expect(page.locator(".entry h1")).to_have_text("Sign in")
    leave_form(page, page.go_back)

    expect(page.locator(".entry h1")).to_have_text("Sign in")
    sign_in(page, "viewer")
    expect(page.locator("h1")).to_have_text("Control center")


def test_a_late_answer_from_before_the_sign_in_does_not_lead_back_to_it(open_closed) -> None:
    held = []

    def hold_one(route) -> None:
        if held or route.request.method != "GET" or not holding:
            route.fallback()
        else:
            held.append((route, route.fetch()))  # nobody is signed in, says the server at this moment

    holding = []
    page = open_closed(
        "#/signals", prepare=lambda page: (page.clock.install(), page.route("**/api/session*", hold_one))
    )
    holding.append(True)
    with page.expect_request("**/api/session*"):
        page.clock.run_for(30_500)
    page.wait_for_timeout(100)
    sign_in(page, "viewer")
    expect(page.locator("h1")).to_have_text("Signals")
    expect(page.locator("#account")).to_contain_text("viewer")

    [(route, response)] = held
    route.fulfill(response=response)
    page.wait_for_timeout(300)

    expect(page.locator("h1")).to_have_text("Signals")
    expect(page.locator("#account")).to_contain_text("viewer")


def test_a_session_that_ended_leads_to_the_sign_in(open_closed) -> None:
    page = open_closed("#/files")
    sign_in(page, "viewer")
    expect(page.locator("h1")).to_have_text("Files")
    # Everything has arrived. Otherwise what is still asked for would lead to the sign-in before the click.
    expect(page.locator("#tree a")).to_have_count(6)
    expect(page.locator("#health")).to_have_attribute("data-state", "up")
    expect(page.locator("#inspector img")).to_be_visible()
    page.context.clear_cookies()

    page.locator(".pages").get_by_role("link", name="Signals").click()

    expect(page.locator(".entry h1")).to_have_text("Sign in")
    sign_in(page, "viewer")
    expect(page.locator("h1")).to_have_text("Signals")


def test_a_session_that_ended_does_not_empty_a_form(open_closed) -> None:
    page = open_closed(EDIT, prepare=lambda page: page.clock.install())
    sign_in(page, "editor")
    page.get_by_label("detector.min_area").fill("250")
    page.context.clear_cookies()
    page.clock.run_for(65_000)  # it asks again who is signed in

    page.get_by_role("button", name="Save").click()

    expect(page.get_by_text("Sign in first")).to_be_visible()
    expect(page.get_by_label("detector.min_area")).to_have_value("250")


def test_a_first_password_comes_before_looking(open_closed) -> None:
    page = open_closed("#/signals")
    access = api_server.app.extensions[ACCESS_KEY]
    first = access.accounts.create("eve", Role.VIEWER, actor=COMMAND_LINE)
    sign_in(page, "eve", first)
    expect(page.locator("h1")).to_have_text("Choose a password")
    leave_form(page, lambda: go(page, "#/control"))
    expect(page.locator("h1")).to_have_text("Choose a password")

    page.get_by_label("Current password").fill(first)
    page.get_by_role("textbox", name="New password", exact=True).fill("another long password")
    page.get_by_label("New password again").fill("another long password")
    page.get_by_role("button", name="Save the password").click()

    expect(page.locator("h1")).to_have_text("Control center")
    expect(page.locator("#account")).to_have_text("eveViewer")


@pytest.mark.parametrize("closed", [True, False])
def test_the_page_security_says_who_can_look(open_page, monkeypatch, closed: bool) -> None:
    page = open_page(
        "#/account", prepare=lambda _page: monkeypatch.setitem(api_server.app.extensions, SIGN_IN_KEY, value=closed)
    )
    sign_in(page, "admin")
    expect(page.locator("#account")).to_contain_text("admin")

    go(page, "#/security")

    expect(page.locator(".access")).to_have_text("Only users can look" if closed else "Everybody can look")


def test_the_log_can_be_read_on_a_phone(signed_in) -> None:
    page = signed_in("editor", "#/log")
    page.set_viewport_size({"width": 390, "height": 844})

    what = page.locator(".log tbody tr:not(.group)").first.locator("td").last

    assert what.bounding_box()["width"] > 340
