"""Many people can look at the page while one check runs."""

from __future__ import annotations

import threading

import pytest

from src.audit.one_at_a_time import OneAtATime


def test_who_comes_while_a_check_runs_gets_the_last_result_at_once() -> None:
    guard: OneAtATime[str] = OneAtATime()
    assert guard.run(lambda: "first") == "first"
    has_begun, may_end = threading.Event(), threading.Event()

    def slow() -> str:
        has_begun.set()
        assert may_end.wait(5)
        return "second"

    worker = threading.Thread(target=guard.run, args=(slow,))
    worker.start()
    assert has_begun.wait(5)

    assert guard.run(lambda: "never") == "first"

    may_end.set()
    worker.join(5)
    assert guard.run(lambda: "third") == "third"


def test_the_first_result_is_waited_for() -> None:
    guard: OneAtATime[str] = OneAtATime()
    has_begun, may_end = threading.Event(), threading.Event()
    found: list[str] = []

    def slow() -> str:
        has_begun.set()
        assert may_end.wait(5)
        return "first"

    workers = [threading.Thread(target=lambda: found.append(guard.run(slow))) for _ in range(2)]
    for worker in workers:
        worker.start()
    assert has_begun.wait(5)
    may_end.set()
    for worker in workers:
        worker.join(5)

    assert found == ["first", "first"]


def test_after_a_failure_no_older_result_is_shown() -> None:
    """Otherwise the page would say that all is well while the storage is away."""
    guard: OneAtATime[str] = OneAtATime()
    guard.run(lambda: "first")

    def fail() -> str:
        raise ConnectionError

    with pytest.raises(ConnectionError):
        guard.run(fail)

    assert guard.last is None
