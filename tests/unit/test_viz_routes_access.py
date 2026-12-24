"""What each role may do is decided by the server, for every request."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from flask import Flask

from src.access.accounts import COMMAND_LINE, Role
from src.visualization.middleware import register_middleware
from src.visualization.routes.access import ACCESS_KEY, COOKIE, access_bp, open_access

if TYPE_CHECKING:
    from flask.testing import FlaskClient

PASSWORD = "correct horse battery"
PAGE = {"X-Requested-By": "tapline"}
BLOB = "algorithms/blob_detection.toml"
CHANGE = {
    "changes": [{"file": BLOB, "name": "detector.min_area", "before": 100, "after": 250}],
    "reason": "Dust was counted",
}


@pytest.fixture(scope="module")
def prepared(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Settings and one user per role. Made once, because making a password is slow on purpose."""
    place = tmp_path_factory.mktemp("prepared")
    shutil.copytree("src/config", place / "src/config", ignore=shutil.ignore_patterns("*.py", "__pycache__"))
    accounts = open_access(place / "data/dashboard.db", place / "src/config").accounts
    for role in Role:
        accounts.create(role.value, role, actor=COMMAND_LINE, password=PASSWORD)
    return place


@pytest.fixture
def app(tmp_path: Path, prepared: Path, monkeypatch: pytest.MonkeyPatch) -> Flask:
    monkeypatch.setattr("src.visualization.middleware.rate_limiter.allow", lambda _key: True)
    shutil.copytree(prepared, tmp_path, dirs_exist_ok=True)
    app = Flask(__name__)
    register_middleware(app)
    app.register_blueprint(access_bp)
    app.extensions[ACCESS_KEY] = open_access(tmp_path / "data/dashboard.db", tmp_path / "src/config")
    return app


def signed_in(app: Flask, name: str | None) -> FlaskClient:
    client = app.test_client()
    if name:
        answer = client.post("/api/session", json={"name": name, "password": PASSWORD}, headers=PAGE)
        assert answer.status_code == 200
    return client


REQUESTS = {
    ("post", "/api/settings"): CHANGE,
    ("get", "/api/log"): None,
    ("get", "/api/users"): None,
    ("post", "/api/users"): {"name": "new", "role": "viewer"},
    ("patch", "/api/users/viewer"): {"role": "editor"},
    ("post", "/api/users/viewer/password"): {},
    ("post", "/api/trial"): {"processor": "blob_detection", "folder": "blob_detection", "changes": {}},
    ("get", "/api/processors/blob_detection/code"): None,
    ("get", "/api/keys"): None,
    ("post", "/api/keys"): {"name": "x", "role": "viewer", "days": 30},
    ("delete", "/api/keys/1"): {},
    ("post", "/api/folders"): {"path": "input/x", "processor": "blob_detection", "client": "", "reason": ""},
    ("delete", "/api/folders/viewer"): {"reason": ""},
    ("get", "/api/clients"): None,
    ("post", "/api/clients"): {"name": "pc", "address": "127.0.0.1", "user": "x", "port": 1, "reason": ""},
    ("post", "/api/clients/viewer/check"): {},
    ("delete", "/api/clients/viewer"): {"reason": ""},
}
VIEWER = {"/api/log", "/api/keys", "/api/keys/1"}
EDITOR = VIEWER | {"/api/settings", "/api/trial"}
DEVELOPER = EDITOR | {
    "/api/processors/blob_detection/code",
    "/api/folders",
    "/api/folders/viewer",
    "/api/clients",
    "/api/clients/viewer/check",
    "/api/clients/viewer",
}


@pytest.mark.parametrize(
    ("who", "allowed"),
    [
        (None, set()),
        ("viewer", VIEWER),
        ("editor", EDITOR),
        ("developer", DEVELOPER),
        ("admin", {path for _, path in REQUESTS}),
    ],
)
def test_each_role_may_do_its_part_and_nothing_else(app: Flask, who: str | None, allowed: set[str]) -> None:
    client = signed_in(app, who)
    for (method, path), body in REQUESTS.items():
        status = getattr(client, method)(path, json=body, headers=PAGE).status_code
        if path in allowed:
            assert status in {200, 201, 409}, path  # 409: allowed, but there are no files or no such key here
        else:
            assert status == (403 if who else 401), path


def test_every_endpoint_that_changes_something_is_in_the_list_above(app: Flask) -> None:
    """A new endpoint must not be forgotten there."""
    from src.visualization import api_server

    own = {"/api/session", "/api/session/password", "/mcp"}  # these ask for a password or a key
    changing = {
        rule.rule.replace("<name>", "viewer").replace("<key>", "viewer").replace("<int:key_id>", "1")
        for rule in api_server.app.url_map.iter_rules()
        if rule.methods & {"POST", "PUT", "PATCH", "DELETE"}
    }
    assert changing - own == {path for method, path in REQUESTS if method != "get"}


