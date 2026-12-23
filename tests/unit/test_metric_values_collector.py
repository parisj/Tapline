"""Unit tests for metric values collector."""

import json
import threading
from datetime import UTC, datetime
from typing import Any
from unittest.mock import MagicMock

import pytest
from confluent_kafka import KafkaException

import src.app.metric_values_collector as mvc
from src.app import unstored_windows
from src.app.metric_values_collector import (
    MetricValuesWindow,
    _get_window_boundaries,
    _store_window_values,
)
from tests.unit.aggregation_fakes import FakeBroker, FakeClock, FakeStorage


class TestMetricValuesWindow:
    def test_create_window(self) -> None:
        window_start = datetime(2024, 1, 15, 12, 0, 0, tzinfo=UTC)
        window_end = datetime(2024, 1, 15, 12, 1, 0, tzinfo=UTC)

        window = MetricValuesWindow(window_start, window_end)

        assert window.window_start == window_start
        assert window.window_end == window_end
        assert len(window.metrics) == 0

    def test_add_single_metric(self) -> None:
        window = MetricValuesWindow(
            datetime(2024, 1, 15, 12, 0, 0, tzinfo=UTC),
            datetime(2024, 1, 15, 12, 1, 0, tzinfo=UTC),
        )

        window.add(
            processor_name="test_processor",
            processor_version="1.0.0",
            metric_name="accuracy",
            value=0.95,
            aggregation_mask=1,
            meta={"unit": "percent"},
        )

        key = ("test_processor", "1.0.0", "accuracy")
        assert key in window.metrics
        assert len(window.metrics[key]) == 1
        assert window.metrics[key][0]["value"] == 0.95
        assert window.metrics[key][0]["aggregation_mask"] == 1
        assert window.metrics[key][0]["meta"] == {"unit": "percent"}

    def test_add_multiple_values_same_metric(self) -> None:
        window = MetricValuesWindow(
            datetime(2024, 1, 15, 12, 0, 0, tzinfo=UTC),
            datetime(2024, 1, 15, 12, 1, 0, tzinfo=UTC),
        )

        for i in range(5):
            window.add(
                processor_name="test_processor",
                processor_version="1.0.0",
                metric_name="accuracy",
                value=0.9 + i * 0.01,
                aggregation_mask=1,
                meta=None,
            )

        key = ("test_processor", "1.0.0", "accuracy")
        assert len(window.metrics[key]) == 5

    def test_add_multiple_different_metrics(self) -> None:
        window = MetricValuesWindow(
            datetime(2024, 1, 15, 12, 0, 0, tzinfo=UTC),
            datetime(2024, 1, 15, 12, 1, 0, tzinfo=UTC),
        )

        window.add(
            processor_name="processor1",
            processor_version="1.0.0",
            metric_name="accuracy",
            value=0.95,
            aggregation_mask=1,
            meta=None,
        )
        window.add(
            processor_name="processor2",
            processor_version="2.0.0",
            metric_name="precision",
            value=0.90,
            aggregation_mask=1,
            meta=None,
        )

        assert len(window.metrics) == 2
        assert ("processor1", "1.0.0", "accuracy") in window.metrics
        assert ("processor2", "2.0.0", "precision") in window.metrics

    def test_add_boolean_value(self) -> None:
        window = MetricValuesWindow(
            datetime(2024, 1, 15, 12, 0, 0, tzinfo=UTC),
            datetime(2024, 1, 15, 12, 1, 0, tzinfo=UTC),
        )

        window.add(
            processor_name="test_processor",
            processor_version="1.0.0",
            metric_name="passed",
            value=True,
            aggregation_mask=8,  # TALLY
            meta=None,
        )

        key = ("test_processor", "1.0.0", "passed")
        assert window.metrics[key][0]["value"] is True

    def test_add_dict_value(self) -> None:
        window = MetricValuesWindow(
            datetime(2024, 1, 15, 12, 0, 0, tzinfo=UTC),
            datetime(2024, 1, 15, 12, 1, 0, tzinfo=UTC),
        )

        window.add(
            processor_name="test_processor",
            processor_version="1.0.0",
            metric_name="position",
            value={"x": 1.0, "y": 2.0},
            aggregation_mask=32,  # SCATTER_ELLIPSE
            meta=None,
        )

        key = ("test_processor", "1.0.0", "position")
        assert window.metrics[key][0]["value"] == {"x": 1.0, "y": 2.0}

    def test_add_list_value(self) -> None:
        window = MetricValuesWindow(
            datetime(2024, 1, 15, 12, 0, 0, tzinfo=UTC),
            datetime(2024, 1, 15, 12, 1, 0, tzinfo=UTC),
        )

        window.add(
            processor_name="test_processor",
            processor_version="1.0.0",
            metric_name="points",
            value=[1.0, 2.0, 3.0],
            aggregation_mask=64,  # DENSITY_MAP
            meta=None,
        )

        key = ("test_processor", "1.0.0", "points")
        assert window.metrics[key][0]["value"] == [1.0, 2.0, 3.0]


