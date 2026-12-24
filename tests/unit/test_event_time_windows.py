"""Windows by the time of the measurement, for both applications that store measurements.

The aggregation and the collector run as a whole, on a Kafka that keeps offsets and notes and delivers what is not
committed again. Killing a process means that it can neither store nor commit any more.
"""

from __future__ import annotations

import json
import random
import threading
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import MagicMock

import pytest
from confluent_kafka import KafkaException

import src.app.flink_aggregation as fa
import src.app.metric_values_collector as mvc
from src.app import event_windows, stored_offsets, unstored_windows
from src.app.event_windows import COLLECT_SEC, MAX_AHEAD_SEC
from tests.unit.aggregation_fakes import FakeBroker, FakeClock, FakeStorage
from tests.unit.kafka_doubles import kafka_config

NOON = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)


class App:
    """One of the two applications with its surroundings, which outlive a run."""

    def __init__(self, name: str, monkeypatch: pytest.MonkeyPatch) -> None:
        self.name = name
        self.clock = FakeClock()
        self.storage = FakeStorage()
        self.broker = FakeBroker(self.clock)
        monkeypatch.setattr(unstored_windows, "RETRY_INTERVAL_SEC", 0.0)
        monkeypatch.setattr(mvc, "Consumer", self.broker.consumer)
        monkeypatch.setattr("src.streaming.consumer.Consumer", self.broker.consumer)
        monkeypatch.setattr(fa, "MinioStorageService", lambda _config: self.storage)
        monkeypatch.setattr(fa, "EventProducer", MagicMock())

    def run(self, script: list[Any], lateness: int = 0) -> None:
        self.broker.script = script
        self.broker.stop_event = stop = threading.Event()
        flink = MagicMock(tumbling_size_sec=60, allowed_lateness_sec=lateness, kafka_consumer_group="group")
        if self.name == "aggregation":
            fa.run_aggregation_job(flink, kafka_config(), MagicMock(), stop, clock=self.clock)
        else:
            mvc.run_metric_values_collector(flink, kafka_config(), self.storage, stop, clock=self.clock)

    def kill(self) -> None:
        self.storage.down = True
        self.broker.commit_error = KafkaException("killed")

    def revive(self) -> None:
        self.storage.recover()
        self.broker.commit_error = None

    def wait(self, seconds: float) -> Any:
        return lambda: self.clock.advance(seconds)

    @property
    def windows(self) -> dict[str, list[float]]:
        """Stored values by the start of their window. Every document adds its own."""
        found: dict[str, list[float]] = {}
        for document in self.storage.documents:
            found.setdefault(document["window_start"][11:16], []).extend(document["values"])
        return {start: sorted(values) for start, values in sorted(found.items())}


