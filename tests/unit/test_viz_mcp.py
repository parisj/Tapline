"""The interface for Claude: the protocol in its old and its new form, and who may do what."""

from __future__ import annotations

import base64
import json
import shutil
import threading
import tomllib
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock

import pytest
from flask import Flask

from src.access.accounts import COMMAND_LINE, Role
from src.visualization.middleware import register_middleware
from src.visualization.routes.access import ACCESS_KEY, access_bp, open_access
from src.visualization.routes.mcp import MODERN, SERVER, mcp_bp
from src.visualization.routes.pipeline import EXTENSION_KEY
from src.visualization.services.setup_service import SetupService
from src.visualization.tools import TOOLS

if TYPE_CHECKING:
    from flask.testing import FlaskClient
    from werkzeug.test import TestResponse

PASSWORD = "correct horse battery"
READ = {"get_overview", "get_processor", "processor_guide", "get_log", "check_integrity"}
EDIT = READ | {"evaluate_processor", "change_settings"}
DEVELOP = EDIT | {"watch_folder", "stop_watching", "add_client", "check_client", "read_processor_code"}
CODE = DEVELOP | {"create_processor", "change_processor_code"}


@pytest.fixture(scope="module")
def prepared(tmp_path_factory: pytest.TempPathFactory) -> Path:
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
    app.register_blueprint(mcp_bp)
    app.extensions[ACCESS_KEY] = open_access(tmp_path / "data/dashboard.db", tmp_path / "src/config", allow_code=True)
    prometheus = MagicMock(query=MagicMock(return_value=SimpleNamespace(success=False, data={})))
    app.extensions[EXTENSION_KEY] = SimpleNamespace(
        setup=SetupService(tmp_path / "src/config", prometheus), stats=MagicMock(by_processor=lambda _seconds: None)
    )
    return app


def key_of(app: Flask, user: str, role: Role | None = None) -> str:
    accounts = app.extensions[ACCESS_KEY].accounts
    return accounts.create_key(accounts.sign_in(user, PASSWORD, "a"), "Claude", role or Role(user), 30)


def ask(app: Flask, key: str | None, method: str, params: dict | None = None, **headers: str) -> TestResponse:
    """Send a request in the new form."""
    meta = {
        "io.modelcontextprotocol/protocolVersion": MODERN,
        "io.modelcontextprotocol/clientCapabilities": {},
    }
    params = {**(params or {}), "_meta": meta}
    sent = {"MCP-Protocol-Version": MODERN, "Mcp-Method": method}
    if "name" in params:
        sent["Mcp-Name"] = params["name"]
    if key:
        sent["Authorization"] = f"Bearer {key}"
    message = {"jsonrpc": "2.0", "id": 7, "method": method, "params": params}
    return app.test_client().post("/mcp", json=message, headers={**sent, **headers})


def call(app: Flask, key: str, tool: str, **arguments: Any) -> tuple[bool, str]:
    answer = ask(app, key, "tools/call", {"name": tool, "arguments": arguments})
    assert answer.status_code == 200, answer.get_json()
    body = answer.get_json()
    if "error" in body:
        return False, body["error"]["message"]
    return not body["result"]["isError"], body["result"]["content"][0]["text"]