class TestGetWindowBoundaries:
    def test_basic_window_boundaries(self) -> None:
        timestamp = datetime(2024, 1, 15, 12, 30, 45, tzinfo=UTC)
        window_size_sec = 60

        start, end = _get_window_boundaries(timestamp, window_size_sec)

        assert start == datetime(2024, 1, 15, 12, 30, 0, tzinfo=UTC)
        assert end == datetime(2024, 1, 15, 12, 31, 0, tzinfo=UTC)

    def test_window_at_boundary(self) -> None:
        timestamp = datetime(2024, 1, 15, 12, 30, 0, tzinfo=UTC)
        window_size_sec = 60

        start, end = _get_window_boundaries(timestamp, window_size_sec)

        assert start == datetime(2024, 1, 15, 12, 30, 0, tzinfo=UTC)
        assert end == datetime(2024, 1, 15, 12, 31, 0, tzinfo=UTC)

    def test_window_5_minute_size(self) -> None:
        timestamp = datetime(2024, 1, 15, 12, 33, 45, tzinfo=UTC)
        window_size_sec = 300  # 5 minutes

        start, end = _get_window_boundaries(timestamp, window_size_sec)

        assert start == datetime(2024, 1, 15, 12, 30, 0, tzinfo=UTC)
        assert end == datetime(2024, 1, 15, 12, 35, 0, tzinfo=UTC)

    def test_window_10_second_size(self) -> None:
        timestamp = datetime(2024, 1, 15, 12, 30, 45, tzinfo=UTC)
        window_size_sec = 10

        start, end = _get_window_boundaries(timestamp, window_size_sec)

        assert start == datetime(2024, 1, 15, 12, 30, 40, tzinfo=UTC)
        assert end == datetime(2024, 1, 15, 12, 30, 50, tzinfo=UTC)

    def test_window_hour_size(self) -> None:
        timestamp = datetime(2024, 1, 15, 12, 33, 45, tzinfo=UTC)
        window_size_sec = 3600  # 1 hour

        start, end = _get_window_boundaries(timestamp, window_size_sec)

        assert start == datetime(2024, 1, 15, 12, 0, 0, tzinfo=UTC)
        assert end == datetime(2024, 1, 15, 13, 0, 0, tzinfo=UTC)


