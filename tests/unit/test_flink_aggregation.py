"""Unit tests for Python-based metric aggregation."""

import json
import threading
from typing import Any
from unittest.mock import MagicMock

import numpy as np
import pytest

from src.app.flink_aggregation import MetricAggregate, TumblingWindowAggregator
from src.storage.metric_documents import Metric
from tests.unit.aggregation_fakes import FakeClock


class TestMetricAggregate:
    def test_create_aggregate(self) -> None:
        agg = MetricAggregate(
            processor_name="test_processor",
            processor_version="1.0.0",
            metric_name="accuracy",
            aggregation_mask=1,
        )

        assert agg.processor_name == "test_processor"
        assert agg.processor_version == "1.0.0"
        assert agg.metric_name == "accuracy"
        assert agg.aggregation_mask == 1
        assert agg.values == []

    def test_count_empty(self) -> None:
        agg = MetricAggregate(
            processor_name="test_processor",
            processor_version="1.0.0",
            metric_name="accuracy",
            aggregation_mask=1,
        )

        assert agg.count == 0

    def test_count_with_values(self) -> None:
        agg = MetricAggregate(
            processor_name="test_processor",
            processor_version="1.0.0",
            metric_name="accuracy",
            aggregation_mask=1,
            values=[0.1, 0.2, 0.3],
        )

        assert agg.count == 3

    def test_numeric_values(self) -> None:
        agg = MetricAggregate(
            processor_name="test_processor",
            processor_version="1.0.0",
            metric_name="accuracy",
            aggregation_mask=1,
            values=[0.1, "ignored", 0.2, {"x": 1, "y": 2}, 0.3],
        )

        assert agg.numeric_values == [0.1, 0.2, 0.3]

    def test_point_values(self) -> None:
        agg = MetricAggregate(
            processor_name="test_processor",
            processor_version="1.0.0",
            metric_name="position",
            aggregation_mask=32,  # SCATTER_ELLIPSE
            values=[
                {"x": 1.0, "y": 2.0},
                {"x": 3.0, "y": 4.0},
                "ignored",
                0.5,
            ],
        )

        points = agg.point_values
        assert len(points) == 2
        assert points[0] == {"x": 1.0, "y": 2.0}
        assert points[1] == {"x": 3.0, "y": 4.0}

    def test_has_2d_data(self) -> None:
        agg_with_points = MetricAggregate(
            processor_name="test_processor",
            processor_version="1.0.0",
            metric_name="position",
            aggregation_mask=32,
            values=[{"x": 1.0, "y": 2.0}],
        )
        assert agg_with_points.has_2d_data is True

        agg_without_points = MetricAggregate(
            processor_name="test_processor",
            processor_version="1.0.0",
            metric_name="accuracy",
            aggregation_mask=1,
            values=[0.1, 0.2],
        )
        assert agg_without_points.has_2d_data is False

    def test_sum_empty(self) -> None:
        agg = MetricAggregate(
            processor_name="test_processor",
            processor_version="1.0.0",
            metric_name="accuracy",
            aggregation_mask=1,
        )

        assert agg.to_summary()["sum"] == 0.0

    def test_sum_with_values(self) -> None:
        agg = MetricAggregate(
            processor_name="test_processor",
            processor_version="1.0.0",
            metric_name="accuracy",
            aggregation_mask=1,
            values=[1.0, 2.0, 3.0],
        )

        assert agg.to_summary()["sum"] == 6.0

    def test_mean_empty(self) -> None:
        agg = MetricAggregate(
            processor_name="test_processor",
            processor_version="1.0.0",
            metric_name="accuracy",
            aggregation_mask=1,
        )

        assert agg.to_summary()["mean"] == 0.0

    def test_mean_with_values(self) -> None:
        agg = MetricAggregate(
            processor_name="test_processor",
            processor_version="1.0.0",
            metric_name="accuracy",
            aggregation_mask=1,
            values=[1.0, 2.0, 3.0],
        )

        assert agg.to_summary()["mean"] == 2.0

    def test_min_empty(self) -> None:
        agg = MetricAggregate(
            processor_name="test_processor",
            processor_version="1.0.0",
            metric_name="accuracy",
            aggregation_mask=1,
        )

        assert agg.to_summary()["min"] is None

    def test_min_with_values(self) -> None:
        agg = MetricAggregate(
            processor_name="test_processor",
            processor_version="1.0.0",
            metric_name="accuracy",
            aggregation_mask=1,
            values=[3.0, 1.0, 2.0],
        )

        assert agg.to_summary()["min"] == 1.0

    def test_max_empty(self) -> None:
        agg = MetricAggregate(
            processor_name="test_processor",
            processor_version="1.0.0",
            metric_name="accuracy",
            aggregation_mask=1,
        )

        assert agg.to_summary()["max"] is None

    def test_max_with_values(self) -> None:
        agg = MetricAggregate(
            processor_name="test_processor",
            processor_version="1.0.0",
            metric_name="accuracy",
            aggregation_mask=1,
            values=[3.0, 1.0, 2.0],
        )

        assert agg.to_summary()["max"] == 3.0

    def test_std_insufficient_values(self) -> None:
        agg = MetricAggregate(
            processor_name="test_processor",
            processor_version="1.0.0",
            metric_name="accuracy",
            aggregation_mask=1,
            values=[1.0],  # Only one value
        )

        assert agg.to_summary()["std"] == 0.0

    def test_std_with_values(self) -> None:
        agg = MetricAggregate(
            processor_name="test_processor",
            processor_version="1.0.0",
            metric_name="accuracy",
            aggregation_mask=1,
            values=[2.0, 4.0, 4.0, 4.0, 5.0, 5.0, 7.0, 9.0],
        )

        # Mean 5, squared differences add up to 32, sample variance 32 / 7
        assert agg.to_summary()["std"] == pytest.approx(2.138089935)

    def test_to_summary_empty(self) -> None:
        agg = MetricAggregate(
            processor_name="test_processor",
            processor_version="1.0.0",
            metric_name="accuracy",
            aggregation_mask=1,
        )

        summary = agg.to_summary()

        assert summary["count"] == 0
        assert summary["numeric_count"] == 0
        assert summary["sum"] == 0.0
        assert summary["mean"] == 0.0
        assert summary["min"] is None
        assert summary["max"] is None
        assert summary["median"] is None

    def test_to_summary_with_numeric_values(self) -> None:
        agg = MetricAggregate(
            processor_name="test_processor",
            processor_version="1.0.0",
            metric_name="accuracy",
            aggregation_mask=1,
            values=[1.0, 2.0, 3.0, 4.0, 5.0],
        )

        summary = agg.to_summary()

        assert summary["count"] == 5
        assert summary["numeric_count"] == 5
        assert summary["sum"] == 15.0
        assert summary["mean"] == 3.0
        assert summary["min"] == 1.0
        assert summary["max"] == 5.0
        assert summary["median"] == 3.0
        assert summary["p95"] is not None
        assert summary["p99"] is not None

    def test_to_summary_with_2d_points(self) -> None:
        agg = MetricAggregate(
            processor_name="test_processor",
            processor_version="1.0.0",
            metric_name="position",
            aggregation_mask=32,
            values=[
                {"x": 1.0, "y": 10.0},
                {"x": 2.0, "y": 20.0},
                {"x": 3.0, "y": 30.0},
            ],
        )

        summary = agg.to_summary()

        assert summary["point_count"] == 3
        assert summary["x_mean"] == 2.0
        assert summary["y_mean"] == 20.0
        assert summary["x_min"] == 1.0
        assert summary["x_max"] == 3.0
        assert summary["y_min"] == 10.0
        assert summary["y_max"] == 30.0

    def test_median_even_count(self) -> None:
        agg = MetricAggregate(
            processor_name="test_processor",
            processor_version="1.0.0",
            metric_name="accuracy",
            aggregation_mask=1,
            values=[1.0, 2.0, 3.0, 4.0],
        )

        summary = agg.to_summary()
        assert summary["median"] == 2.5  # (2 + 3) / 2

    def test_median_odd_count(self) -> None:
        agg = MetricAggregate(
            processor_name="test_processor",
            processor_version="1.0.0",
            metric_name="accuracy",
            aggregation_mask=1,
            values=[1.0, 2.0, 3.0, 4.0, 5.0],
        )

        summary = agg.to_summary()
        assert summary["median"] == 3.0

    def test_percentile_calculation(self) -> None:
        agg = MetricAggregate(
            processor_name="test_processor",
            processor_version="1.0.0",
            metric_name="accuracy",
            aggregation_mask=1,
            values=list(range(1, 101)),  # 1 to 100
        )

        summary = agg.to_summary()
        # Linear interpolation at index 0.95 * 99 = 94.05 and 0.99 * 99 = 98.01
        assert summary["p95"] == pytest.approx(95.05)
        assert summary["p99"] == pytest.approx(99.01)

    def test_statistics_match_numpy(self) -> None:
        values = [3.2, -1.5, 8.25, 0.0, 7.75, 2.5, 2.5]
        agg = MetricAggregate(
            processor_name="test_processor",
            processor_version="1.0.0",
            metric_name="accuracy",
            aggregation_mask=1,
            values=values,
        )

        summary = agg.to_summary()

        assert summary["std"] == pytest.approx(np.std(values, ddof=1))
        assert summary["median"] == pytest.approx(np.percentile(values, 50))
        assert summary["p95"] == pytest.approx(np.percentile(values, 95))
        assert summary["p99"] == pytest.approx(np.percentile(values, 99))

    def test_statistic_beyond_the_float_range_is_unknown(self) -> None:
        agg = MetricAggregate(
            processor_name="test_processor",
            processor_version="1.0.0",
            metric_name="accuracy",
            aggregation_mask=1,
            values=[1.5e308, 1.5e308],
        )

        summary = agg.to_summary()

        assert summary["sum"] is None
        assert summary["max"] == 1.5e308

    def test_meta_field(self) -> None:
        agg = MetricAggregate(
            processor_name="test_processor",
            processor_version="1.0.0",
            metric_name="accuracy",
            aggregation_mask=1,
            meta={"unit": "percent", "source": "validation"},
        )

        assert agg.meta == {"unit": "percent", "source": "validation"}