def test_the_cookie_cannot_be_read_or_sent_by_others(app: Flask) -> None:
    def cookie(**options: object) -> str:
        body = {"name": "viewer", "password": PASSWORD}
        return app.test_client().post("/api/session", json=body, headers=PAGE, **options).headers["Set-Cookie"]

    assert "HttpOnly" in cookie()
    assert "SameSite=Strict" in cookie()
    assert "Secure" not in cookie()  # over HTTP a browser would drop it
    assert "Secure" in cookie(base_url="https://localhost")


@pytest.mark.parametrize(
    "headers",
    [{}, {"X-Requested-By": "x"}, {**PAGE, "Sec-Fetch-Site": "cross-site"}, {**PAGE, "Sec-Fetch-Site": "same-site"}],
)
def test_another_website_cannot_use_the_session(app: Flask, headers: dict[str, str]) -> None:
    client = signed_in(app, "admin")

    assert client.post("/api/settings", json=CHANGE, headers=headers).status_code == 403
    assert client.delete("/api/session", json={}, headers=headers).status_code == 403


def test_a_form_of_another_website_is_refused(app: Flask) -> None:
    assert signed_in(app, "admin").post("/api/settings", data="{}", headers=PAGE).status_code == 403


def test_a_change_is_in_the_log_with_who_and_why(app: Flask) -> None:
    editor = signed_in(app, "editor")
    assert editor.post("/api/settings", json=CHANGE, headers=PAGE).status_code == 200

    entry = signed_in(app, "viewer").get("/api/log").get_json()["entries"][0]

    assert (entry["actor"], entry["before"], entry["after"], entry["reason"]) == (
        "editor",
        100,
        250,
        "Dust was counted",
    )


def test_who_signed_in_is_for_administrators(app: Flask) -> None:
    seen = {
        who: {e["kind"] for e in signed_in(app, who).get("/api/log?kind=users").get_json()["entries"]} for who in Role
    }

    assert seen["admin"] == {"user", "access"}
    assert not {"user", "access"} & (seen["editor"] | seen["viewer"])


def test_a_wrong_value_is_named(app: Flask) -> None:
    body = {**CHANGE, "changes": [{"file": BLOB, "name": "detector.min_area", "before": 100, "after": -1}]}

    answer = signed_in(app, "editor").post("/api/settings", json=body, headers=PAGE)

    assert answer.status_code == 409
    assert "at least 0" in answer.get_json()["problems"][f"{BLOB} detector.min_area"]


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/api/settings", []),
        ("/api/settings", {**CHANGE, "changes": "x"}),
        ("/api/settings", {**CHANGE, "changes": []}),
        ("/api/settings", {**CHANGE, "changes": [{"name": "a"}]}),
        ("/api/settings", {**CHANGE, "changes": [{"file": BLOB, "name": 1, "before": 1, "after": 2}]}),
        ("/api/settings", {**CHANGE, "reason": "x" * 501}),
        ("/api/settings", {**CHANGE, "changes": [{"file": None, "name": "a", "before": 1, "after": 2}]}),
        ("/api/users", {"name": "x", "role": "owner"}),
        ("/api/users", {"name": ["x"], "role": "viewer"}),
    ],
)
def test_a_request_that_makes_no_sense_is_refused(app: Flask, path: str, body: object) -> None:
    assert signed_in(app, "admin").post(path, json=body, headers=PAGE).status_code == 400


def test_a_first_password_opens_only_the_change_of_the_password(app: Flask) -> None:
    admin = signed_in(app, "admin")
    created = admin.post("/api/users", json={"name": "eve", "role": "admin"}, headers=PAGE)
    first = created.get_json()["password"]
    client = app.test_client()
    client.post("/api/session", json={"name": "eve", "password": first}, headers=PAGE)

    assert client.get("/api/session").get_json()["user"]["must_change_password"] is True
    assert client.get("/api/users").status_code == 403
    changed = client.post("/api/session/password", json={"current": first, "new": PASSWORD}, headers=PAGE)
    assert changed.status_code == 200
    assert client.get("/api/users").status_code == 200


def test_signing_out_ends_the_session_and_not_only_the_cookie(app: Flask) -> None:
    client = signed_in(app, "admin")
    token = client.get_cookie(COOKIE).value
    client.delete("/api/session", json={}, headers=PAGE)
    client.set_cookie(COOKIE, token)

    assert client.get("/api/session").get_json()["user"] is None