class TestProtocol:
    def test_the_new_form(self, app: Flask) -> None:
        key = key_of(app, "viewer")
        found = ask(app, key, "server/discover").get_json()

        assert found["id"] == 7
        assert found["result"]["resultType"] == "complete"
        assert MODERN in found["result"]["supportedVersions"]
        assert found["result"]["_meta"]["io.modelcontextprotocol/serverInfo"]["name"] == "tapline"
        listed = ask(app, key, "tools/list").get_json()["result"]
        assert listed["cacheScope"] == "private"  # what is listed depends on who asks

    @pytest.mark.parametrize("version", ["2025-11-25", "2025-06-18", "2025-03-26"])
    def test_the_old_form(self, app: Flask, version: str) -> None:
        client, headers = app.test_client(), {"Authorization": f"Bearer {key_of(app, 'viewer')}"}

        def post(message: dict, **more: str) -> TestResponse:
            return client.post("/mcp", json={"jsonrpc": "2.0", **message}, headers={**headers, **more})

        hello = {"protocolVersion": version, "capabilities": {}, "clientInfo": {"name": "x", "version": "1"}}
        begun = post({"id": 0, "method": "initialize", "params": hello})
        assert begun.get_json()["result"]["protocolVersion"] == version
        assert "Mcp-Session-Id" not in begun.headers
        ready = post({"method": "notifications/initialized"}, **{"MCP-Protocol-Version": version})
        assert (ready.status_code, ready.data) == (202, b"")
        listed = post({"id": "a", "method": "tools/list"}, **{"MCP-Protocol-Version": version}).get_json()
        assert listed["id"] == "a"
        assert {tool["name"] for tool in listed["result"]["tools"]} == READ
        assert "resultType" not in listed["result"]
        assert post({"id": 2, "method": "ping"}).get_json()["result"] == {}

    @pytest.mark.parametrize(
        ("change", "code"),
        [
            ({"MCP-Protocol-Version": "2025-11-25"}, -32020),
            ({"Mcp-Method": "tools/call"}, -32020),
        ],
    )
    def test_headers_have_to_match(self, app: Flask, change: dict[str, str], code: int) -> None:
        answer = ask(app, key_of(app, "viewer"), "tools/list", **change)

        assert (answer.status_code, answer.get_json()["error"]["code"]) == (400, code)

    def test_the_name_of_a_tool_can_be_encoded(self, app: Flask) -> None:
        key, name = key_of(app, "viewer"), base64.b64encode(b"get_log").decode()
        params = {"name": "get_log", "arguments": {}}
        assert ask(app, key, "tools/call", params, **{"Mcp-Name": f"=?base64?{name}?="}).status_code == 200
        assert ask(app, key, "tools/call", params, **{"Mcp-Name": "other"}).status_code == 400

    def test_an_unknown_version_is_answered_with_the_known_ones(self, app: Flask) -> None:
        meta = {"io.modelcontextprotocol/protocolVersion": "1900-01-01"}
        answer = app.test_client().post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {"_meta": meta}},
            headers={"Authorization": f"Bearer {key_of(app, 'viewer')}", "MCP-Protocol-Version": "1900-01-01"},
        )
        assert answer.status_code == 400
        assert answer.get_json()["error"]["code"] == -32022
        assert MODERN in answer.get_json()["error"]["data"]["supported"]

    def test_an_unknown_method_is_not_found(self, app: Flask) -> None:
        answer = ask(app, key_of(app, "viewer"), "resources/list")
        assert (answer.status_code, answer.get_json()["error"]["code"]) == (404, -32601)

    @pytest.mark.parametrize(
        "body",
        ["", "x", "[]", "[" * 90_000, "{}", '{"jsonrpc":"2.0","method":5}', '{"jsonrpc":"2.0","id":[],"method":"x"}'],
    )
    def test_nonsense_is_no_fault(self, app: Flask, body: str) -> None:
        answer = app.test_client().post(
            "/mcp",
            data=body,
            content_type="application/json",
            headers={"Authorization": f"Bearer {key_of(app, 'viewer')}"},
        )
        assert answer.status_code == 400

    def test_there_is_no_stream(self, app: Flask) -> None:
        assert app.test_client().get("/mcp").status_code == 405

    def test_the_version_is_the_one_of_the_project(self) -> None:
        assert SERVER["version"] == tomllib.loads(Path("pyproject.toml").read_text())["project"]["version"]

    def test_every_definition_is_complete(self) -> None:
        for tool in TOOLS:
            shown = tool.described()
            assert set(shown["inputSchema"]["required"]) <= shown["inputSchema"]["properties"].keys()
            assert all("description" in rule for rule in shown["inputSchema"]["properties"].values())
            assert shown["annotations"]["readOnlyHint"] is not shown["annotations"]["destructiveHint"]
            if tool.changes:
                assert "reason" in shown["inputSchema"]["required"]


