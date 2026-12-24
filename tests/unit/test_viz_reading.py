"""Who may look at the dashboard: open on the own machine, with a user everywhere else, and refused by default."""

from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from flask import Flask, jsonify

from src.access.accounts import COMMAND_LINE, Role
from src.visualization import api_server
from src.visualization.middleware import register_middleware
from src.visualization.reading import SIGN_IN_KEY, Reading, load_reading, needs_sign_in
from src.visualization.routes.access import ACCESS_KEY, access_bp, open_access, refuse_strangers

if TYPE_CHECKING:
    from flask.testing import FlaskClient

PASSWORD = "correct horse battery"
PAGE = {"X-Requested-By": "tapline"}

# What answers without a session when looking needs one. Whoever adds something here lets strangers in.
OPEN = {
    ("GET", "/"),
    ("GET", "/static/<path:filename>"),
    ("GET", "/api/health"),
    ("GET", "/api/session"),
    ("POST", "/api/session"),
    ("DELETE", "/api/session"),
}
WITH_ITS_OWN_CHECK = {
    ("POST", "/api/session/password"): "Sign in first",
    ("POST", "/mcp"): "access key",
    ("GET", "/mcp"): "POST",
    ("DELETE", "/mcp"): "POST",
}


class TestTheSetting:
    @pytest.mark.parametrize(
        ("host", "expected"),
        [
            ("127.0.0.1", False),
            ("127.0.0.2", False),
            ("::1", False),
            ("localhost", False),
            ("0.0.0.0", True),  # noqa: S104  the case that matters
            ("::", True),
            ("", True),
            ("192.0.2.7", True),
            ("2001:db8::7", True),
            ("dashboard.example", True),
            ("127.0.0.1.example", True),
        ],
    )
    def test_auto_is_open_only_on_the_own_machine(self, host: str, expected: bool) -> None:
        assert needs_sign_in(Reading.AUTO, host, behind_proxy=False) is expected

    def test_auto_needs_a_user_behind_a_proxy_which_lets_others_in(self) -> None:
        assert needs_sign_in(Reading.AUTO, "127.0.0.1", behind_proxy=True) is True

    @pytest.mark.parametrize("host", ["127.0.0.1", "192.0.2.7"])
    @pytest.mark.parametrize("behind_proxy", [True, False])
    def test_what_is_said_explicitly_holds_on_every_address(self, host: str, behind_proxy: bool) -> None:
        assert needs_sign_in(Reading.OPEN, host, behind_proxy=behind_proxy) is False
        assert needs_sign_in(Reading.SIGNED_IN, host, behind_proxy=behind_proxy) is True

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("", Reading.AUTO),
            ("[access]\n", Reading.AUTO),
            ('[access]\nreading = "auto"', Reading.AUTO),
            ('[access]\nreading = "open"', Reading.OPEN),
            ('[access]\nreading = "signed_in"', Reading.SIGNED_IN),
        ],
    )
    def test_it_comes_from_the_file(self, tmp_path: Path, text: str, expected: Reading) -> None:
        file = tmp_path / "dashboard.toml"
        file.write_text(text)

        assert load_reading(file) is expected

    @pytest.mark.parametrize(
        "text",
        [
            '[access]\nreading = "closed"',
            "[access]\nreading = true",
            '[access]\nraeding = "signed_in"',
            'access = "open"',
        ],
    )
    def test_a_mistake_stops_the_start_instead_of_opening_the_dashboard(self, tmp_path: Path, text: str) -> None:
        file = tmp_path / "dashboard.toml"
        file.write_text(text)

        with pytest.raises(ValueError, match="access"):
            load_reading(file)

    def test_the_shipped_file_says_auto(self) -> None:
        assert load_reading(Path("src/config/dashboard.toml")) is Reading.AUTO


@pytest.fixture(scope="module")
def prepared(tmp_path_factory: pytest.TempPathFactory) -> Path:
    place = tmp_path_factory.mktemp("prepared")
    shutil.copytree("src/config", place / "src/config", ignore=shutil.ignore_patterns("*.py", "__pycache__"))
    accounts = open_access(place / "data/dashboard.db", place / "src/config").accounts
    accounts.create("viewer", Role.VIEWER, actor=COMMAND_LINE, password=PASSWORD)
    return place


