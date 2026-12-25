"""Unit tests for visualization discovery service."""

from __future__ import annotations

import dataclasses
import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from minio.error import S3Error

from src.storage.metric_documents import Metric, document_key, metadata_of
from src.visualization.discovery import (
    AlgorithmInfo,
    DirectoryInfo,
    DiscoveryService,
    MetricInfo,
)
from tools.demo import DemoStorage


def _make_loaded_route(algorithm: str, version: str, settings_relpath: str = "s.toml") -> SimpleNamespace:
    return SimpleNamespace(
        algorithm=algorithm,
        version=version,
        settings_relpath=settings_relpath,
        settings={},
    )


def _make_runtime_config(directories: dict[str, Path]) -> SimpleNamespace:
    return SimpleNamespace(directories=directories)


def _key(name: str, doc: object) -> str:
    if not isinstance(doc, dict):
        return f"p/1/m/2026-01-01/000000-{name.encode().hex()}.json"
    start = doc.get("window_start_unix", doc.get("window_end_unix", 0))
    return document_key(Metric.of(doc), start, name) if "metric_name" in doc else name


def _make_storage(
    bucket_map: dict[str, str] | None = None,
    objects_by_bucket: dict[str, list[dict]] | None = None,
    docs_by_key: dict[str, dict] | None = None,
    stat_map: dict[str, MagicMock] | None = None,
    *,
    lists_metadata: bool = False,
) -> MagicMock:
    """A storage with documents where the writers put them, whatever short name a test gives them."""
    storage = MagicMock()
    storage.buckets = bucket_map or {
        "artifacts": "artifacts",
        "aggregates": "aggregates",
        "metric-values": "metric-values",
        "inputs": "inputs",
    }

    docs_by_key = docs_by_key or {}
    objects_by_bucket = objects_by_bucket or {}

    objects: dict[str, dict[str, dict]] = {bucket: {} for bucket in storage.buckets}
    contents: dict[str, object] = {}
    for bucket, listed in objects_by_bucket.items():
        for obj in listed:
            doc = docs_by_key.get(obj["key"])
            key = obj["key"] if bucket == "artifacts" else _key(obj["key"], doc)
            contents[key] = doc
            has_facts = lists_metadata and isinstance(doc, dict)
            metadata = {f"x-amz-meta-{name}": value for name, value in metadata_of(doc).items()} if has_facts else {}
            objects[bucket][key] = {"size": 0, "last_modified": None, **obj, "key": key, "metadata": metadata}

    def _iter(bucket, prefix="", limit=None, *, start_after=None, with_metadata=False):
        keys = [key for key in sorted(objects[bucket]) if key.startswith(prefix) and key > (start_after or "")]
        return iter([objects[bucket][key] for key in keys[:limit]])

    def _folders(bucket, prefix=""):
        below = [key[len(prefix) :] for key in objects[bucket] if key.startswith(prefix)]
        return sorted({key.split("/")[0] for key in below if "/" in key})

    def _retrieve(bucket, key):
        return json.dumps(contents.get(key, docs_by_key.get(key))).encode("utf-8")

    storage.iter_objects.side_effect = _iter
    storage.list_objects.side_effect = lambda *args, **kwargs: list(_iter(*args, **kwargs))
    storage.list_folders.side_effect = _folders
    storage.retrieve_by_key.side_effect = _retrieve

    # Provide a fake _client with stat_object
    client = MagicMock()
    if stat_map is None:
        stat_map = {}

    def _stat(bucket, key):
        if (bucket, key) in stat_map:
            return stat_map[(bucket, key)]
        # Default empty stat
        stat = MagicMock()
        stat.metadata = {}
        stat.content_type = "application/octet-stream"
        stat.size = 0
        stat.last_modified = None
        return stat

    client.stat_object.side_effect = _stat
    storage._client = client
    return storage


class TestDirectoryInfo:
    def test_dataclass_is_frozen(self) -> None:
        info = DirectoryInfo(key="k", path=Path("/a"))
        with pytest.raises(dataclasses.FrozenInstanceError):
            info.key = "x"  # type: ignore[misc]

    def test_attrs(self) -> None:
        info = DirectoryInfo(key="path0", path=Path("/data"))
        assert info.key == "path0"
        assert info.path == Path("/data")


class TestAlgorithmInfo:
    def test_attrs(self) -> None:
        info = AlgorithmInfo(name="algoA", version="1.0.0", settings_path="s.toml")
        assert info.name == "algoA"
        assert info.version == "1.0.0"
        assert info.settings_path == "s.toml"


class TestMetricInfo:
    def test_post_init_fills_aggregation_types(self) -> None:
        m = MetricInfo(
            metric_name="m",
            processor_name="p",
            processor_version="1",
            aggregation_mask=1,
        )
        # Should be populated by mask_to_kind_names(1)
        assert isinstance(m.aggregation_types, list)

    def test_explicit_aggregation_types_preserved(self) -> None:
        m = MetricInfo(
            metric_name="m",
            processor_name="p",
            processor_version="1",
            aggregation_mask=0,
            aggregation_types=["CUSTOM"],
        )
        assert m.aggregation_types == ["CUSTOM"]