class TestKeys:
    @pytest.mark.parametrize("key", [None, "", "tapline_wrong"])
    def test_without_a_valid_key_nothing_is_said(self, app: Flask, key: str | None) -> None:
        answer = ask(app, key, "tools/list")
        assert answer.status_code == 401
        assert answer.headers["WWW-Authenticate"].startswith("Bearer")

    def test_a_session_is_no_key_and_a_key_no_session(self, app: Flask) -> None:
        token = app.extensions[ACCESS_KEY].accounts.sign_in("admin", PASSWORD, "a")
        assert ask(app, token, "tools/list").status_code == 401
        client = app.test_client()
        client.set_cookie("tapline_session", key_of(app, "admin"))
        assert client.get("/api/users").status_code == 401

    def test_another_website_is_refused(self, app: Flask) -> None:
        key = key_of(app, "viewer")
        assert ask(app, key, "tools/list", Origin="https://evil.example").status_code == 403
        assert ask(app, key, "tools/list", Origin="http://localhost").status_code == 200

    def test_a_key_cannot_do_more_than_its_owner(self, app: Flask) -> None:
        with pytest.raises(ValueError, match="no longer"):
            key_of(app, "editor", Role.DEVELOPER)

    def test_a_key_follows_its_owner(self, app: Flask) -> None:
        accounts = app.extensions[ACCESS_KEY].accounts
        key = key_of(app, "developer")
        accounts.change_user("developer", "admin", role=Role.VIEWER)
        assert {tool["name"] for tool in ask(app, key, "tools/list").get_json()["result"]["tools"]} == READ
        accounts.change_user("developer", "admin", active=False)
        assert ask(app, key, "tools/list").status_code == 401

    def test_a_new_password_from_an_administrator_ends_the_keys(self, app: Flask) -> None:
        key = key_of(app, "editor")
        app.extensions[ACCESS_KEY].accounts.reset_password("editor", "admin")
        assert ask(app, key, "tools/list").status_code == 401

    def test_a_key_ends(self, app: Flask) -> None:
        accounts = app.extensions[ACCESS_KEY].accounts
        key = key_of(app, "viewer")
        now = accounts._now
        accounts._now = lambda: now() + 31 * 86400
        assert ask(app, key, "tools/list").status_code == 401

    def test_keys_are_managed_by_their_owner(self, app: Flask) -> None:
        def client_of(user: str) -> FlaskClient:
            client = app.test_client()
            client.post(
                "/api/session", json={"name": user, "password": PASSWORD}, headers={"X-Requested-By": "tapline"}
            )
            return client

        page = {"X-Requested-By": "tapline"}
        own, other = client_of("editor"), client_of("admin")
        made = own.post("/api/keys", json={"name": "Claude", "role": "viewer", "days": 90}, headers=page)
        key = made.get_json()["key"]
        [listed] = own.get("/api/keys").get_json()["keys"]
        assert (listed["name"], listed["role"]) == ("Claude", "viewer")
        assert key not in own.get("/api/keys").get_data(as_text=True)
        assert ask(app, key, "tools/list").status_code == 200
        assert other.delete(f"/api/keys/{listed['id']}", json={}, headers=page).status_code == 409
        assert own.delete(f"/api/keys/{listed['id']}", json={}, headers=page).status_code == 200
        assert ask(app, key, "tools/list").status_code == 401
        for wrong in ({"name": "x", "role": "admin", "days": 90}, {"name": "x", "role": "viewer", "days": 5}):
            assert own.post("/api/keys", json=wrong, headers=page).status_code == 409