@pytest.fixture(params=["aggregation", "collector"])
def app(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> App:
    return App(request.param, monkeypatch)


def at(clock: str) -> datetime:
    return datetime.fromisoformat(f"2026-01-01T{clock}+00:00")


class TestWindowOfAMeasurement:
    def test_a_backlog_spreads_over_the_minutes_it_was_measured_in(self, app: App) -> None:
        app.run(
            [
                (0, 1.0, at("11:50:10")),
                (0, 2.0, at("11:50:20")),
                (1, 3.0, at("11:50:59.999")),
                (0, 4.0, at("11:52:00")),
                (0, 5.0),
            ],
        )

        assert app.windows == {"11:50": [1.0, 2.0, 3.0], "11:52": [4.0], "12:00": [5.0]}
        assert len(app.storage.objects) == 3, "a backlog must not become one document per measurement"

    def test_a_backlog_is_stored_without_waiting_for_the_next_measurement(self, app: App) -> None:
        seen: list[dict[str, list[float]]] = []

        app.run(
            [
                (0, 1.0, at("11:50:10")),
                None,
                lambda: seen.append(app.windows),
                app.wait(COLLECT_SEC),
                None,
                lambda: seen.append(app.windows),
            ],
        )

        assert seen == [{}, {"11:50": [1.0]}]

    def test_a_window_waits_for_late_measurements(self, app: App) -> None:
        seen: list[dict[str, list[float]]] = []

        app.run(
            [
                (0, 1.0),
                app.wait(65),
                (0, 2.0, at("12:00:59")),
                lambda: seen.append(app.windows),
                app.wait(5),
                None,
                lambda: seen.append(app.windows),
            ],
            lateness=10,
        )

        assert seen == [{}, {"12:00": [1.0, 2.0]}]
        assert len(app.storage.objects) == 1

    def test_what_arrives_after_that_becomes_another_document_of_the_window(self, app: App) -> None:
        app.run([(0, 1.0), app.wait(60), None, (0, 1.0, at("12:00:59")), app.wait(60), None])

        assert app.windows == {"12:00": [1.0, 1.0]}
        assert len(app.storage.objects) == 2
        assert app.broker.committed == {0: 2}

    @pytest.mark.parametrize(
        "time",
        [
            None,
            "",
            "yesterday",
            17,
            {"at": 1},
            "2026-01-01T12:01:30+00:00",
            "9999-12-31T23:59:59+00:00",
            "0001-01-01T00:00:00+14:00",
        ],
    )
    def test_a_measurement_without_a_usable_time_counts_when_it_is_read(self, app: App, time: object) -> None:
        app.run([(0, 1.0), (0, 2.0, time), app.wait(60), None])

        assert app.windows == {"12:00": [1.0, 2.0]}
        assert app.broker.committed == {0: 2}

    def test_a_measurement_without_any_time_counts_when_it_is_read(self, app: App) -> None:
        event = json.loads(app.broker.measure(1, 7.0).value())
        app.broker.log.clear()
        del event["timestamp"]

        app.run([json.dumps(event).encode()])

        assert app.windows == {"12:00": [7.0]}

    def test_a_clock_that_is_a_little_ahead_is_believed(self, app: App) -> None:
        app.run([app.wait(59), (0, 1.0, at("12:01:01"))])

        assert MAX_AHEAD_SEC >= 2
        assert app.windows == {"12:01": [1.0]}

    def test_a_time_without_a_zone_is_utc(self, app: App) -> None:
        app.run([(0, 1.0, "2026-01-01T11:30:00")])

        assert app.windows == {"11:30": [1.0]}


class TestOffsets:
    def test_a_window_stored_first_does_not_commit_the_messages_of_another(self, app: App) -> None:
        committed: list[dict[int, int]] = []

        app.run(
            [
                (0, 1.0),
                app.wait(60),
                (0, 10.0),  # belongs to 12:01
                (0, 2.0, at("12:00:59")),
                app.wait(5),
                None,
                lambda: committed.append(dict(app.broker.committed)),
            ],
            lateness=5,
        )

        assert committed == [{0: 1}], "the next one to read is the measurement of 12:01"
        assert app.broker.committed == {0: 3}

    def test_after_a_crash_nothing_is_lost_or_doubled(self, app: App) -> None:
        app.run(
            [
                (0, 1.0),
                app.wait(60),
                (0, 10.0),
                (0, 2.0, at("12:00:59")),
                (0, 11.0),
                app.wait(5),
                None,
                app.kill,
            ],
            lateness=5,
        )
        assert app.windows == {"12:00": [1.0, 2.0]}

        app.revive()
        app.run([(0, 12.0)], lateness=5)

        assert app.windows == {"12:00": [1.0, 2.0], "12:01": [10.0, 11.0, 12.0]}
        assert app.broker.committed == {0: 5}

    def test_a_second_crash_before_everything_is_read_again_doubles_nothing(self, app: App) -> None:
        """The first run after the crash commits before it has seen the messages that were stored ahead."""
        late = at("12:00:59")
        app.run(
            [(0, 1.0), app.wait(60), (0, 10.0), (0, 2.0, late), (0, 11.0), (0, 3.0, late), app.wait(5), None, app.kill],
            lateness=5,
        )
        app.revive()
        consumer_reads = iter(range(100))
        original = type(app.broker.consumers[-1]).poll

        def stop_after_two(consumer: Any, timeout: float = 1.0) -> Any:
            if next(consumer_reads) == 1:
                app.broker.stop_event.set()
                return None
            return original(consumer, timeout)

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(type(app.broker.consumers[-1]), "poll", stop_after_two)
            app.run([], lateness=5)
        assert app.windows == {"12:00": [1.0, 2.0, 3.0], "12:01": [10.0]}

        app.run([], lateness=5)

        assert app.windows == {"12:00": [1.0, 2.0, 3.0], "12:01": [10.0, 11.0]}

    def test_a_partly_stored_window_continues_after_a_crash(self, app: App) -> None:
        app.broker.measure(0, 1.0, metric_name="a")
        app.broker.measure(0, 2.0, metric_name="b")
        app.broker.measure(0, 3.0, metric_name="a")

        def one_write_left() -> None:
            app.storage.writes_until_down = 1

        app.run([one_write_left, app.wait(60), None, None, app.kill])
        assert app.windows == {"12:00": [1.0, 3.0]}

        app.revive()
        app.run([])

        assert app.windows == {"12:00": [1.0, 2.0, 3.0]}

    def test_a_note_that_grows_too_long_is_avoided_by_storing_everything(
        self,
        app: App,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(stored_offsets, "MAX_NOTE_LENGTH", 20)
        mixed: list[Any] = [(0, float(i), at("12:01:30") if i % 2 else at("12:00:30")) for i in range(20)]
        committed: list[dict[int, int]] = []

        app.run(
            [
                app.wait(31),
                *mixed,
                app.wait(30),
                None,
                None,
                lambda: committed.append(dict(app.broker.committed)),
            ],
        )

        assert committed == [{0: 20}]
        assert app.windows == {
            "12:00": [float(i) for i in range(0, 20, 2)],
            "12:01": [float(i) for i in range(1, 20, 2)],
        }

    def test_a_note_of_somebody_else_is_ignored(self, app: App) -> None:
        app.broker.measure(0, 1.0)
        app.broker.measure(0, 2.0)
        app.broker.committed[0] = 1
        app.broker.notes[0] = "deployed by ops"

        app.run([])

        assert app.windows == {"12:00": [2.0]}


class TestMemory:
    def test_everything_is_stored_early_when_the_limit_is_reached(
        self,
        app: App,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(unstored_windows, "MAX_BUFFERED_MEASUREMENTS", 5)
        held: list[int] = []
        original = event_windows.EventWindows.store_due

        def watch(windows: Any) -> None:
            held.append(windows.held)
            original(windows)

        monkeypatch.setattr(event_windows.EventWindows, "store_due", watch)

        app.run([(0, float(i), NOON - timedelta(minutes=i)) for i in range(23)])

        assert max(held) == 5
        assert app.storage.values == [float(i) for i in range(23)]
        assert app.broker.committed == {0: 23}


@pytest.mark.parametrize("seed", range(25))
def test_whatever_happens_every_value_is_in_its_minute_exactly_once(
    app: App, seed: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Random measurements, late and early, with outages of the storage, refused commits, crashes and rebalances."""
    monkeypatch.setattr(unstored_windows, "MAX_BUFFERED_MEASUREMENTS", 40)
    chance = random.Random(seed)
    expected: dict[str, list[float]] = {}
    values = iter(range(100_000))

    def measure() -> None:
        value = float(next(values))
        time = app.clock() - timedelta(seconds=chance.choice([0, 0, 0, 1, 5, 30, 90, 600]) - chance.choice([0, 0, 3]))
        app.broker.measure(chance.randrange(2), value, time, chance.choice("abc"))
        expected.setdefault(time.isoformat()[11:16], []).append(value)
        consumer = app.broker.consumers[-1]
        consumer._redelivery.append(app.broker.log[-1])

    def outage() -> None:
        app.storage.writes_until_down = chance.randrange(3)

    def refuse_commits() -> None:
        app.broker.commit_error = KafkaException("refused")

    def rebalance() -> None:
        # What is stored while Kafka refuses the commit is read again, by design.
        app.broker.commit_error = None
        app.broker.consumers[-1].rebalance()

    for _ in range(6):
        steps: list[Any] = []
        for _ in range(chance.randrange(20, 60)):
            steps += chance.choices(
                [
                    [measure] * 5,
                    [measure],
                    [None],
                    [app.wait(chance.choice([1, 7, 30, 61])), None],
                    [outage, None],
                    [app.storage.recover, None],
                    [refuse_commits, None, lambda: setattr(app.broker, "commit_error", None), None],
                    [rebalance],
                ],
                weights=[6, 6, 6, 6, 1, 2, 1, 1],
            )[0]
        app.run([*steps, None, app.kill], lateness=chance.choice([0, 10]))
        app.revive()
    app.run([], lateness=10)

    assert Counter(app.storage.values) == Counter(value for found in expected.values() for value in found)
    assert app.windows == {start: sorted(found) for start, found in sorted(expected.items())}
    assert app.broker.committed == Counter(message.partition() for message in app.broker.log)