class TestStoreWindowValues:
    def test_store_window_values_success(self) -> None:
        window = MetricValuesWindow(
            datetime(2024, 1, 15, 12, 0, 0, tzinfo=UTC),
            datetime(2024, 1, 15, 12, 1, 0, tzinfo=UTC),
        )
        window.add(
            processor_name="test_processor",
            processor_version="1.0.0",
            metric_name="accuracy",
            value=0.95,
            aggregation_mask=1,
            meta=None,
        )

        mock_storage = MagicMock()
        mock_storage.buckets = {"metric-values": "metric-values"}

        stored = _store_window_values(window, mock_storage)

        assert stored == 1
        mock_storage.store_with_key.assert_called_once()

    def test_store_window_values_empty_window(self) -> None:
        window = MetricValuesWindow(
            datetime(2024, 1, 15, 12, 0, 0, tzinfo=UTC),
            datetime(2024, 1, 15, 12, 1, 0, tzinfo=UTC),
        )

        mock_storage = MagicMock()
        mock_storage.buckets = {"metric-values": "metric-values"}

        stored = _store_window_values(window, mock_storage)

        assert stored == 0
        mock_storage.store_with_key.assert_not_called()

    def test_store_window_values_multiple_metrics(self) -> None:
        window = MetricValuesWindow(
            datetime(2024, 1, 15, 12, 0, 0, tzinfo=UTC),
            datetime(2024, 1, 15, 12, 1, 0, tzinfo=UTC),
        )
        window.add(
            processor_name="processor1",
            processor_version="1.0.0",
            metric_name="accuracy",
            value=0.95,
            aggregation_mask=1,
            meta=None,
        )
        window.add(
            processor_name="processor2",
            processor_version="2.0.0",
            metric_name="precision",
            value=0.90,
            aggregation_mask=1,
            meta=None,
        )

        mock_storage = MagicMock()
        mock_storage.buckets = {"metric-values": "metric-values"}

        stored = _store_window_values(window, mock_storage)

        assert stored == 2
        assert mock_storage.store_with_key.call_count == 2

    def test_store_window_values_with_storage_error(self) -> None:
        window = MetricValuesWindow(
            datetime(2024, 1, 15, 12, 0, 0, tzinfo=UTC),
            datetime(2024, 1, 15, 12, 1, 0, tzinfo=UTC),
        )
        window.add(
            processor_name="test_processor",
            processor_version="1.0.0",
            metric_name="accuracy",
            value=0.95,
            aggregation_mask=1,
            meta=None,
        )

        mock_storage = MagicMock()
        mock_storage.buckets = {"metric-values": "metric-values"}
        mock_storage.store_with_key.side_effect = Exception("Storage error")

        # Should not raise
        stored = _store_window_values(window, mock_storage)

        assert stored == 0

    def test_store_window_values_uses_deterministic_key(self) -> None:
        window = MetricValuesWindow(
            datetime(2024, 1, 15, 12, 0, 0, tzinfo=UTC),
            datetime(2024, 1, 15, 12, 1, 0, tzinfo=UTC),
        )
        window.add(
            processor_name="test_processor",
            processor_version="1.0.0",
            metric_name="accuracy",
            value=0.95,
            aggregation_mask=1,
            meta=None,
        )

        mock_storage = MagicMock()
        mock_storage.buckets = {"metric-values": "metric-values"}

        _store_window_values(window, mock_storage)

        # Verify key format: should be sharded by hash prefix
        call_args = mock_storage.store_with_key.call_args
        key = call_args.kwargs.get("key") or call_args[1].get("key")
        # Key should be in format: ab/cd/full_hash
        parts = key.split("/")
        assert len(parts) == 3
        assert len(parts[0]) == 2
        assert len(parts[1]) == 2
        assert len(parts[2]) == 64

    def test_store_window_values_skips_empty_entries(self) -> None:
        window = MetricValuesWindow(
            datetime(2024, 1, 15, 12, 0, 0, tzinfo=UTC),
            datetime(2024, 1, 15, 12, 1, 0, tzinfo=UTC),
        )

        # Manually add an empty list
        window.metrics[("test_processor", "1.0.0", "empty_metric")] = []

        mock_storage = MagicMock()
        mock_storage.buckets = {"metric-values": "metric-values"}

        stored = _store_window_values(window, mock_storage)

        assert stored == 0
        mock_storage.store_with_key.assert_not_called()

    def test_store_window_values_preserves_aggregation_mask(self) -> None:
        window = MetricValuesWindow(
            datetime(2024, 1, 15, 12, 0, 0, tzinfo=UTC),
            datetime(2024, 1, 15, 12, 1, 0, tzinfo=UTC),
        )
        window.add(
            processor_name="test_processor",
            processor_version="1.0.0",
            metric_name="accuracy",
            value=0.95,
            aggregation_mask=42,  # Some specific mask
            meta=None,
        )

        mock_storage = MagicMock()
        mock_storage.buckets = {"metric-values": "metric-values"}

        _store_window_values(window, mock_storage)

        # Verify the stored document contains the aggregation_mask
        call_args = mock_storage.store_with_key.call_args
        data = call_args.kwargs.get("data") or call_args[1].get("data")

        # Parse the stored JSON
        doc = json.loads(data.decode("utf-8") if isinstance(data, bytes) else data)
        assert doc["aggregation_mask"] == 42

    def test_store_window_values_with_meta(self) -> None:
        window = MetricValuesWindow(
            datetime(2024, 1, 15, 12, 0, 0, tzinfo=UTC),
            datetime(2024, 1, 15, 12, 1, 0, tzinfo=UTC),
        )
        window.add(
            processor_name="test_processor",
            processor_version="1.0.0",
            metric_name="accuracy",
            value=0.95,
            aggregation_mask=1,
            meta={"unit": "percent", "source": "validation"},
        )

        mock_storage = MagicMock()
        mock_storage.buckets = {"metric-values": "metric-values"}

        _store_window_values(window, mock_storage)

        call_args = mock_storage.store_with_key.call_args
        data = call_args.kwargs.get("data") or call_args[1].get("data")

        doc = json.loads(data.decode("utf-8") if isinstance(data, bytes) else data)
        assert doc["meta"] == {"unit": "percent", "source": "validation"}

    def test_store_window_values_document_structure(self) -> None:
        window = MetricValuesWindow(
            datetime(2024, 1, 15, 12, 0, 0, tzinfo=UTC),
            datetime(2024, 1, 15, 12, 1, 0, tzinfo=UTC),
        )
        window.add(
            processor_name="test_processor",
            processor_version="1.0.0",
            metric_name="accuracy",
            value=0.95,
            aggregation_mask=1,
            meta=None,
        )

        mock_storage = MagicMock()
        mock_storage.buckets = {"metric-values": "metric-values"}

        _store_window_values(window, mock_storage)

        call_args = mock_storage.store_with_key.call_args
        data = call_args.kwargs.get("data") or call_args[1].get("data")

        doc = json.loads(data.decode("utf-8") if isinstance(data, bytes) else data)

        # Verify document structure
        assert doc["processor_name"] == "test_processor"
        assert doc["processor_version"] == "1.0.0"
        assert doc["metric_name"] == "accuracy"
        assert doc["aggregation_mask"] == 1
        assert "window_start" in doc
        assert "window_end" in doc
        assert "window_start_unix" in doc
        assert "window_end_unix" in doc
        assert doc["count"] == 1
        assert doc["values"] == [0.95]