def _flushed(aggregator: TumblingWindowAggregator, storage: MagicMock) -> dict[str, dict[str, Any]]:
    """Store everything and return the documents by the name of their metric."""
    aggregator.flush()
    documents = [json.loads(call.kwargs["data"]) for call in storage.store_with_key.call_args_list]
    assert len({document["metric_name"] for document in documents}) == len(documents)
    return {document["metric_name"]: document for document in documents}


class TestTumblingWindowAggregator:
    def test_create_aggregator(self) -> None:
        mock_storage = MagicMock()
        mock_producer = MagicMock()

        aggregator = TumblingWindowAggregator(
            window_size_sec=60,
            storage=mock_storage,
            producer=mock_producer,
            clock=FakeClock(),
        )

        assert aggregator._window_size_sec == 60
        assert aggregator.aggregates_produced == 0

    def test_add_metric_initializes_window(self) -> None:
        mock_storage = MagicMock()
        mock_producer = MagicMock()

        aggregator = TumblingWindowAggregator(
            window_size_sec=60,
            storage=mock_storage,
            producer=mock_producer,
            clock=FakeClock(),
        )

        payload = {
            "processor_name": "test_processor",
            "processor_version": "1.0.0",
            "metric_name": "accuracy",
            "value": 0.95,
            "aggregation_mask": 1,
        }

        aggregator.add_metric(payload)

        assert not aggregator.is_empty

    def test_add_metric_accumulates_values(self) -> None:
        mock_storage = MagicMock()
        mock_producer = MagicMock()

        aggregator = TumblingWindowAggregator(
            window_size_sec=60,
            storage=mock_storage,
            producer=mock_producer,
            clock=FakeClock(),
        )

        for i in range(5):
            payload = {
                "processor_name": "test_processor",
                "processor_version": "1.0.0",
                "metric_name": "accuracy",
                "value": 0.9 + i * 0.01,
                "aggregation_mask": 1,
            }
            aggregator.add_metric(payload)

        document = _flushed(aggregator, mock_storage)["accuracy"]
        assert (document["processor_name"], document["processor_version"]) == ("test_processor", "1.0.0")
        assert document["summary"]["count"] == 5

    def test_add_metric_skips_none_values(self) -> None:
        mock_storage = MagicMock()
        mock_producer = MagicMock()

        aggregator = TumblingWindowAggregator(
            window_size_sec=60,
            storage=mock_storage,
            producer=mock_producer,
            clock=FakeClock(),
        )

        payload = {
            "processor_name": "test_processor",
            "processor_version": "1.0.0",
            "metric_name": "accuracy",
            "value": None,
            "aggregation_mask": 1,
        }

        aggregator.add_metric(payload)

        assert aggregator.is_empty

    def test_add_metric_handles_boolean_values(self) -> None:
        mock_storage = MagicMock()
        mock_producer = MagicMock()

        aggregator = TumblingWindowAggregator(
            window_size_sec=60,
            storage=mock_storage,
            producer=mock_producer,
            clock=FakeClock(),
        )

        aggregator.add_metric(
            {
                "processor_name": "test_processor",
                "processor_version": "1.0.0",
                "metric_name": "passed",
                "value": True,
                "aggregation_mask": 8,  # TALLY
            },
        )
        aggregator.add_metric(
            {
                "processor_name": "test_processor",
                "processor_version": "1.0.0",
                "metric_name": "passed",
                "value": False,
                "aggregation_mask": 8,
            },
        )

        assert _flushed(aggregator, mock_storage)["passed"]["values"] == [1, 0]

    def test_add_metric_handles_dict_values(self) -> None:
        mock_storage = MagicMock()
        mock_producer = MagicMock()

        aggregator = TumblingWindowAggregator(
            window_size_sec=60,
            storage=mock_storage,
            producer=mock_producer,
            clock=FakeClock(),
        )

        aggregator.add_metric(
            {
                "processor_name": "test_processor",
                "processor_version": "1.0.0",
                "metric_name": "position",
                "value": {"x": 1.0, "y": 2.0},
                "aggregation_mask": 32,  # SCATTER
            },
        )

        assert _flushed(aggregator, mock_storage)["position"]["values"] == [{"x": 1.0, "y": 2.0}]

    def test_flush_stores_aggregates(self) -> None:
        mock_storage = MagicMock()
        mock_producer = MagicMock()

        aggregator = TumblingWindowAggregator(
            window_size_sec=60,
            storage=mock_storage,
            producer=mock_producer,
            clock=FakeClock(),
        )

        # Add metrics
        for i in range(3):
            aggregator.add_metric(
                {
                    "processor_name": "test_processor",
                    "processor_version": "1.0.0",
                    "metric_name": "accuracy",
                    "value": 0.9 + i * 0.01,
                    "aggregation_mask": 1,
                },
            )

        # Flush
        aggregator.flush()

        # Verify storage was called
        mock_storage.store_with_key.assert_called_once()
        mock_producer.publish_aggregate_produced.assert_called_once()
        assert aggregator.aggregates_produced == 1

    def test_flush_empty_window_does_nothing(self) -> None:
        mock_storage = MagicMock()
        mock_producer = MagicMock()

        aggregator = TumblingWindowAggregator(
            window_size_sec=60,
            storage=mock_storage,
            producer=mock_producer,
            clock=FakeClock(),
        )

        aggregator.flush()

        mock_storage.store_with_key.assert_not_called()
        mock_producer.publish_aggregate_produced.assert_not_called()

    def test_flush_skips_empty_aggregates(self) -> None:
        mock_storage = MagicMock()
        mock_producer = MagicMock()

        aggregator = TumblingWindowAggregator(
            window_size_sec=60,
            storage=mock_storage,
            producer=mock_producer,
            clock=FakeClock(),
        )

        # Initialize window but don't add values
        aggregator.add_metric(
            {
                "processor_name": "test_processor",
                "processor_version": "1.0.0",
                "metric_name": "accuracy",
                "value": 0.95,
                "aggregation_mask": 1,
            },
        )

        # Manually create an empty aggregate
        key = Metric("empty_processor", "1.0.0", "empty_metric")
        window = aggregator._windows.window_at(aggregator.time_of(None))
        window.aggregates[key] = MetricAggregate(
            processor_name="empty_processor",
            processor_version="1.0.0",
            metric_name="empty_metric",
            aggregation_mask=1,
            values=[],  # Empty
        )

        aggregator.flush()

        # Should only store one (non-empty) aggregate
        assert mock_storage.store_with_key.call_count == 1

    def test_window_alignment(self) -> None:
        mock_storage = MagicMock()
        mock_producer = MagicMock()

        aggregator = TumblingWindowAggregator(
            window_size_sec=60,
            storage=mock_storage,
            producer=mock_producer,
            clock=FakeClock(),
        )

        # Initialize window
        aggregator.add_metric(
            {
                "processor_name": "test_processor",
                "processor_version": "1.0.0",
                "metric_name": "accuracy",
                "value": 0.95,
                "aggregation_mask": 1,
            },
        )

        # Window should be aligned to 60-second boundary
        document = _flushed(aggregator, mock_storage)["accuracy"]
        assert document["window_start_unix"] % 60 == 0
        assert document["window_end_unix"] - document["window_start_unix"] == 60

    def test_multiple_metrics_same_window(self) -> None:
        mock_storage = MagicMock()
        mock_producer = MagicMock()

        aggregator = TumblingWindowAggregator(
            window_size_sec=60,
            storage=mock_storage,
            producer=mock_producer,
            clock=FakeClock(),
        )

        # Add different metrics
        aggregator.add_metric(
            {
                "processor_name": "processor1",
                "processor_version": "1.0.0",
                "metric_name": "accuracy",
                "value": 0.95,
                "aggregation_mask": 1,
            },
        )
        aggregator.add_metric(
            {
                "processor_name": "processor2",
                "processor_version": "2.0.0",
                "metric_name": "precision",
                "value": 0.90,
                "aggregation_mask": 1,
            },
        )

        documents = _flushed(aggregator, mock_storage)
        assert {name: document["processor_name"] for name, document in documents.items()} == {
            "accuracy": "processor1",
            "precision": "processor2",
        }

    def test_thread_safety(self) -> None:
        mock_storage = MagicMock()
        mock_producer = MagicMock()

        aggregator = TumblingWindowAggregator(
            window_size_sec=60,
            storage=mock_storage,
            producer=mock_producer,
            clock=FakeClock(),
        )

        errors: list[Exception] = []

        def add_metrics() -> None:
            try:
                for i in range(10):
                    aggregator.add_metric(
                        {
                            "processor_name": "test_processor",
                            "processor_version": "1.0.0",
                            "metric_name": "accuracy",
                            "value": 0.9 + i * 0.001,
                            "aggregation_mask": 1,
                        },
                    )
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=add_metrics) for _ in range(5)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert len(errors) == 0
        assert _flushed(aggregator, mock_storage)["accuracy"]["summary"]["count"] == 50

    def test_storage_error_handling(self) -> None:
        mock_storage = MagicMock()
        mock_storage.store_with_key.side_effect = Exception("Storage error")
        mock_producer = MagicMock()

        aggregator = TumblingWindowAggregator(
            window_size_sec=60,
            storage=mock_storage,
            producer=mock_producer,
            clock=FakeClock(),
        )

        aggregator.add_metric(
            {
                "processor_name": "test_processor",
                "processor_version": "1.0.0",
                "metric_name": "accuracy",
                "value": 0.95,
                "aggregation_mask": 1,
            },
        )

        # Should not raise, but should log error
        aggregator.flush()

        # aggregate_produced should not increment on error
        assert aggregator.aggregates_produced == 0