class TestTools:
    @pytest.mark.parametrize(
        ("user", "tools"), [("viewer", READ), ("editor", EDIT), ("developer", CODE), ("admin", CODE)]
    )
    def test_each_role_has_its_tools_and_no_others(self, app: Flask, user: str, tools: set[str]) -> None:
        key = key_of(app, user)
        assert {tool["name"] for tool in ask(app, key, "tools/list").get_json()["result"]["tools"]} == tools
        for tool in {tool.name for tool in TOOLS} - tools:
            assert call(app, key, tool) == (False, "There is no such tool, or your role does not allow it")

    def test_tools_for_code_are_missing_when_it_is_switched_off(self, app: Flask, tmp_path: Path) -> None:
        app.extensions[ACCESS_KEY] = open_access(tmp_path / "data/dashboard.db", tmp_path / "src/config")
        key = key_of(app, "admin")
        assert {tool["name"] for tool in ask(app, key, "tools/list").get_json()["result"]["tools"]} == DEVELOP
        ok, text = call(app, key, "evaluate_processor", processor="blob_detection", code="x")
        assert not ok
        assert "DASHBOARD_ALLOW_CODE" in text

    def test_an_editor_cannot_run_code_by_trying_it(self, app: Flask) -> None:
        ok, text = call(app, key_of(app, "editor"), "evaluate_processor", processor="blob_detection", code="x")
        assert not ok
        assert "developer" in text

    def test_settings_are_changed_and_logged_with_the_key(self, app: Flask, tmp_path: Path) -> None:
        key = key_of(app, "editor")
        ok, text = call(
            app,
            key,
            "change_settings",
            processor="blob_detection",
            before={"detector.min_area": 100},
            settings={"detector.min_area": 250},
            reason="Dust counted",
        )

        assert ok
        assert json.loads(text)["saved"] == {"detector.min_area": {"before": 100, "after": 250}}
        assert "restart" in json.loads(text)["next"]
        assert "min_area = 250.0" in (tmp_path / "src/config/algorithms/blob_detection.toml").read_text()
        [entry, *_] = json.loads(call(app, key, "get_log", limit=1)[1])
        assert (entry["actor"], entry["via"], entry["reason"]) == ("editor", "Claude", "Dust counted")

    def test_a_wrong_setting_is_explained(self, app: Flask) -> None:
        ok, text = call(
            app,
            key_of(app, "editor"),
            "change_settings",
            processor="blob_detection",
            before={"detector.min_area": 100},
            settings={"detector.min_area": -1},
            reason="because",
        )
        assert not ok
        assert "at least 0" in text

    @pytest.mark.parametrize(
        ("arguments", "reason"),
        [
            ({}, "Missing: processor"),
            ({"processor": 5}, "processor must be of the type string"),
            ({"processor": "blob_detection", "range": "9y"}, "range must be one of"),
            ({"processor": "blob_detection", "x": 1}, "has no argument x"),
            ({"processor": "nope"}, "There is no processor nope"),
            ({"processor": "\ud800"}, "cannot be stored"),
        ],
    )
    def test_wrong_arguments_are_explained(self, app: Flask, arguments: dict, reason: str) -> None:
        ok, text = call(app, key_of(app, "viewer"), "get_processor", **arguments)
        assert not ok
        assert reason in text

    def test_what_is_unknown_is_not_zero(self, app: Flask) -> None:
        found = json.loads(call(app, key_of(app, "viewer"), "get_processor", processor="blob_detection")[1])
        assert found["results"] is None
        assert found["folders"][0]["settings"][0]["meaning"]

    def test_the_guide_has_the_rules_and_an_example(self, app: Flask) -> None:
        _, text = call(app, key_of(app, "viewer"), "processor_guide")
        assert "class PartSize(Processor)" in text
        assert "## Measurements" in text

    def test_a_folder_can_be_added(self, app: Flask, tmp_path: Path) -> None:
        ok, text = call(
            app,
            key_of(app, "developer"),
            "watch_folder",
            processor="blob_detection",
            folder="input/line2",
            reason="Second camera",
        )
        assert ok, text
        assert (tmp_path / "input/line2").is_dir()
        assert "[route.line2]" in (tmp_path / "src/config/routes.toml").read_text()

    def test_a_password_never_gets_into_an_answer(self, app: Flask, tmp_path: Path) -> None:
        path = tmp_path / "src/config/kafka.toml"
        path.write_text(
            path.read_text().replace('protocol = "PLAINTEXT"', 'protocol = "PLAINTEXT"\nsasl_password = "hunter2"')
        )
        key = key_of(app, "admin")
        for tool, arguments in (
            ("get_overview", {}),
            ("get_processor", {"processor": "blob_detection"}),
            ("get_log", {}),
        ):
            assert "hunter2" not in call(app, key, tool, **arguments)[1]

    def test_a_value_changed_meanwhile_is_not_overwritten(self, app: Flask) -> None:
        key, asked = key_of(app, "editor"), {"processor": "blob_detection", "reason": "because"}
        seen = {"before": {"detector.min_area": 100}, "settings": {"detector.min_area": 250}}
        assert call(app, key, "change_settings", **asked, **seen)[0]

        ok, text = call(app, key, "change_settings", **asked, **{**seen, "settings": {"detector.min_area": 300}})

        assert not ok
        assert "Someone changed this to 250" in text

    @pytest.mark.parametrize(
        "folder",
        [
            "logs",
            "input/a\x01b",
            "input/file",
            "input/file/x",
            "input/" + "x" * 300,
            "input/link",
            "/tmp/x",
            "input/../src/x",
        ],
    )
    def test_a_folder_has_to_be_a_real_one_below_input(self, app: Flask, tmp_path: Path, folder: str) -> None:
        (tmp_path / "input").mkdir(exist_ok=True)
        (tmp_path / "input/file").write_text("x")
        (tmp_path / "input/link").symlink_to(tmp_path / "src")
        before = (tmp_path / "src/config/pipeline.toml").read_bytes()

        ok, _ = call(
            app, key_of(app, "developer"), "watch_folder", processor="blob_detection", folder=folder, reason="because"
        )

        assert not ok
        assert (tmp_path / "src/config/pipeline.toml").read_bytes() == before

    def test_a_folder_can_be_left_and_taken_up_again(self, app: Flask, tmp_path: Path) -> None:
        key = key_of(app, "developer")
        files = {name: (tmp_path / "src/config" / name).read_text() for name in ("pipeline.toml", "routes.toml")}
        watch = {"processor": "blob_detection", "folder": "input/line2", "reason": "because"}
        assert call(app, key, "watch_folder", **watch)[0]
        assert call(app, key, "stop_watching", folder="line2", reason="The camera is gone")[0]

        assert {name: (tmp_path / "src/config" / name).read_text() for name in files} == files
        assert (tmp_path / "input/line2").is_dir()
        assert call(app, key, "watch_folder", **watch)[0]

    @pytest.mark.parametrize("origin", ["http://[", "null", "x"])
    def test_an_odd_origin_is_no_fault(self, app: Flask, origin: str) -> None:
        assert ask(app, key_of(app, "viewer"), "tools/list", Origin=origin).status_code == 403

    def test_a_request_that_is_too_large_is_refused(self, app: Flask) -> None:
        answer = ask(app, key_of(app, "viewer"), "tools/list", {"x": "y" * 600_000})
        assert answer.status_code == 413

    def test_folders_added_at_the_same_time_are_all_kept(self, app: Flask, tmp_path: Path) -> None:
        key = key_of(app, "developer")
        done: list[bool] = []

        def add(i: int) -> None:
            arguments = {"processor": "blob_detection", "folder": f"input/line{i}", "reason": "because"}
            done.append(call(app, key, "watch_folder", **arguments)[0])

        threads = [threading.Thread(target=add, args=(i,)) for i in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        assert done == [True] * 6
        directories = tomllib.loads((tmp_path / "src/config/pipeline.toml").read_text())["directories"]
        assert {f"line{i}" for i in range(6)} <= directories.keys()

    def test_broken_settings_are_a_reason_and_no_fault(self, app: Flask, tmp_path: Path) -> None:
        (tmp_path / "src/config/algorithms/edge_detection.toml").write_text("[broken")
        asked = {"processor": "blob_detection", "folder": "input/x", "reason": "because"}
        ok, text = call(app, key_of(app, "developer"), "watch_folder", **asked)
        assert not ok
        assert "edge_detection" in text

    def test_a_folder_written_in_another_way_is_not_half_removed(self, app: Flask, tmp_path: Path) -> None:
        path = tmp_path / "src/config/pipeline.toml"
        path.write_text(path.read_text().replace("\nblob_detection =", '\n"blob_detection" ='))
        routes = (tmp_path / "src/config/routes.toml").read_bytes()
        ok, text = call(app, key_of(app, "developer"), "stop_watching", folder="blob_detection", reason="because")
        assert not ok
        assert "by hand" in text
        assert (tmp_path / "src/config/routes.toml").read_bytes() == routes