class Collector:
    """The collector process with its surroundings. Kafka, storage and the clock outlive a run."""

    def __init__(self) -> None:
        self.broker = FakeBroker()
        self.storage = FakeStorage()
        self.clock = FakeClock()

    def run(self, script: list[Any]) -> None:
        self.broker.script = script
        self.broker.stop_event = threading.Event()
        flink_config = MagicMock(tumbling_size_sec=60)
        mvc.run_metric_values_collector(
            flink_config,
            MagicMock(),
            self.storage,
            self.broker.stop_event,
            clock=self.clock,
        )

    def next_minute(self) -> None:
        self.clock.advance(60)

    @property
    def consumer(self) -> Any:
        return self.broker.consumers[-1]


@pytest.fixture
def collector(monkeypatch: pytest.MonkeyPatch) -> Collector:
    monkeypatch.setattr(unstored_windows, "RETRY_INTERVAL_SEC", 0.0)
    collector = Collector()
    monkeypatch.setattr(mvc, "Consumer", collector.broker.consumer)
    return collector


class TestDelivery:
    @pytest.mark.req("AC-AGG-1.2", "AC-AGG-1.3")
    def test_offsets_of_a_window_are_committed_after_it_is_stored(self, collector: Collector) -> None:
        seen: list[tuple[dict[int, int], list[float]]] = []

        def look() -> None:
            seen.append((dict(collector.broker.committed), collector.storage.values))

        collector.run(
            [
                (0, 1.0),
                (1, 2.0),
                (0, 3.0),
                look,
                collector.next_minute,
                (0, 4.0),  # triggers the first window, belongs to the second
                look,
                collector.next_minute,
                None,
                look,
            ],
        )

        assert seen == [
            ({}, []),
            ({0: 2, 1: 1}, [1.0, 2.0, 3.0]),
            ({0: 3, 1: 1}, [1.0, 2.0, 3.0, 4.0]),
        ]

    @pytest.mark.req("AC-AGG-1.1", "AC-AGG-1.2")
    def test_window_is_kept_during_an_outage_and_stored_once_afterwards(self, collector: Collector) -> None:
        committed: list[dict[int, int]] = []

        def fail() -> None:
            collector.storage.down = True

        def look() -> None:
            committed.append(dict(collector.broker.committed))

        collector.run(
            [
                (0, 1.0),
                fail,
                collector.next_minute,
                (0, 2.0),
                look,
                collector.storage.recover,
                None,
                look,  # the first window is stored, the second is still running
                collector.next_minute,
                None,
                look,
            ],
        )

        assert committed == [{}, {0: 1}, {0: 2}]
        assert collector.storage.values == [1.0, 2.0]

    @pytest.mark.req("AC-AGG-1.2")
    def test_restart_neither_repeats_nor_loses_values_of_the_running_minute(self, collector: Collector) -> None:
        collector.run([(0, 1.0), (1, 2.0)])
        assert collector.broker.committed == {0: 1, 1: 1}

        collector.run([(0, 3.0)])

        assert collector.storage.values == [1.0, 2.0, 3.0]

    @pytest.mark.req("AC-AGG-1.1", "AC-AGG-1.2")
    def test_values_not_stored_at_the_end_are_read_again(self, collector: Collector) -> None:
        collector.storage.down = True
        collector.run([(0, 1.0)])
        assert collector.broker.committed == {}

        collector.storage.recover()
        collector.run([(0, 2.0)])

        assert collector.storage.values == [1.0, 2.0]
        assert collector.broker.committed == {0: 2}

    def test_rebalance_neither_repeats_nor_loses_values(self, collector: Collector) -> None:
        collector.run([(0, 1.0), lambda: collector.consumer.rebalance(), (0, 2.0)])

        assert collector.storage.values == [1.0, 2.0]

    def test_rebalance_during_an_outage_reads_the_values_again(self, collector: Collector) -> None:
        collector.storage.down = True

        collector.run(
            [(0, 1.0), lambda: collector.consumer.rebalance(), None, collector.storage.recover, (0, 2.0)],
        )

        assert collector.storage.values == [1.0, 2.0]

    def test_failed_commit_is_repeated_at_the_next_poll(self, collector: Collector) -> None:
        committed: list[dict[int, int]] = []

        def set_commit_error(error: Exception | None) -> None:
            collector.broker.commit_error = error

        def look() -> None:
            committed.append(dict(collector.broker.committed))

        collector.run(
            [
                (0, 1.0),
                lambda: set_commit_error(KafkaException("broker away")),
                collector.next_minute,
                None,
                look,
                lambda: set_commit_error(None),
                None,
                look,
            ],
        )

        assert committed == [{}, {0: 1}]
        assert collector.storage.values == [1.0]

    @pytest.mark.req("AC-AGG-1.1")
    def test_reading_stops_at_the_limit_and_continues_after_the_outage(
        self,
        collector: Collector,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(unstored_windows, "MAX_BUFFERED_MEASUREMENTS", 3)
        collector.storage.down = True
        attempts = 0
        read_in_outage = 0
        store_with_key = collector.storage.store_with_key

        def recover_at_fifth_attempt(**kwargs: Any) -> None:
            nonlocal attempts, read_in_outage
            attempts += 1
            if attempts == 5:
                read_in_outage = len(collector.broker.log)
                collector.storage.recover()
            store_with_key(**kwargs)

        monkeypatch.setattr(collector.storage, "store_with_key", recover_at_fifth_attempt)

        collector.run([(0, 1.0), (1, 2.0), collector.next_minute, (0, 3.0), (1, 4.0), (0, 5.0)])

        assert read_in_outage == 3
        assert collector.storage.values == [1.0, 2.0, 3.0, 4.0, 5.0]
        assert collector.broker.committed == {0: 3, 1: 2}
        assert collector.consumer.paused == set()

    def test_malformed_messages_are_skipped(self, collector: Collector) -> None:
        collector.run([b"not json", b"[]", b'{"event_type": "METRIC_EMITTED", "payload": 7}', (0, 1.0)])

        assert collector.storage.values == [1.0]
        assert collector.broker.committed == {0: 4}

    @pytest.mark.req("AC-AGG-2.2")
    def test_non_finite_values_are_left_out_and_counted(self, collector: Collector) -> None:
        collector.run([(0, 1.0), (0, float("nan")), (0, float("inf")), (0, {"x": float("nan"), "y": 1.0})])

        (document,) = collector.storage.documents
        assert document["values"] == [1.0]
        assert document["count"] == 1
        assert document["non_finite_count"] == 3

    @pytest.mark.req("AC-STORE-1.2")
    def test_values_go_to_the_configured_bucket(self, collector: Collector) -> None:
        collector.run([(0, 1.0)])

        assert {bucket for bucket, _ in collector.storage.objects} == {"custom-metric-values"}