class TestListDirectories:
    def test_returns_dir_info_list(self) -> None:
        runtime = _make_runtime_config({"path0": Path("/data/a"), "path1": Path("/data/b")})
        storage = _make_storage()
        svc = DiscoveryService(runtime, {}, storage)

        result = svc.list_directories()

        assert len(result) == 2
        keys = {d.key for d in result}
        assert keys == {"path0", "path1"}
        assert all(isinstance(d, DirectoryInfo) for d in result)

    def test_empty_when_no_directories(self) -> None:
        runtime = _make_runtime_config({})
        storage = _make_storage()
        svc = DiscoveryService(runtime, {}, storage)
        assert svc.list_directories() == []


class TestGetAlgorithmForDirectory:
    def test_returns_algo_info_for_known_directory(self) -> None:
        runtime = _make_runtime_config({})
        storage = _make_storage()
        routes = {"path0": _make_loaded_route("algoA", "1.0.0", "settings0.toml")}
        svc = DiscoveryService(runtime, routes, storage)

        algo = svc.get_algorithm_for_directory("path0")

        assert algo is not None
        assert algo.name == "algoA"
        assert algo.version == "1.0.0"
        assert algo.settings_path == "settings0.toml"

    def test_returns_none_for_unknown_directory(self) -> None:
        runtime = _make_runtime_config({})
        storage = _make_storage()
        svc = DiscoveryService(runtime, {}, storage)

        assert svc.get_algorithm_for_directory("missing") is None


class TestListAlgorithms:
    def test_returns_unique_algorithms(self) -> None:
        runtime = _make_runtime_config({})
        storage = _make_storage()
        routes = {
            "path0": _make_loaded_route("algoA", "1.0.0"),
            "path1": _make_loaded_route("algoA", "1.0.0"),  # duplicate
            "path2": _make_loaded_route("algoB", "2.0.0"),
        }
        svc = DiscoveryService(runtime, routes, storage)

        algos = svc.list_algorithms()

        assert len(algos) == 2
        pairs = {(a.name, a.version) for a in algos}
        assert pairs == {("algoA", "1.0.0"), ("algoB", "2.0.0")}

    def test_empty_when_no_routes(self) -> None:
        runtime = _make_runtime_config({})
        storage = _make_storage()
        svc = DiscoveryService(runtime, {}, storage)
        assert svc.list_algorithms() == []


