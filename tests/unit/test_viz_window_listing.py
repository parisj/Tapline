"""An open page asks again every 30 seconds. It must see what is new without listing everything."""

from __future__ import annotations

from typing import Any

import pytest

from src.storage.metric_documents import place_in_time
from src.visualization.window_listing import ALL_AGAIN_SECONDS, WindowListing

PREFIX = "p/1/m/"
DAY = 86_400


class Storage:
    """Lists keys in order and counts how many it had to name."""

    def __init__(self) -> None:
        self.etags: dict[str, str] = {}
        self.listed = 0
        self.is_away = False

    def add(self, at: float, etag: str = "1") -> str:
        key = f"{PREFIX}{place_in_time(at)}-abc.json"
        self.etags[key] = etag
        return key

    def iter_objects(self, _bucket: str, prefix: str, *, start_after: str, with_metadata: bool) -> Any:
        assert with_metadata
        if self.is_away:
            raise ConnectionError
        for key in sorted(self.etags):
            if key.startswith(prefix) and key > start_after:
                self.listed += 1
                yield {"key": key, "etag": self.etags[key], "metadata": {}, "size": 1}


class Bench:
    def __init__(self) -> None:
        self.now = 1_767_268_800.0
        self.storage = Storage()
        self.old = [self.storage.add(self.now - 60 * minutes) for minutes in range(1000, 200, -1)]
        self.listing = WindowListing(self.storage, clock=lambda: self.now)  # type: ignore[arg-type]

    def keys(self, since: float = 2 * DAY, until: float | None = None) -> list[str]:
        end = None if until is None else f"{PREFIX}{place_in_time(self.now - until)}"
        found = self.listing.between("aggregates", PREFIX, f"{PREFIX}{place_in_time(self.now - since)}", end)
        return [one["key"] for one in found]


@pytest.fixture
def bench() -> Bench:
    return Bench()


def test_what_is_new_is_found_without_listing_the_rest_again(bench: Bench) -> None:
    assert bench.keys() == bench.old
    bench.storage.listed = 0
    new = bench.storage.add(bench.now - 60)

    assert bench.keys() == [*bench.old, new]
    assert bench.storage.listed == 1


def test_a_recent_window_that_was_replaced_or_removed_is_noticed(bench: Bench) -> None:
    recent, gone = bench.storage.add(bench.now - 120), bench.storage.add(bench.now - 60)
    bench.keys()
    bench.storage.etags[recent] = "2"
    del bench.storage.etags[gone]

    found = bench.listing.between("aggregates", PREFIX, PREFIX)

    assert (found[-1]["key"], found[-1]["etag"]) == (recent, "2")


def test_a_late_document_of_an_old_window_is_found_when_all_are_listed_again(bench: Bench) -> None:
    bench.keys()
    late = bench.storage.add(bench.now - 900 * 60 - 30)
    before = bench.keys()
    assert late not in before

    bench.now += ALL_AGAIN_SECONDS

    assert bench.keys() == sorted([*bench.old, late])


def test_a_longer_range_lists_only_what_is_missing_before_it(bench: Bench) -> None:
    newest = bench.keys(since=300 * 60)
    assert newest == bench.old[-100:]
    bench.storage.listed = 0

    assert bench.keys() == bench.old
    assert bench.storage.listed == 700 + 1
    assert bench.keys(since=300 * 60) == newest


def test_a_part_ends_before_the_given_key(bench: Bench) -> None:
    bench.keys(since=300 * 60)

    assert bench.keys(since=500 * 60, until=400 * 60) == bench.old[-300:-200]


def test_after_an_outage_of_the_storage_nothing_is_missing(bench: Bench) -> None:
    bench.keys(since=300 * 60)
    bench.storage.is_away = True
    for since in (300 * 60, 2 * DAY):
        with pytest.raises(ConnectionError):
            bench.keys(since=since)

    bench.storage.is_away = False

    assert bench.keys() == bench.old


def test_memory_has_a_limit(bench: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("src.visualization.window_listing._MOST_REMEMBERED", 100)

    assert bench.keys() == bench.old
    assert bench.keys() == bench.old
    assert len(bench.listing._known) == 1