def test_too_many_attempts_have_to_wait(app: Flask) -> None:
    client = app.test_client()
    body = {"name": "admin", "password": "wrong"}
    codes = [client.post("/api/session", json=body, headers=PAGE).status_code for _ in range(6)]

    assert codes == [401] * 5 + [429]


def test_no_answer_contains_a_hash(app: Flask) -> None:
    client = signed_in(app, "admin")
    for path in ("/api/session", "/api/users", "/api/log"):
        assert "scrypt" not in client.get(path).get_data(as_text=True)


@pytest.mark.parametrize(
    "body",
    ["[" * 60_000, '{"name": "\\ud800", "password": "x"}', '{"name": "x", "password": "\\ud800"}', "", "nonsense"],
)
def test_nonsense_before_signing_in_is_refused_and_no_fault(app: Flask, body: str) -> None:
    answer = app.test_client().post("/api/session", data=body, content_type="application/json", headers=PAGE)

    assert answer.status_code == 400


@pytest.mark.parametrize(
    ("after", "reason"),
    [("9" * 401, ""), ('"\\ud800"', ""), ("[" * 500 + "]" * 500, ""), ("5", "\\ud800"), ("null", ""), ("{}", "")],
)
def test_an_odd_value_is_refused_and_no_fault(app: Flask, after: str, reason: str) -> None:
    body = (
        f'{{"reason": "{reason}", "changes": [{{"file": "{BLOB}", "name": "detector.min_area",'
        f' "before": 100, "after": {after}}}]}}'
    )
    answer = signed_in(app, "editor").post("/api/settings", data=body, content_type="application/json", headers=PAGE)

    assert answer.status_code in {400, 409}


@pytest.mark.parametrize("before", ["99999999999999999999999", "-99999999999999999999999", "-5", "x"])
def test_the_log_can_be_asked_for_any_entry(app: Flask, before: str) -> None:
    assert signed_in(app, "admin").get(f"/api/log?before={before}").status_code == 200


def test_a_refused_change_of_a_user_changes_nothing(app: Flask) -> None:
    admin = signed_in(app, "admin")

    refused = admin.patch("/api/users/viewer", json={"role": "admin", "is_active": "x"}, headers=PAGE)

    assert refused.status_code == 400
    assert {user["name"]: user["role"] for user in admin.get("/api/users").get_json()["users"]}["viewer"] == "viewer"


def test_the_address_behind_a_proxy_is_believed_only_when_configured(app: Flask) -> None:
    from src.visualization.api_server import trust_proxy

    def sign_in() -> tuple[str, bool]:
        answer = app.test_client().post(
            "/api/session",
            json={"name": "admin", "password": PASSWORD},
            headers={**PAGE, "X-Forwarded-For": "203.0.113.9", "X-Forwarded-Proto": "https"},
        )
        entry = app.extensions[ACCESS_KEY].journal.entries()[0]
        return entry.address, "Secure" in answer.headers["Set-Cookie"]

    assert sign_in() == ("127.0.0.1", False)
    trust_proxy(app)
    assert sign_in() == ("203.0.113.9", True)


def test_changed_code_in_the_log_is_for_those_who_may_read_code(app: Flask) -> None:
    services = app.extensions[ACCESS_KEY]
    services.editor.log_run("part", "secret = 1", "", services.accounts.caller_with_key(developer_key(app)))

    seen = {who: signed_in(app, who).get("/api/log").get_json()["entries"][0]["detail"] for who in Role}

    assert "secret = 1" in seen["developer"]
    assert "secret = 1" in signed_in(app, "admin").get("/api/log?kind=settings").get_json()["entries"][0]["detail"]
    assert seen["viewer"] is None
    assert seen["editor"] is None


def developer_key(app: Flask) -> str:
    accounts = app.extensions[ACCESS_KEY].accounts
    return accounts.create_key(accounts.sign_in("developer", PASSWORD, "a"), "k", Role.DEVELOPER, 30)


def test_switching_off_ends_the_keys_for_good(app: Flask) -> None:
    accounts, key = app.extensions[ACCESS_KEY].accounts, developer_key(app)
    accounts.change_user("developer", "admin", active=False)
    accounts.change_user("developer", "admin", active=True)
    assert accounts.caller_with_key(key) is None


def test_a_trial_with_nested_values_is_refused(app: Flask) -> None:
    body = (
        '{"processor": "blob_detection", "folder": "blob_detection", "changes": {"a": ' + "[" * 500 + "]" * 500 + "}}"
    )
    answer = signed_in(app, "editor").post("/api/trial", data=body, content_type="application/json", headers=PAGE)
    assert answer.status_code == 409