class TestDiscoverMetricsFromMinio:
    def test_returns_metric_info_objects(self) -> None:
        runtime = _make_runtime_config({})
        objects = [{"key": "a/b/agg1"}, {"key": "a/b/agg2"}]
        docs = {
            "a/b/agg1": {
                "metric_name": "accuracy",
                "processor_name": "p1",
                "processor_version": "1",
                "aggregation_mask": 1,
                "summary": {"count": 5, "sum": 10, "min": 1, "max": 3},
            },
            "a/b/agg2": {
                "metric_name": "accuracy",
                "processor_name": "p1",
                "processor_version": "1",
                "aggregation_mask": 1,
                "summary": {"count": 5, "sum": 5, "min": 0, "max": 4},
            },
        }
        storage = _make_storage(
            objects_by_bucket={"aggregates": objects},
            docs_by_key=docs,
        )
        svc = DiscoveryService(runtime, {}, storage)

        metrics = svc.discover_metrics_from_minio()

        assert len(metrics) == 1
        m = metrics[0]
        assert m.metric_name == "accuracy"
        assert m.summary["count"] == 10
        assert m.summary["sum"] == 15
        assert m.summary["min"] == 0
        assert m.summary["max"] == 4
        assert m.summary["avg"] == 1.5

    def test_filters_by_processor_name(self) -> None:
        runtime = _make_runtime_config({})
        objects = [{"key": "k1"}, {"key": "k2"}]
        docs = {
            "k1": {
                "metric_name": "m1",
                "processor_name": "p1",
                "processor_version": "1",
                "aggregation_mask": 0,
                "summary": {"count": 1, "sum": 1},
            },
            "k2": {
                "metric_name": "m2",
                "processor_name": "p2",
                "processor_version": "1",
                "aggregation_mask": 0,
                "summary": {"count": 1, "sum": 1},
            },
        }
        storage = _make_storage(objects_by_bucket={"aggregates": objects}, docs_by_key=docs)
        svc = DiscoveryService(runtime, {}, storage)

        metrics = svc.discover_metrics_from_minio(processor_name="p1")

        assert len(metrics) == 1
        assert metrics[0].processor_name == "p1"

    def test_filters_by_processor_version(self) -> None:
        runtime = _make_runtime_config({})
        objects = [{"key": "k1"}, {"key": "k2"}]
        docs = {
            "k1": {
                "metric_name": "m1",
                "processor_name": "p",
                "processor_version": "1.0.0",
                "aggregation_mask": 0,
                "summary": {"count": 1, "sum": 1},
            },
            "k2": {
                "metric_name": "m2",
                "processor_name": "p",
                "processor_version": "2.0.0",
                "aggregation_mask": 0,
                "summary": {"count": 1, "sum": 1},
            },
        }
        storage = _make_storage(objects_by_bucket={"aggregates": objects}, docs_by_key=docs)
        svc = DiscoveryService(runtime, {}, storage)

        metrics = svc.discover_metrics_from_minio(processor_version="2.0.0")

        assert len(metrics) == 1
        assert metrics[0].processor_version == "2.0.0"

    def _discover(self, *summaries: dict) -> dict:
        base = {"processor_name": "p", "processor_version": "1", "metric_name": "m"}
        docs = {
            f"k{i}": {**base, "window_start_unix": i * 60, "window_end_unix": i * 60 + 60, "summary": summary}
            for i, summary in enumerate(summaries)
        }
        storage = _make_storage(objects_by_bucket={"aggregates": [{"key": key} for key in docs]}, docs_by_key=docs)
        [metric] = DiscoveryService(_make_runtime_config({}), {}, storage).discover_metrics_from_minio()
        return metric.summary

    def test_metric_without_numbers_has_no_mean(self) -> None:
        """The aggregation writes sum and mean 0.0 for positions and categories."""
        summary = self._discover({"count": 12, "numeric_count": 0, "sum": 0.0, "mean": 0.0, "min": None, "max": None})

        assert summary["count"] == 12
        assert [summary[key] for key in ("sum", "avg", "min", "max")] == [None] * 4

    def test_mean_covers_only_the_numbers(self) -> None:
        summary = self._discover({"count": 4, "numeric_count": 2, "sum": 30.0, "min": 10.0, "max": 20.0})

        assert (summary["count"], summary["avg"]) == (4, 15.0)

    def test_windows_are_combined(self) -> None:
        summary = self._discover(
            {"count": 1, "numeric_count": 1, "sum": 4.0, "min": 4.0, "max": 4.0},
            {"count": 3, "numeric_count": 3, "sum": 0.0, "min": -1.0, "max": 1.0},
        )

        assert [summary[key] for key in ("count", "avg", "min", "max")] == [4, 1.0, -1.0, 4.0]
        assert summary["trend"] == [
            {"time": 60, "avg": 4.0, "min": 4.0, "max": 4.0},
            {"time": 120, "avg": 0.0, "min": -1.0, "max": 1.0},
        ]

    def test_only_new_windows_are_read_and_the_newest_first(self) -> None:
        metric = Metric("p", "1", "m")
        now = int(time.time()) // 60 * 60
        keys = [document_key(metric, now - 60 * i, "x") for i in (4, 3, 2, 1)]
        docs = {key: {"window_start_unix": 0, "window_end_unix": now} for key in keys}
        storage = _make_storage(objects_by_bucket={"aggregates": [{"key": key} for key in keys]}, docs_by_key=docs)
        service = DiscoveryService(_make_runtime_config({}), {}, storage)
        info = MetricInfo("m", "p", "1", 1)

        first, is_all = service.new_windows(info, 60, set(), most=2)
        then, is_all_now = service.new_windows(info, 60, {key for key, _ in first}, most=2)

        assert ([key for key, _ in first], is_all) == (keys[2:], False)
        assert ([key for key, _ in then], is_all_now) == (keys[:2], True)

    def test_document_that_is_not_an_object_is_skipped(self) -> None:
        storage = _make_storage(objects_by_bucket={"aggregates": [{"key": "k"}]}, docs_by_key={"k": []})

        assert DiscoveryService(_make_runtime_config({}), {}, storage).discover_metrics_from_minio() == []

    def test_skips_objects_without_metric_name(self) -> None:
        runtime = _make_runtime_config({})
        objects = [{"key": "k1"}]
        docs = {
            "k1": {
                "processor_name": "p",
                "processor_version": "1",
                "aggregation_mask": 0,
                "summary": {},
            },
        }
        storage = _make_storage(objects_by_bucket={"aggregates": objects}, docs_by_key=docs)
        svc = DiscoveryService(runtime, {}, storage)

        metrics = svc.discover_metrics_from_minio()
        assert metrics == []

    def test_time_range_filter_excludes_old_windows(self) -> None:
        runtime = _make_runtime_config({})
        now = time.time()
        objects = [{"key": "old"}, {"key": "new"}]
        docs = {
            "old": {
                "metric_name": "m",
                "processor_name": "p",
                "processor_version": "1",
                "aggregation_mask": 0,
                "window_end_unix": now - (60 * 60 * 24),  # 1 day ago
                "summary": {"count": 1, "sum": 1},
            },
            "new": {
                "metric_name": "m",
                "processor_name": "p",
                "processor_version": "1",
                "aggregation_mask": 0,
                "window_end_unix": now - 10,  # 10s ago
                "summary": {"count": 3, "sum": 3},
            },
        }
        storage = _make_storage(objects_by_bucket={"aggregates": objects}, docs_by_key=docs)
        svc = DiscoveryService(runtime, {}, storage)

        metrics = svc.discover_metrics_from_minio(time_range_minutes=10)

        assert len(metrics) == 1
        assert metrics[0].summary["count"] == 3

    def test_results_are_cached(self) -> None:
        runtime = _make_runtime_config({})
        storage = _make_storage(objects_by_bucket={"aggregates": []})
        svc = DiscoveryService(runtime, {}, storage)

        svc.discover_metrics_from_minio()
        svc.discover_metrics_from_minio()
        # Listed only once due to cache
        assert storage.list_folders.call_count == 1

    def test_refresh_bypasses_cache(self) -> None:
        runtime = _make_runtime_config({})
        storage = _make_storage(objects_by_bucket={"aggregates": []})
        svc = DiscoveryService(runtime, {}, storage)

        svc.discover_metrics_from_minio()
        svc.discover_metrics_from_minio(refresh=True)
        assert storage.list_folders.call_count == 2

    def test_handles_invalid_json_gracefully(self) -> None:
        runtime = _make_runtime_config({})
        storage = MagicMock()
        storage.buckets = {"aggregates": "aggregates"}
        storage.list_folders.side_effect = lambda _bucket, prefix="": [["p", "1", "m", "2026-01-01"][prefix.count("/")]]
        storage.iter_objects.return_value = [{"key": "p/1/m/2026-01-01/000000-bad.json", "metadata": {}}]
        storage.retrieve_by_key.return_value = b"not-json"
        svc = DiscoveryService(runtime, {}, storage)

        metrics = svc.discover_metrics_from_minio()
        assert metrics == []
        assert storage.retrieve_by_key.call_count == 1

    def test_storage_outage_is_not_an_empty_answer(self) -> None:
        runtime = _make_runtime_config({})
        storage = MagicMock()
        storage.buckets = {"aggregates": "aggregates"}
        storage.list_folders.side_effect = RuntimeError("boom")
        svc = DiscoveryService(runtime, {}, storage)

        with pytest.raises(RuntimeError):
            svc.discover_metrics_from_minio()


