"""What the page Security learns: three independent answers."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from src.visualization import api_server
from src.visualization.reading import SIGN_IN_KEY
from src.visualization.routes.access import ACCESS_KEY
from src.visualization.routes.integrity import INTEGRITY_KEY, integrity_of
from tools.demo import create_demo

if TYPE_CHECKING:
    from collections.abc import Iterator

    from flask.testing import FlaskClient


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[FlaskClient]:
    monkeypatch.setattr("src.visualization.middleware.rate_limiter.allow", lambda _key: True)
    yield create_demo("data").test_client()


def ask(client: FlaskClient) -> dict:
    answer = client.get("/api/integrity")
    assert answer.status_code == 200
    return answer.get_json()


def test_the_demo_is_checked_for_real(client: FlaskClient) -> None:
    body = ask(client)

    events, files, changes = body["events"], body["files"], body["changes"]
    assert body.keys() == {"events", "files", "changes"}
    assert (events["status"], events["problems"], events["waiting"]) == ("valid", [], 0)
    assert events["newest_sequence"] >= events["events"] > 0
    assert (files["status"], files["waiting"], files["problems"]) == ("valid", 0, [])
    assert files["files"] == files["checked"] > 0
    assert len(files["recent"]) == 25
    assert all(file["matches"] is True and len(file["hash"]) == 64 for file in files["recent"])
    assert files["recent"][0]["stored_at"] > files["recent"][-1]["stored_at"]
    assert (changes["status"], changes["old_entries"]) == ("valid", 0)
    assert len(events["newest_hash"]) == len(changes["newest_hash"]) == 64
    for time in (events["newest_at"], files["newest_check_at"], changes["newest_at"]):
        assert time.endswith("+00:00")


def test_the_fields_are_those_the_page_was_promised(client: FlaskClient) -> None:
    body = ask(client)
    assert body["events"].keys() == {
        "status", "events", "old_events", "missing_events", "waiting", "newest_at", "newest_sequence", "newest_hash",
        "problems",
    }  # fmt: skip
    assert body["files"].keys() == {
        "status", "files", "checked", "bytes", "waiting", "oldest_check_at", "newest_check_at", "problems", "recent",
    }  # fmt: skip
    assert body["changes"].keys() == {"status", "entries", "old_entries", "newest_at", "newest_hash", "problems"}


def test_a_storage_that_is_away_leaves_the_log_of_changes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("src.visualization.middleware.rate_limiter.allow", lambda _key: True)
    body = ask(create_demo("down").test_client())

    assert (body["events"]["status"], body["files"]["status"]) == ("unknown", "unknown")
    assert (body["events"]["events"], body["files"]["files"]) == (None, None)  # unknown, and not zero
    assert body["events"].keys() == {
        "status", "events", "old_events", "missing_events", "waiting", "newest_at", "newest_sequence", "newest_hash",
        "problems",
    }  # fmt: skip
    assert (body["files"]["recent"], body["files"]["problems"]) == ([], [])
    assert body["changes"]["status"] == "valid"


def test_before_the_storage_is_connected_its_parts_are_unknown(
    client: FlaskClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delitem(api_server.app.extensions, INTEGRITY_KEY)

    body = ask(client)
    assert (body["events"]["status"], body["files"]["status"], body["changes"]["status"]) == (
        "unknown", "unknown", "valid",
    )  # fmt: skip


def test_a_fault_in_one_part_does_not_hide_the_others(client: FlaskClient, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken() -> None:
        raise ValueError

    monkeypatch.setattr(api_server.app.extensions[INTEGRITY_KEY].files, "run", broken)

    body = ask(client)
    assert (body["events"]["status"], body["files"]["status"]) == ("valid", "unknown")


def test_it_needs_a_sign_in_like_everything_else(client: FlaskClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(api_server.app.extensions, SIGN_IN_KEY, value=True)

    assert client.get("/api/integrity").status_code == 401


def test_claude_gets_the_same_answer(client: FlaskClient) -> None:
    with api_server.app.app_context():
        access = api_server.app.extensions[ACCESS_KEY]
        assert json.loads(json.dumps(integrity_of(access.journal))) == ask(client)
