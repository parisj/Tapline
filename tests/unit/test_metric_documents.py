"""Keys of the documents of a metric."""

from __future__ import annotations

import json
import random
import re

import pytest

from src.storage.metric_documents import (
    Metric,
    decode_part,
    document_key,
    encode_part,
    facts_in,
    facts_of,
    is_document_key,
    is_old_folder,
    metadata_of,
)

AWKWARD = [
    "blob_count", "f1-score", "1.0.0", "", " ", ".", "..", "...", "a..b", "a.b", "a/b", "a%2Fb", "%", "%-", "%2E",
    "größe", "日本語", "a\nb", "\x00", "\\", "a?b&c=d#e", "\ud800", "😀", "A", "a", "+", "a b", "a+b", "~", "'", '"',
    "%layout", "ab", "10", "1", "abc", "AB", "%61b",
    "x" * 200, "x" * 201, "x" * 5000, "ö" * 300, "x" * 120 + "%-", "<b>",
]  # fmt: skip


def test_every_name_is_safe_in_a_key_and_none_shares_it_with_another() -> None:
    encoded = [encode_part(name) for name in AWKWARD]

    assert len(set(encoded)) == len(set(AWKWARD))
    for part in encoded:
        assert re.fullmatch(r"[A-Za-z0-9._%-]{1,255}", part)
        assert part != "."
        assert ".." not in part
        assert not is_old_folder(part)


@pytest.mark.parametrize("name", AWKWARD)
def test_a_name_can_be_read_back_unless_it_was_cut(name: str) -> None:
    is_cut = len(name.encode("utf-8", "surrogatepass")) > 200
    assert decode_part(encode_part(name)) == (None if is_cut else name)


def test_random_names_can_be_read_back() -> None:
    chance = random.Random(1)
    for _ in range(3000):
        name = "".join(chance.choice("ab.%-_/ 2EFé") for _ in range(chance.randrange(12)))
        assert decode_part(encode_part(name)) == name


def test_the_usual_key_can_be_read_by_people() -> None:
    key = document_key(Metric("blob_detection", "1.0.0", "blob_count"), 1_767_270_660, "x")

    assert re.fullmatch(r"blob_detection/1\.0\.0/blob_count/2026-01-01/123100-[0-9a-f]{12}\.json", key)
    assert is_document_key(key)


@pytest.mark.parametrize(("start", "folder"), [(0, "1970-01-01/000000"), (-1.5, "1969-12-31/235958")])
def test_any_start_has_a_place(start: float, folder: str) -> None:
    assert f"/{folder}-" in document_key(Metric("p", "1", "m"), start, "")


def test_the_identity_keeps_documents_of_a_window_apart() -> None:
    metric = Metric("p", "1", "m")

    assert document_key(metric, 0, "a") == document_key(metric, 0, "a") != document_key(metric, 0, "b")


@pytest.mark.parametrize("key", ["ab/cd/" + "0" * 64, "audit/2026/x/2026-01-01/a.json", "%layout/migrated.json"])
def test_other_objects_are_told_apart(key: str) -> None:
    assert not is_document_key(key)


def test_names_that_are_no_text_become_text() -> None:
    assert Metric.of({"processor_name": 5, "metric_name": None}) == ("5", "0.0.0", "unknown")


def test_the_metadata_say_what_a_list_needs() -> None:
    summary = {"count": 3, "numeric_count": 2, "sum": 3.5, "min": 1.0, "max": 2.5, "p95": 2.4}
    document = {"aggregation_mask": 3, "window_start_unix": 60, "window_end_unix": 120, "summary": summary}
    listed = {f"x-amz-meta-{name}": value for name, value in metadata_of({**document, "values": [1.0, 2.5]}).items()}

    assert facts_in(listed) == {**document, "summary": {k: v for k, v in summary.items() if k != "p95"}}


def test_strange_numbers_are_unknown() -> None:
    document = {"aggregation_mask": "ä" * 5000, "summary": {"sum": float("nan"), "min": 10**400, "count": 1}}

    facts = facts_of(document)

    assert facts["aggregation_mask"] is None
    assert facts["summary"] == {"sum": None, "min": None, "count": 1}
    assert len(json.dumps(facts)) < 1000


@pytest.mark.parametrize("metadata", [{}, {"x-amz-meta-facts": "no json"}, {"x-amz-meta-facts": "[]"}])
def test_metadata_from_elsewhere_are_not_facts(metadata: dict[str, str]) -> None:
    assert facts_in(metadata) is None