def _reject_constant(name: str) -> None:
    pytest.fail(f"{name} is not valid JSON")


class TestNonFiniteValues:
    """Values as they arrive from Kafka: Python's JSON encoder writes and reads NaN and Infinity."""

    def _stored_document(self, values: str, meta: str = "null") -> dict[str, Any]:
        """Aggregate the values of one metric and return the document written to storage."""
        storage = MagicMock()
        aggregator = TumblingWindowAggregator(
            window_size_sec=60, storage=storage, producer=MagicMock(), clock=FakeClock()
        )
        for value in json.loads(values):
            aggregator.add_metric(
                {
                    "processor_name": "probe",
                    "processor_version": "1.0.0",
                    "metric_name": "score",
                    "value": value,
                    "aggregation_mask": 1,
                    "meta": json.loads(meta),
                },
            )
        aggregator.flush()
        document: dict[str, Any] = json.loads(
            storage.store_with_key.call_args.kwargs["data"],
            parse_constant=_reject_constant,
        )
        return document

    def test_non_finite_numbers_are_left_out_and_counted(self) -> None:
        document = self._stored_document("[1.0, NaN, 2.0, Infinity, -Infinity, 6.0]")

        assert document["values"] == [1.0, 2.0, 6.0]
        assert document["summary"]["count"] == 3
        assert document["summary"]["non_finite_count"] == 3
        assert document["summary"]["sum"] == 9.0
        assert document["summary"]["mean"] == 3.0
        assert document["summary"]["max"] == 6.0

    def test_points_and_lists_with_a_non_finite_number_are_left_out(self) -> None:
        document = self._stored_document('[{"x": 1.0, "y": NaN}, {"x": 2.0, "y": 4.0}, [1.0, Infinity]]')

        assert document["values"] == [{"x": 2.0, "y": 4.0}]
        assert document["summary"]["non_finite_count"] == 2
        assert document["summary"]["x_mean"] == 2.0

    def test_window_with_only_non_finite_numbers_is_recorded(self) -> None:
        document = self._stored_document("[NaN]")

        assert document["values"] == []
        assert document["summary"]["count"] == 0
        assert document["summary"]["non_finite_count"] == 1
        assert document["summary"]["min"] is None

    def test_number_too_large_for_a_float_counts_as_non_finite(self) -> None:
        document = self._stored_document(f"[1.0, 1{'0' * 400}]")

        assert document["values"] == [1.0]
        assert document["summary"]["non_finite_count"] == 1

    def test_non_finite_number_in_meta_becomes_null(self) -> None:
        document = self._stored_document("[1.0]", meta='{"scale": NaN, "bounds": [0, Infinity], "unit": "mm"}')

        assert document["meta"] == {"scale": None, "bounds": [0, None], "unit": "mm"}

    def test_point_with_text_coordinates_does_not_block_the_window(self) -> None:
        document = self._stored_document('[{"x": "a", "y": 1}, {"x": 2.0, "y": 4.0}]')

        assert document["summary"]["point_count"] == 1