@pytest.fixture
def place(tmp_path: Path, prepared: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr("src.visualization.middleware.rate_limiter.allow", lambda _key: True)
    shutil.copytree(prepared, tmp_path, dirs_exist_ok=True)
    return tmp_path


@pytest.fixture
def app(place: Path) -> Flask:
    """An application with an endpoint nobody thought about."""
    app = Flask(__name__)
    register_middleware(app)
    app.before_request(refuse_strangers)
    app.register_blueprint(access_bp)
    app.extensions[ACCESS_KEY] = open_access(place / "data/dashboard.db", place / "src/config")

    @app.get("/api/new")
    def new() -> object:
        return jsonify({"secret": 1})

    return app


def sign_in(client: FlaskClient, name: str = "viewer", password: str = PASSWORD) -> None:
    answer = client.post("/api/session", json={"name": name, "password": password}, headers=PAGE)
    assert answer.status_code == 200


class TestTheGuard:
    def test_a_new_endpoint_is_protected_without_anybody_thinking_of_it(self, app: Flask) -> None:
        app.extensions[SIGN_IN_KEY] = True
        client = app.test_client()

        refused = client.get("/api/new")
        assert (refused.status_code, refused.get_json()) == (401, {"error": "Sign in first"})
        assert client.get("/api/does-not-exist").status_code == 401

        sign_in(client)
        assert client.get("/api/new").get_json() == {"secret": 1}
        assert client.get("/api/does-not-exist").status_code == 404

    def test_an_application_nobody_told_is_closed(self, app: Flask) -> None:
        assert SIGN_IN_KEY not in app.extensions
        assert app.test_client().get("/api/new").status_code == 401

    def test_open_means_open(self, app: Flask) -> None:
        app.extensions[SIGN_IN_KEY] = False
        assert app.test_client().get("/api/new").status_code == 200

    def test_a_made_up_or_ended_session_is_none(self, app: Flask) -> None:
        app.extensions[SIGN_IN_KEY] = True
        client = app.test_client()
        client.set_cookie("tapline_session", "made up")
        assert client.get("/api/new").status_code == 401

        sign_in(client)
        client.delete("/api/session", json={}, headers=PAGE)
        assert client.get("/api/new").status_code == 401

    def test_someone_with_a_first_password_chooses_their_own_before_looking(self, app: Flask) -> None:
        app.extensions[SIGN_IN_KEY] = True
        first = app.extensions[ACCESS_KEY].accounts.create("eve", Role.VIEWER, actor=COMMAND_LINE)
        client = app.test_client()
        sign_in(client, "eve", first)

        assert client.get("/api/new").status_code == 403
        body = {"current": first, "new": "a sentence of my own"}
        assert client.post("/api/session/password", json=body, headers=PAGE).status_code == 200
        assert client.get("/api/new").status_code == 200

    @pytest.mark.parametrize("needed", [True, False])
    def test_the_page_is_told_and_a_stranger_learns_nothing_else(self, app: Flask, needed: bool) -> None:
        app.extensions[SIGN_IN_KEY] = needed
        client = app.test_client()

        stranger = client.get("/api/session").get_json()
        assert stranger == {
            "user": None,
            "has_users": True,
            "needs_sign_in": needed,
            "code_enabled": None if needed else False,
        }

        sign_in(client)
        assert client.get("/api/session").get_json()["code_enabled"] is False


def _requests() -> set[tuple[str, str]]:
    return {
        (method, rule.rule)
        for rule in api_server.app.url_map.iter_rules()
        for method in rule.methods - {"HEAD", "OPTIONS"}
    }


def _address(rule: str) -> str:
    return re.sub(r"<(\w+:)?\w+>", lambda found: "1" if found[1] == "int:" else "x", rule)


class TestEveryRoute:
    @pytest.fixture
    def client(self, place: Path, monkeypatch: pytest.MonkeyPatch) -> FlaskClient:
        extensions = api_server.app.extensions
        access = open_access(place / "data/dashboard.db", place / "src/config")
        monkeypatch.setitem(extensions, ACCESS_KEY, access)
        monkeypatch.setitem(extensions, SIGN_IN_KEY, value=True)
        return api_server.app.test_client()

    def test_there_are_no_other_exceptions(self) -> None:
        assert _requests() >= OPEN | WITH_ITS_OWN_CHECK.keys()

    @pytest.mark.parametrize(("method", "rule"), sorted(_requests() - OPEN - WITH_ITS_OWN_CHECK.keys()))
    def test_is_refused_without_a_session(self, client: FlaskClient, method: str, rule: str) -> None:
        for one in (method, "HEAD", "OPTIONS"):
            answer = client.open(_address(rule), method=one, json={}, headers=PAGE)
            assert answer.status_code == 401, one
        assert client.open(_address(rule), method=method, json={}, headers=PAGE).get_json() == {
            "error": "Sign in first"
        }

    @pytest.mark.parametrize(("method", "rule"), sorted(OPEN - {("POST", "/api/session")}))
    def test_what_signing_in_needs_answers(self, client: FlaskClient, method: str, rule: str) -> None:
        address = rule.replace("<path:filename>", "js/main.js")
        assert client.open(address, method=method, json={}, headers=PAGE).status_code == 200

    @pytest.mark.parametrize(("request_", "text"), WITH_ITS_OWN_CHECK.items())
    def test_the_rest_asks_for_itself(self, client: FlaskClient, request_: tuple[str, str], text: str) -> None:
        method, rule = request_
        answer = client.open(rule, method=method, json={}, headers=PAGE)

        assert answer.status_code == (405 if text == "POST" else 401)
        assert text in answer.get_data(as_text=True)

    def test_a_viewer_may_look(self, client: FlaskClient) -> None:
        sign_in(client)
        # 503: let in, but there is no storage here
        assert client.get("/api/thumbnail/artifacts/x").status_code in {400, 404, 503}
        assert client.get("/api/buckets").status_code == 503