class TestWhatIsRead:
    """Asking for less must cost less: a storage with years of results has to stay usable."""

    NOW = 1_767_268_800.0  # 2026-01-01 12:00 UTC

    @pytest.fixture(autouse=True)
    def _clock(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("src.visualization.discovery.time_module", SimpleNamespace(time=lambda: self.NOW))

    def _doc(self, name: str, minutes_ago: int, value: float = 1.0, **more: object) -> dict:
        start = int(self.NOW) - minutes_ago * 60
        summary = {"count": 1, "numeric_count": 1, "sum": value, "min": value, "max": value}
        times = {"window_start_unix": start, "window_end_unix": start + 60}
        names = {"processor_name": "p/1", "processor_version": "1.0", "metric_name": name}
        return {**names, **times, "aggregation_mask": 3, "summary": summary, "values": [value], **more}

    def _service(self, docs: list[dict], *, lists_metadata: bool = True) -> tuple[DiscoveryService, MagicMock]:
        by_key = {f"d{i}": doc for i, doc in enumerate(docs)}
        listed = [{"key": key} for key in by_key]
        storage = _make_storage(
            objects_by_bucket={"aggregates": listed, "metric-values": listed},
            docs_by_key=by_key,
            lists_metadata=lists_metadata,
        )
        return DiscoveryService(_make_runtime_config({}), {}, storage), storage

    def test_the_list_of_metrics_reads_no_document(self) -> None:
        service, storage = self._service([self._doc(name, i) for name in ("a b", "ä/ö", "") for i in range(5)])

        metrics = service.discover_metrics_from_minio()

        assert {(m.processor_name, m.metric_name, m.summary["count"]) for m in metrics} == {
            ("p/1", "a b", 5),
            ("p/1", "ä/ö", 5),
            ("p/1", "", 5),
        }
        storage.retrieve_by_key.assert_not_called()

    def test_a_storage_that_lists_no_metadata_gives_the_same_answer_and_is_read_once(self) -> None:
        docs = [self._doc(name, i, value=i) for name in ("a", "b") for i in range(1, 5)]
        expected = self._service(docs)[0].discover_metrics_from_minio()
        service, storage = self._service(docs, lists_metadata=False)

        assert service.discover_metrics_from_minio(refresh=True) == expected
        assert service.discover_metrics_from_minio(refresh=True) == expected
        assert storage.retrieve_by_key.call_count == len(docs)

    def test_values_are_read_once_as_long_as_the_document_is_the_same(self) -> None:
        docs = [self._doc("a", minutes, value=minutes) for minutes in (3, 2, 1)]
        service, storage = self._service(docs)
        etags = {"d0": "x", "d1": "x", "d2": "x"}
        listing = storage.iter_objects.side_effect
        storage.iter_objects.side_effect = lambda *args, **kwargs: iter(
            [{**obj, "etag": etags[f"d{i}"]} for i, obj in enumerate(listing(*args, **kwargs))]
        )

        def values() -> list[float]:
            return service.get_metric_values_with_meta("p/1", "1.0", "a")["values"]

        assert values() == values() == [3, 2, 1]
        assert storage.retrieve_by_key.call_count == 3
        etags["d2"] = "y"
        assert values() == [3, 2, 1]
        assert storage.retrieve_by_key.call_count == 4

    def test_the_memory_for_values_has_a_limit(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("src.visualization.discovery._CACHED_VALUES", 5)
        service, storage = self._service([self._doc("a", minutes, value=minutes) for minutes in range(9, 0, -1)])
        listing = storage.iter_objects.side_effect
        storage.iter_objects.side_effect = lambda *args, **kwargs: iter(
            [{**obj, "etag": "x"} for obj in listing(*args, **kwargs)]
        )

        for _ in range(2):
            assert service.get_metric_values_with_meta("p/1", "1.0", "a")["values"] == list(range(9, 0, -1))
        assert service._values_cached <= 5

    def test_one_metric_lists_only_its_prefix(self) -> None:
        service, storage = self._service([self._doc("a", 1), self._doc("ab", 1), self._doc("b", 1)])

        [metric] = service.discover_metrics_from_minio(
            processor_name="p/1", processor_version="1.0", metric_name="a", refresh=True
        )
        service.get_metric_values_with_meta("p/1", "1.0", "a")

        assert metric.metric_name == "a"
        calls = [*storage.list_folders.call_args_list, *storage.iter_objects.call_args_list]
        assert {call.args[1] for call in calls} == {"p%2F1/1.0/a/"}

    @pytest.mark.parametrize("lists_metadata", [True, False])
    @pytest.mark.parametrize(("hours", "started"), [(24, 1439), (2, 125), (1, 119)])
    def test_a_long_window_that_ended_in_the_time_range_is_found(
        self, hours: int, started: int, *, lists_metadata: bool
    ) -> None:
        end = int(self.NOW) - started * 60 + hours * 3600
        service, _ = self._service([self._doc("a", started, window_end_unix=end)], lists_metadata=lists_metadata)

        [metric] = service.discover_metrics_from_minio(time_range_minutes=60)

        assert metric.summary["count"] == 1

    def test_a_time_range_lists_only_its_days(self) -> None:
        day = 24 * 60
        service, storage = self._service([self._doc("a", minutes, value=minutes) for minutes in range(1, 9 * day, 60)])
        seen: list[str] = []
        listing = storage.iter_objects.side_effect

        def watch(*args: object, **kwargs: object) -> object:
            for obj in listing(*args, **kwargs):
                seen.append(obj["key"].split("/")[3])
                yield obj

        storage.iter_objects.side_effect = watch

        [metric] = service.discover_metrics_from_minio(time_range_minutes=100)
        assert service.get_metric_values_with_meta("p/1", "1.0", "a", 100)["values"] == [61, 1]

        assert metric.summary["count"] == 2
        assert set(seen) == {"2026-01-01"}
        assert len(seen) == 3 * 2, "nothing older than an hour before the range, once per bucket"

    def test_the_newest_documents_count_when_there_are_too_many(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("src.visualization.discovery.MAX_LISTED", 20)
        docs = [self._doc(name, minutes, value=minutes) for name in "ab" for minutes in range(0, 40 * 1440, 500)]
        service, _ = self._service(docs)

        metrics = service.discover_metrics_from_minio()

        assert [metric.summary["count"] for metric in metrics] == [10, 10]
        assert [metric.summary["max"] for metric in metrics] == [4500, 4500]
        assert service.is_complete("aggregates") is False

    def test_documents_of_one_window_are_added_up(self) -> None:
        late = {"count": 3, "numeric_count": 3, "sum": 12.0, "min": 0.5, "max": 9.0}
        service, _ = self._service([self._doc("a", 2, 4.0), self._doc("a", 1, 5.0), self._doc("a", 2, summary=late)])

        [metric] = service.discover_metrics_from_minio()

        assert [step["avg"] for step in metric.summary["trend"]] == [4.0, 5.0], (
            "one step per window, however many documents it has"
        )
        assert [metric.summary[key] for key in ("count", "sum", "min", "max")] == [5, 21.0, 0.5, 9.0]

    def test_a_name_too_long_for_a_key_is_shown_whole(self) -> None:
        name = "größe " * 40
        service, _ = self._service([self._doc(name, 1)])

        [metric] = service.discover_metrics_from_minio()

        assert metric.metric_name == name
        assert service.get_metric_values_with_meta("p/1", "1.0", name)["values"] == [1.0]

    def test_other_objects_in_the_bucket_are_not_metrics(self) -> None:
        service, storage = self._service([self._doc("a", 1)])
        others = ("audit/2026/01/01/x.json", "ab/cd/" + "0" * 64, "%layout/migrated.json")
        listing = storage.iter_objects.side_effect
        folders = storage.list_folders.side_effect
        storage.iter_objects.side_effect = lambda bucket, prefix="", *args, **kwargs: iter(
            [
                *listing(bucket, prefix, *args, **kwargs),
                *({"key": key, "metadata": {}} for key in others if key.startswith(prefix)),
            ]
        )
        storage.list_folders.side_effect = lambda bucket, prefix="": [
            *folders(bucket, prefix),
            *(
                key[len(prefix) :].split("/")[0]
                for key in others
                if "/" in key[len(prefix) :] and key.startswith(prefix)
            ),
        ]

        assert [metric.metric_name for metric in service.discover_metrics_from_minio()] == ["a"]
        assert not any(call.args[-1].startswith("ab/") for call in storage.list_folders.call_args_list)


class TestGetMetricArtifact:
    def test_returns_none_when_no_artifact_key(self) -> None:
        runtime = _make_runtime_config({})
        storage = _make_storage()
        svc = DiscoveryService(runtime, {}, storage)
        metric = MetricInfo(
            metric_name="m",
            processor_name="p",
            processor_version="1",
            aggregation_mask=0,
            artifact_key=None,
        )
        assert svc.get_metric_artifact(metric) is None

    def test_returns_parsed_doc(self) -> None:
        runtime = _make_runtime_config({})
        objects = [{"key": "agg/key"}]
        docs = {"agg/key": {"foo": "bar"}}
        storage = _make_storage(
            objects_by_bucket={"aggregates": objects},
            docs_by_key=docs,
        )
        svc = DiscoveryService(runtime, {}, storage)
        metric = MetricInfo(
            metric_name="m",
            processor_name="p",
            processor_version="1",
            aggregation_mask=0,
            artifact_key="agg/key",
        )

        result = svc.get_metric_artifact(metric)
        assert result == {"foo": "bar"}

    def test_returns_none_on_exception(self) -> None:
        runtime = _make_runtime_config({})
        storage = MagicMock()
        storage.buckets = {"aggregates": "aggregates"}
        storage.retrieve_by_key.side_effect = RuntimeError("boom")
        svc = DiscoveryService(runtime, {}, storage)
        metric = MetricInfo(
            metric_name="m",
            processor_name="p",
            processor_version="1",
            aggregation_mask=0,
            artifact_key="key",
        )
        assert svc.get_metric_artifact(metric) is None


class TestGetMetricValuesWithMeta:
    def test_values_written_by_both_services_are_counted_once(self) -> None:
        doc = {"processor_name": "p", "processor_version": "1", "metric_name": "m", "aggregation_mask": 2}
        storage = _make_storage(
            objects_by_bucket={"metric-values": [{"key": "mv1"}], "aggregates": [{"key": "agg1"}]},
            docs_by_key={"mv1": {**doc, "values": [1, 2]}, "agg1": {**doc, "values": [1, 2]}},
        )

        result = DiscoveryService(_make_runtime_config({}), {}, storage).get_metric_values_with_meta("p", "1", "m")

        assert result["values"] == [1, 2]
        assert result["aggregation_mask"] == 2

    def test_falls_back_to_the_values_in_the_aggregates(self) -> None:
        doc = {"processor_name": "p", "processor_version": "1", "metric_name": "m", "aggregation_mask": 2}
        storage = _make_storage(
            objects_by_bucket={"metric-values": [], "aggregates": [{"key": "agg1"}]},
            docs_by_key={"agg1": {**doc, "values": [3, 4]}},
        )

        result = DiscoveryService(_make_runtime_config({}), {}, storage).get_metric_values_with_meta("p", "1", "m")

        assert result["values"] == [3, 4]

    def test_values_are_in_time_order(self) -> None:
        doc = {"processor_name": "p", "processor_version": "1", "metric_name": "m"}
        storage = _make_storage(
            objects_by_bucket={"metric-values": [{"key": "late"}, {"key": "early"}]},
            docs_by_key={
                "late": {**doc, "window_start_unix": 120, "values": [3]},
                "early": {**doc, "window_start_unix": 60, "values": [1, 2]},
            },
        )

        result = DiscoveryService(_make_runtime_config({}), {}, storage).get_metric_values_with_meta("p", "1", "m")

        assert result["values"] == [1, 2, 3]

    def test_empty_when_nothing_matches(self) -> None:
        runtime = _make_runtime_config({})
        storage = _make_storage(objects_by_bucket={"metric-values": [], "aggregates": []})
        svc = DiscoveryService(runtime, {}, storage)

        result = svc.get_metric_values_with_meta("p", "1", "m")
        assert result == {"values": [], "aggregation_mask": 0, "meta": None}

    def test_time_range_filter_excludes_old(self) -> None:
        runtime = _make_runtime_config({})
        now = time.time()
        objects = [{"key": "old"}, {"key": "new"}]
        docs = {
            "old": {
                "processor_name": "p",
                "processor_version": "1",
                "metric_name": "m",
                "aggregation_mask": 2,
                "window_end_unix": now - 86_400,
                "values": [10],
            },
            "new": {
                "processor_name": "p",
                "processor_version": "1",
                "metric_name": "m",
                "aggregation_mask": 2,
                "window_end_unix": now - 5,
                "values": [20],
            },
        }
        storage = _make_storage(
            objects_by_bucket={"metric-values": objects, "aggregates": []},
            docs_by_key=docs,
        )
        svc = DiscoveryService(runtime, {}, storage)

        result = svc.get_metric_values_with_meta("p", "1", "m", time_range_minutes=10)
        assert result["values"] == [20]


class TestListRecentTasks:
    def test_collects_task_info_from_metadata(self) -> None:
        runtime = _make_runtime_config({})
        objects = [{"key": "ab/cd/hash1"}, {"key": "ab/cd/hash2"}]
        stat1 = MagicMock()
        stat1.metadata = {
            "x-amz-meta-task_id": "task-A",
            "x-amz-meta-name": "art1.json",
            "x-amz-meta-processor_name": "p1",
            "x-amz-meta-processor_version": "1.0.0",
        }
        stat1.content_type = "application/json"
        stat1.size = 100
        stat1.last_modified = datetime(2024, 1, 1, 0, 0, 0)

        stat2 = MagicMock()
        stat2.metadata = {
            "x-amz-meta-task_id": "task-B",
            "x-amz-meta-name": "art2.png",
            "x-amz-meta-processor_name": "p2",
            "x-amz-meta-processor_version": "2.0.0",
        }
        stat2.content_type = "image/png"
        stat2.size = 500
        stat2.last_modified = datetime(2024, 1, 2, 0, 0, 0)

        storage = _make_storage(
            objects_by_bucket={"artifacts": objects},
            stat_map={
                ("artifacts", "ab/cd/hash1"): stat1,
                ("artifacts", "ab/cd/hash2"): stat2,
            },
        )
        svc = DiscoveryService(runtime, {}, storage)

        tasks = svc.list_recent_tasks()

        assert len(tasks) == 2
        # Sorted most-recent first
        assert tasks[0]["task_id"] == "task-B"
        assert tasks[1]["task_id"] == "task-A"
        assert tasks[0]["processor_name"] == "p2"

    def test_filters_by_processor_name(self) -> None:
        runtime = _make_runtime_config({})
        objects = [{"key": "k1"}, {"key": "k2"}]
        stat1 = MagicMock()
        stat1.metadata = {
            "x-amz-meta-task_id": "task1",
            "x-amz-meta-name": "f.json",
            "x-amz-meta-processor_name": "wanted",
        }
        stat1.content_type = "application/json"
        stat1.size = 1
        stat1.last_modified = datetime(2024, 1, 1)

        stat2 = MagicMock()
        stat2.metadata = {
            "x-amz-meta-task_id": "task2",
            "x-amz-meta-name": "f.json",
            "x-amz-meta-processor_name": "other",
        }
        stat2.content_type = "application/json"
        stat2.size = 1
        stat2.last_modified = datetime(2024, 1, 1)

        storage = _make_storage(
            objects_by_bucket={"artifacts": objects},
            stat_map={("artifacts", "k1"): stat1, ("artifacts", "k2"): stat2},
        )
        svc = DiscoveryService(runtime, {}, storage)

        tasks = svc.list_recent_tasks(processor_name="wanted")
        assert len(tasks) == 1
        assert tasks[0]["task_id"] == "task1"

    def test_skips_objects_without_task_id(self) -> None:
        runtime = _make_runtime_config({})
        objects = [{"key": "no-task"}]
        stat = MagicMock()
        stat.metadata = {}
        stat.content_type = "application/json"
        stat.size = 0
        stat.last_modified = None
        storage = _make_storage(
            objects_by_bucket={"artifacts": objects},
            stat_map={("artifacts", "no-task"): stat},
        )
        svc = DiscoveryService(runtime, {}, storage)
        assert svc.list_recent_tasks() == []

    def test_applies_offset_and_limit(self) -> None:
        runtime = _make_runtime_config({})
        objects = []
        stat_map = {}
        # Create 5 tasks with monotonic timestamps so order is stable
        for i in range(5):
            key = f"key{i}"
            objects.append({"key": key})
            s = MagicMock()
            s.metadata = {
                "x-amz-meta-task_id": f"task{i}",
                "x-amz-meta-name": "a.json",
                "x-amz-meta-processor_name": "p",
            }
            s.content_type = "application/json"
            s.size = 1
            s.last_modified = datetime(2024, 1, i + 1)
            stat_map[("artifacts", key)] = s

        storage = _make_storage(
            objects_by_bucket={"artifacts": objects},
            stat_map=stat_map,
        )
        svc = DiscoveryService(runtime, {}, storage)
        tasks = svc.list_recent_tasks(limit=2, offset=1)
        assert len(tasks) == 2
        # Most recent is task4; offset=1 skips to task3
        assert tasks[0]["task_id"] == "task3"
        assert tasks[1]["task_id"] == "task2"


class TestListTaskArtifacts:
    def test_returns_only_matching_task_artifacts(self) -> None:
        runtime = _make_runtime_config({})
        objects = [{"key": "k1"}, {"key": "k2"}, {"key": "k3"}]

        def _stat(task_id, name):
            s = MagicMock()
            s.metadata = {"x-amz-meta-task_id": task_id, "x-amz-meta-name": name}
            s.content_type = "application/json"
            s.size = 10
            s.last_modified = datetime(2024, 1, 1)
            return s

        stat_map = {
            ("artifacts", "k1"): _stat("wanted", "a.json"),
            ("artifacts", "k2"): _stat("other", "b.json"),
            ("artifacts", "k3"): _stat("wanted", "c.json"),
        }
        storage = _make_storage(
            objects_by_bucket={"artifacts": objects},
            stat_map=stat_map,
        )
        svc = DiscoveryService(runtime, {}, storage)

        artifacts = svc.list_task_artifacts("wanted")
        names = {a["name"] for a in artifacts}
        assert names == {"a.json", "c.json"}

    def test_returns_empty_for_missing_task(self) -> None:
        runtime = _make_runtime_config({})
        storage = _make_storage(objects_by_bucket={"artifacts": []})
        svc = DiscoveryService(runtime, {}, storage)
        assert svc.list_task_artifacts("nope") == []

    def test_storage_outage_is_not_an_empty_answer(self) -> None:
        runtime = _make_runtime_config({})
        storage = MagicMock()
        storage.buckets = {"artifacts": "artifacts"}
        storage.iter_objects.side_effect = RuntimeError("boom")
        svc = DiscoveryService(runtime, {}, storage)
        with pytest.raises(RuntimeError):
            svc.list_task_artifacts("any")

    def test_refused_metadata_is_not_an_empty_list(self) -> None:
        storage = _make_storage(objects_by_bucket={"artifacts": [{"key": "a"}]})
        storage._client.stat_object.side_effect = S3Error(
            None, "AccessDenied", "denied", "artifacts/a", "request", "host"
        )

        with pytest.raises(S3Error):
            DiscoveryService(_make_runtime_config({}), {}, storage).list_recent_tasks()

    def test_requests_that_arrive_together_read_the_metadata_once(self) -> None:
        storage = _make_storage(objects_by_bucket={"artifacts": [{"key": str(i)} for i in range(20)]})
        stat = storage._client.stat_object.side_effect
        storage._client.stat_object.side_effect = lambda *args: (time.sleep(0.002), stat(*args))[1]
        svc = DiscoveryService(_make_runtime_config({}), {}, storage)

        with ThreadPoolExecutor(4) as pool:
            list(pool.map(lambda _: svc.list_recent_tasks(), range(4)))

        assert storage._client.stat_object.call_count == 20

    def test_reading_that_stops_at_the_limit_is_not_complete(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("src.visualization.discovery.MINIO_MAX_OBJECTS", 2)
        storage = _make_storage(
            objects_by_bucket={"artifacts": [{"key": "a"}], "aggregates": [{"key": f"aa{i}"} for i in range(3)]}
        )
        svc = DiscoveryService(_make_runtime_config({}), {}, storage)
        storage.retrieve_by_key.side_effect = lambda *_: b"{}"

        svc.list_recent_tasks()
        svc.discover_metrics_from_minio()

        assert svc.is_complete("artifacts") is True
        assert svc.is_complete("aggregates") is False

    def test_metadata_is_read_once_per_artifact(self) -> None:
        storage = _make_storage(objects_by_bucket={"artifacts": [{"key": "a"}, {"key": "b"}]})
        svc = DiscoveryService(_make_runtime_config({}), {}, storage)

        svc.list_recent_tasks()
        svc.list_task_artifacts("t")

        assert storage._client.stat_object.call_count == 2

    def test_a_new_artifact_is_listed_a_few_seconds_later_at_most(self, monkeypatch: pytest.MonkeyPatch) -> None:
        now = [1000.0]
        monkeypatch.setattr("src.visualization.discovery.time_module", SimpleNamespace(time=lambda: now[0]))
        storage = DemoStorage(reachable=True)
        listing = MagicMock(side_effect=storage.iter_objects)
        monkeypatch.setattr(storage, "iter_objects", listing)
        svc = DiscoveryService(_make_runtime_config({}), {}, storage)
        assert svc.list_recent_tasks() == []
        storage.put("artifacts", "ab/r", b"{}", "application/json", 0, task_id="t1", name="r.json", processor_name="p")

        svc.list_latest_tasks()
        assert listing.call_count == 1
        now[0] += 10

        assert [task["task_id"] for task in svc.list_recent_tasks()] == ["t1"]

    def test_a_storage_that_lists_metadata_is_asked_once_for_all_artifacts(self) -> None:
        storage = DemoStorage(reachable=True)
        storage.put("artifacts", "ab/r", b"{}", "application/json", 0, task_id="t1", name="r.json", processor_name="p")
        storage._client.stat_object = MagicMock(side_effect=AssertionError)

        [task] = DiscoveryService(_make_runtime_config({}), {}, storage).list_recent_tasks()

        assert (task["task_id"], task["processor_name"], task["timestamp"]) == ("t1", "p", "1970-01-01T00:00:00+00:00")
        assert task["artifacts"] == [
            {"name": "r.json", "key": "ab/r", "bucket": "artifacts", "size": 2, "mime": "application/json"}
        ]


class TestGuessMimeType:
    def test_uses_extension_mapping(self) -> None:
        runtime = _make_runtime_config({})
        storage = _make_storage()
        svc = DiscoveryService(runtime, {}, storage)
        assert svc._guess_mime_type("foo.png") == "image/png"
        assert svc._guess_mime_type("foo.unknown") == "application/octet-stream"


class TestLatestTasks:
    def test_every_processor_has_its_newest_task_however_busy_the_others_are(self) -> None:
        def stat(processor: str, minute: int) -> MagicMock:
            metadata = {"x-amz-meta-task_id": f"{processor}{minute}", "x-amz-meta-processor_name": processor}
            at = datetime.fromisoformat(f"2026-01-01T{minute // 60:02}:{minute % 60:02}:00")
            return MagicMock(metadata=metadata, content_type="image/png", size=1, last_modified=at)

        stats: dict[str, MagicMock] = {f"busy{i}": stat("busy", i + 10) for i in range(300)} | {
            "old": stat("rare", 1),
            "new": stat("rare", 2),
        }
        storage = _make_storage(
            objects_by_bucket={"artifacts": [{"key": key} for key in stats]},
            stat_map={("artifacts", key): found for key, found in stats.items()},
        )
        discovery = DiscoveryService(_make_runtime_config({}), {}, storage)

        latest = {task["processor_name"]: task["task_id"] for task in discovery.list_latest_tasks()}

        assert latest == {"busy": "busy309", "rare": "rare2"}
