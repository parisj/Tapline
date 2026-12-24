"""What the page System learns about the stored history. The checks themselves are in test_audit_log.py."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

import pytest
from flask import Flask

from src.audit.chain import Kind
from src.audit.log import AuditLog, part_key
from src.domain.events import EventEnvelope, EventType, compute_content_hash
from src.visualization.routes.audit import audit_bp, init_blueprint
from src.visualization.services.prometheus_service import PrometheusQueryResult
from tools.demo import DemoStorage

if TYPE_CHECKING:
    from collections.abc import Iterator

    from flask.testing import FlaskClient


@pytest.fixture
def client() -> Iterator[FlaskClient]:
    app = Flask(__name__)
    app.register_blueprint(audit_bp)
    init_blueprint(None)
    yield app.test_client()
    init_blueprint(None)


@pytest.fixture
def storage() -> DemoStorage:
    return DemoStorage(reachable=True)


def prometheus_counting(events: int | None, *, reachable: bool = True) -> MagicMock:
    rows = [] if events is None else [{"value": [0, str(events)]}]
    answer = {"status": "success" if reachable else "error", "data": {"result": rows}}
    return MagicMock(query=MagicMock(return_value=PrometheusQueryResult(success=reachable, data=answer)))


def record(storage: DemoStorage, *, old: int = 0, new: int = 0) -> AuditLog:
    log = AuditLog.open(storage)
    for i in range(old + new):
        data = EventEnvelope.create(EventType.TASK_STARTED, "inbox", {"task_id": f"t-{i}"}).to_dict()
        if i < old:
            del data["hash_version"]
            data["content_hash"] = compute_content_hash(data["payload"])
        log.add(0, i, json.dumps(data).encode())
    log.save()
    return log


def verify(client: FlaskClient) -> dict:
    answer = client.get("/api/audit/verify")
    assert answer.status_code == 200
    return answer.get_json()


def test_without_a_storage_it_says_so(client: FlaskClient) -> None:
    assert client.get("/api/audit/verify").status_code == 503


def test_storage_outage_is_not_an_empty_history(client: FlaskClient, storage: DemoStorage) -> None:
    storage._reachable = False
    init_blueprint(storage)

    assert client.get("/api/audit/verify").status_code == 503


def test_no_events(client: FlaskClient, storage: DemoStorage) -> None:
    init_blueprint(storage)

    body = verify(client)
    assert (body["status"], body["event_count"], body["verified"]) == ("no_events", 0, False)


@pytest.mark.parametrize("reachable", [True, False])
def test_a_count_nobody_answers_is_unknown_not_zero(client: FlaskClient, storage: DemoStorage, reachable: bool) -> None:
    init_blueprint(storage, prometheus_counting(None, reachable=reachable))

    assert verify(client)["kafka_events"] is None


def test_events_that_are_only_in_kafka_are_not_verified(client: FlaskClient, storage: DemoStorage) -> None:
    init_blueprint(storage, prometheus_counting(42))

    body = verify(client)
    assert (body["status"], body["kafka_events"], body["verified"]) == ("kafka_only", 42, False)


def test_a_stored_history_is_verified(client: FlaskClient, storage: DemoStorage) -> None:
    record(storage, new=3)
    init_blueprint(storage, prometheus_counting(42))

    body = verify(client)
    assert (body["status"], body["verified"], body["event_count"], body["errors"]) == ("valid", True, 3, [])
    assert body["newest_at"] is not None


def test_events_with_the_old_hash_are_named_and_not_called_forged(client: FlaskClient, storage: DemoStorage) -> None:
    record(storage, old=2, new=3)
    init_blueprint(storage)

    body = verify(client)
    assert (body["status"], body["old_events"], body["event_count"]) == ("valid", 2, 5)


def test_a_changed_history_is_named(client: FlaskClient, storage: DemoStorage) -> None:
    record(storage, new=3)
    document = json.loads(storage.retrieve_by_key("audit", part_key(1)))
    document["entries"][1]["content"] = document["entries"][1]["content"].replace("t-1", "t-9")
    storage.put("audit", part_key(1), json.dumps(document).encode(), "application/json", 0)
    init_blueprint(storage)

    body = verify(client)
    assert (body["status"], body["verified"]) == ("invalid", False)
    assert "Entry 2 was changed" in body["errors"]


def test_a_history_with_known_gaps_is_not_verified(client: FlaskClient, storage: DemoStorage) -> None:
    log = record(storage, new=3)
    log.note(Kind.MISSING, 0, "Kafka had deleted 4 events", missing=4)
    log.save()
    init_blueprint(storage)

    body = verify(client)
    assert (body["status"], body["missing_events"], body["verified"]) == ("incomplete", 4, False)
