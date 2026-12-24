"""No task is lost: what the worker pool commits, and when, seen from the broker."""

from __future__ import annotations

import hashlib
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock, patch

import pytest

from src.algorithms.base import Processor
from src.dispatch.dispatcher import Dispatcher, DispatchPlan
from src.domain.evaluation import AggregationType
from src.domain.events import EventEnvelope, EventType
from src.domain.results import Measurement, ProcessorResult
from src.observability.correlation import get_correlation_id
from src.observability.metrics import KAFKA_CONSUME_ERRORS
from src.streaming.producer import DeliveryError, EventProducer
from src.workers import kafka_pool as kafka_pool_module
from src.workers.kafka_pool import KafkaWorkerPool, WorkerDiedError
from tests.unit.kafka_doubles import (
    AssignedConsumer,
    FakeConsumerClient,
    FakeMessage,
    FakeProducerClient,
    MockCluster,
    event_producer,
    kafka_config,
    task_created,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping

TASKS = "tapline.tasks"
IMPATIENT = replace(kafka_config(), consumer_max_poll_interval_ms=100)  # A worker shows after 25 ms that it is alive.


class ThresholdProcessor(Processor):
    """Reports the threshold it was initialized with, and can be held inside ``run``."""

    name = "threshold"
    version = "1.0"

    def __init__(self) -> None:
        self.runs = 0
        self.running = threading.Event()
        self.may_finish = threading.Event()
        self.may_finish.set()
        self._threshold: float | None = None

    def initialize(self, settings: Mapping[str, Any]) -> None:
        self._threshold = settings["threshold"]

    def run(self, image_bytes: bytes, settings: Mapping[str, Any]) -> ProcessorResult:
        self.runs += 1
        self.running.set()
        assert self.may_finish.wait(10)
        return ProcessorResult(metrics={"threshold": Measurement(self._threshold, AggregationType.STATS)})


@pytest.fixture
def processor() -> ThresholdProcessor:
    return ThresholdProcessor()


@pytest.fixture
def image(tmp_path: Path) -> str:
    path = tmp_path / "image.png"
    path.write_bytes(b"image")
    return str(path)


@pytest.fixture
def cluster() -> Iterator[MockCluster]:
    with patch("src.streaming.consumer.Consumer", AssignedConsumer):
        yield MockCluster()


@pytest.fixture
def make_pool(tmp_path: Path) -> Iterator[Callable[..., KafkaWorkerPool]]:
    """Builds pools with one worker, and stops them also when the test fails."""
    pools = []

    def make(processor: Processor, producer: EventProducer, config: Any = None, **options: Any) -> KafkaWorkerPool:
        routes = {"inbox": DispatchPlan(processor=processor, settings={"threshold": 0.5})}
        pool = KafkaWorkerPool(
            kafka_config=config or kafka_config(),
            dispatcher=Dispatcher(routes),
            storage=MagicMock(),
            producer=producer,
            directories={"inbox": tmp_path},
            **{"max_workers": 1, **options},
        )
        pools.append(pool)
        return pool

    yield make
    for pool in pools:
        pool.stop()


def _start(pool: KafkaWorkerPool, client: FakeConsumerClient) -> None:
    with patch("src.streaming.consumer.Consumer", return_value=client):
        pool.start(wait_for_ready=False)


def _message(image: str, offset: int = 0) -> FakeMessage:
    return FakeMessage(task_created(f"t-{offset}", image).to_json().encode(), topic=TASKS, offset=offset)


def _wait_for(condition: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 10
    while not condition():
        assert time.monotonic() < deadline, "condition not met in time"
        time.sleep(0.01)


class TestAgainstABroker:
    def test_the_worker_continues_after_messages_it_cannot_use(
        self,
        make_pool: Callable[..., KafkaWorkerPool],
        cluster: MockCluster,
        processor: ThresholdProcessor,
        image: str,
    ) -> None:
        invalid = KAFKA_CONSUME_ERRORS.labels(topic=TASKS, error_type="invalid_task")
        before = invalid._value.get()
        cluster.put(TASKS, b"not json")
        cluster.put(TASKS, EventEnvelope.create(EventType.TASK_CREATED, "inbox", {"task_id": "no-path"}))
        cluster.put(TASKS, task_created("t-good", image))
        producer = EventProducer(cluster.config)
        pool = make_pool(processor, producer, cluster.config, commit_batch_size=1)

        pool.start()
        _wait_for(lambda: cluster.committed(TASKS).get(0, 0) >= 3)
        pool.raise_if_worker_died()
        pool.stop()
        producer.close()

        assert processor.runs == 1
        assert invalid._value.get() - before == 1

    def test_a_stop_finishes_the_running_task_and_leaves_the_rest(
        self,
        make_pool: Callable[..., KafkaWorkerPool],
        cluster: MockCluster,
        processor: ThresholdProcessor,
        image: str,
    ) -> None:
        for i in range(3):
            cluster.put(TASKS, task_created(f"t-{i}", image))
        processor.may_finish.clear()
        producer = EventProducer(cluster.config)
        pool = make_pool(processor, producer, cluster.config, commit_batch_size=100)
        pool.start()
        assert processor.running.wait(10)

        stopping = threading.Thread(target=pool.stop)
        stopping.start()
        _wait_for(pool._stop.is_set)
        processor.may_finish.set()
        stopping.join(10)
        producer.close()

        assert processor.runs == 1
        assert cluster.committed(TASKS) == {0: 1}

    def test_a_batch_commit_covers_every_partition(
        self,
        make_pool: Callable[..., KafkaWorkerPool],
        cluster: MockCluster,
        processor: ThresholdProcessor,
        image: str,
    ) -> None:
        for partition in (0, 1, 3):
            cluster.put(TASKS, task_created(f"t-{partition}", image), partition=partition)
        # The events of the tasks go to the same topic, so keep them out of the way
        pool = make_pool(
            processor,
            event_producer(FakeProducerClient()),
            cluster.config,
            commit_batch_size=3,
            commit_interval_sec=3600,
        )

        pool.start()
        _wait_for(lambda: len(cluster.committed(TASKS)) == 3)

        assert cluster.committed(TASKS) == {0: 1, 1: 1, 3: 1}
        pool.stop()


class TestCommitWaitsForDelivery:
    def test_nothing_is_committed_while_events_are_on_their_way(
        self,
        make_pool: Callable[..., KafkaWorkerPool],
        processor: ThresholdProcessor,
        image: str,
    ) -> None:
        consumer, kafka = FakeConsumerClient([_message(image)]), FakeProducerClient()
        kafka.stalled = True
        pool = make_pool(processor, event_producer(kafka), commit_batch_size=1, commit_interval_sec=0)
        _start(pool, consumer)
        assert processor.running.wait(10)
        time.sleep(0.1)
        assert consumer.commits == []

        kafka.stalled = False
        _wait_for(lambda: consumer.commits != [])
        pool.stop()

        assert consumer.commits == [{(TASKS, 0): 1}]
        assert "TASK_COMPLETED" in [event["event_type"] for _, event in kafka.delivered]

    @pytest.mark.parametrize("topic", ["tapline.tasks", "tapline.results", "tapline.metrics", "tapline.audit"])
    def test_a_failed_delivery_stops_the_worker_without_a_commit(
        self,
        make_pool: Callable[..., KafkaWorkerPool],
        processor: ThresholdProcessor,
        image: str,
        topic: str,
    ) -> None:
        consumer, kafka = FakeConsumerClient([_message(image), _message(image, 1)]), FakeProducerClient()
        kafka.failing_topics = {topic}
        pool = make_pool(processor, event_producer(kafka), commit_batch_size=1)
        _start(pool, consumer)

        _wait_for(pool._futures[0].done)
        with pytest.raises(WorkerDiedError) as died:
            pool.raise_if_worker_died()
        pool.stop()

        assert isinstance(died.value.__cause__, DeliveryError)
        assert processor.runs == 1
        assert consumer.commits == []

    def test_a_stop_does_not_wait_for_a_broker_that_is_gone(
        self,
        make_pool: Callable[..., KafkaWorkerPool],
        processor: ThresholdProcessor,
        image: str,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(kafka_pool_module, "_DELIVERY_GRACE_SEC", 0.05)
        consumer, kafka = FakeConsumerClient([_message(image)]), FakeProducerClient()
        kafka.stalled = True
        pool = make_pool(processor, event_producer(kafka), commit_batch_size=1)
        _start(pool, consumer)
        assert processor.running.wait(10)

        pool.stop()

        assert consumer.commits == []


class TestStop:
    def test_consumers_close_at_the_same_time(self, processor: ThresholdProcessor) -> None:
        """Each one can wait for a broker that is away."""
        all_closing = threading.Barrier(3, timeout=5)

        class SlowToClose(FakeConsumerClient):
            def close(self) -> None:
                all_closing.wait()

        pool = KafkaWorkerPool(
            kafka_config=kafka_config(),
            dispatcher=MagicMock(),
            storage=MagicMock(),
            producer=event_producer(FakeProducerClient()),
            directories={},
            max_workers=3,
        )
        with patch("src.streaming.consumer.Consumer", side_effect=lambda _config: SlowToClose([])):
            pool.start(wait_for_ready=False)

        pool.stop()

        assert not all_closing.broken

    def test_a_task_that_does_not_end_is_left_uncommitted(
        self,
        make_pool: Callable[..., KafkaWorkerPool],
        processor: ThresholdProcessor,
        image: str,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(kafka_pool_module, "_WORKER_STOP_TIMEOUT_SEC", 0.1)
        consumer = FakeConsumerClient([_message(image)])
        pool = make_pool(processor, event_producer(FakeProducerClient()), commit_batch_size=1)
        processor.may_finish.clear()
        _start(pool, consumer)
        assert processor.running.wait(10)

        started = time.monotonic()
        pool.stop()
        elapsed = time.monotonic() - started
        processor.may_finish.set()

        assert elapsed < 2
        assert consumer.commits == []


class TestCommitTriggers:
    def test_an_idle_worker_commits_what_it_has_processed(
        self, make_pool: Callable[..., KafkaWorkerPool], processor: ThresholdProcessor, image: str
    ) -> None:
        consumer = FakeConsumerClient([_message(image)])
        pool = make_pool(
            processor, event_producer(FakeProducerClient()), commit_batch_size=100, commit_interval_sec=0.05
        )

        _start(pool, consumer)
        _wait_for(lambda: consumer.commits != [])

        assert consumer.commits == [{(TASKS, 0): 1}]
        pool.stop()

    def test_a_message_that_arrives_during_the_stop_is_left_for_the_next_run(
        self,
        make_pool: Callable[..., KafkaWorkerPool],
        processor: ThresholdProcessor,
        image: str,
    ) -> None:
        def arrives_during_the_stop() -> FakeMessage:
            pool._stop.set()
            return _message(image, 1)

        consumer = FakeConsumerClient([_message(image), arrives_during_the_stop])
        pool = make_pool(processor, event_producer(FakeProducerClient()), commit_batch_size=100)
        _start(pool, consumer)
        _wait_for(pool._futures[0].done)
        pool.stop()

        assert processor.runs == 1
        assert consumer.commits == [{(TASKS, 0): 1}]

    def test_a_failed_commit_is_repeated_and_the_worker_goes_on(
        self,
        make_pool: Callable[..., KafkaWorkerPool],
        processor: ThresholdProcessor,
        image: str,
    ) -> None:
        consumer = FakeConsumerClient([_message(image), _message(image, 1)])
        consumer.refuse_commits = True
        pool = make_pool(processor, event_producer(FakeProducerClient()), commit_batch_size=1, commit_interval_sec=0.05)
        _start(pool, consumer)
        _wait_for(lambda: processor.runs == 2)
        pool.raise_if_worker_died()

        consumer.refuse_commits = False
        _wait_for(lambda: consumer.commits != [])
        pool.stop()

        assert consumer.commits == [{(TASKS, 0): 2}]

    def test_events_that_are_not_new_tasks_are_committed_too(
        self, make_pool: Callable[..., KafkaWorkerPool], processor: ThresholdProcessor
    ) -> None:
        other = EventEnvelope.create(EventType.TASK_COMPLETED, "inbox", {"task_id": "t-0"})
        consumer = FakeConsumerClient([FakeMessage(other.to_json().encode(), topic=TASKS, offset=8)])
        pool = make_pool(processor, event_producer(FakeProducerClient()), commit_batch_size=1)
        _start(pool, consumer)
        _wait_for(lambda: consumer.commits != [])
        pool.stop()

        assert consumer.commits == [{(TASKS, 0): 9}]
        assert processor.runs == 0


def test_two_directories_run_one_processor_with_their_own_settings(
    make_pool: Callable[..., KafkaWorkerPool], image: str
) -> None:
    kafka = FakeProducerClient()
    pool = make_pool(ThresholdProcessor(), event_producer(kafka), commit_batch_size=2)
    pool._directories = dict.fromkeys(("strict", "loose"), Path(image).parent)
    pool._dispatcher = Dispatcher(
        {
            "strict": DispatchPlan(processor=ThresholdProcessor(), settings={"threshold": 0.9}),
            "loose": DispatchPlan(processor=ThresholdProcessor(), settings={"threshold": 0.1}),
        },
    )
    events = [task_created(key, image, directory_key=key) for key in ("strict", "loose")]
    consumer = FakeConsumerClient(
        [FakeMessage(e.to_json().encode(), topic=TASKS, offset=i) for i, e in enumerate(events)],
    )

    _start(pool, consumer)
    _wait_for(lambda: consumer.commits != [])
    pool.stop()

    payloads = [event["payload"] for topic, event in kafka.delivered if topic == "tapline.metrics"]
    measured = {p["task_id"]: p["value"] for p in payloads if p["metric_name"] == "threshold"}
    assert measured == {"strict": 0.9, "loose": 0.1}


@pytest.mark.parametrize("path_exists", [True, False])
def test_the_events_of_a_task_have_the_key_of_the_task(
    make_pool: Callable[..., KafkaWorkerPool], processor: ThresholdProcessor, image: str, path_exists: bool
) -> None:
    """Whoever reads the topic finds the life of a task in one partition, in its order."""
    kafka = FakeProducerClient()
    content = hashlib.sha256(b"image").hexdigest()
    event = task_created("t-0", image if path_exists else f"{image}.gone", file_hash=content)
    consumer = FakeConsumerClient([FakeMessage(event.to_json().encode(), topic=TASKS)])
    pool = make_pool(processor, event_producer(kafka), commit_batch_size=1)

    _start(pool, consumer)
    _wait_for(lambda: consumer.commits != [])

    keys = {e["event_type"]: kafka.keys[e["event_id"]] for topic, e in kafka.delivered if topic == TASKS}
    end = "TASK_COMPLETED" if path_exists else "TASK_FAILED"
    assert keys == {"TASK_STARTED": content.encode(), end: content.encode()}


class TestOnlyFilesOfTheFolder:
    """AC-TASK-3.2: anybody who can write to the topic can ask for any path. Only published files are read."""

    @pytest.fixture
    def outcome(
        self, make_pool: Callable[..., KafkaWorkerPool], processor: ThresholdProcessor
    ) -> Callable[[EventEnvelope], dict[str, Any]]:
        def run(event: EventEnvelope) -> dict[str, Any]:
            kafka = FakeProducerClient()
            consumer = FakeConsumerClient([FakeMessage(event.to_json().encode(), topic=TASKS)])
            _start(make_pool(processor, event_producer(kafka), commit_batch_size=1), consumer)
            _wait_for(lambda: consumer.commits != [])
            last = [e for topic, e in kafka.delivered if topic == TASKS][-1]
            return {"type": last["event_type"], **last["payload"]}

        return run

    @pytest.fixture
    def secret(self, tmp_path_factory: pytest.TempPathFactory) -> Path:
        path = tmp_path_factory.mktemp("elsewhere") / "secret.png"
        path.write_bytes(b"secret")
        return path

    @pytest.mark.parametrize("way", ["direct", "dots", "link to the file", "link to its folder"])
    def test_a_path_that_leads_out_of_the_folder_fails_the_task(
        self,
        outcome: Callable[[EventEnvelope], dict[str, Any]],
        processor: ThresholdProcessor,
        tmp_path: Path,
        secret: Path,
        way: str,
    ) -> None:
        (tmp_path / "file.png").symlink_to(secret)
        (tmp_path / "folder").symlink_to(secret.parent)
        path = {
            "direct": secret,
            "dots": tmp_path / ".." / ".." / secret.relative_to(tmp_path.parent.parent),
            "link to the file": tmp_path / "file.png",
            "link to its folder": tmp_path / "folder" / secret.name,
        }[way]
        assert path.read_bytes() == b"secret"

        end = outcome(task_created("t", str(path)))

        assert (end["type"], end["error_type"]) == ("TASK_FAILED", "OutsideFolderError")
        assert processor.runs == 0

    def test_whether_a_file_outside_exists_is_not_told(
        self, outcome: Callable[[EventEnvelope], dict[str, Any]], secret: Path
    ) -> None:
        end = outcome(task_created("t", f"{secret}.missing"))

        assert end["error_type"] == "OutsideFolderError"

    def test_a_folder_that_is_a_link_itself_is_fine(
        self, outcome: Callable[[EventEnvelope], dict[str, Any]], tmp_path: Path, image: str
    ) -> None:
        """Such as input on a larger disk."""
        link = tmp_path / "same"
        link.symlink_to(tmp_path)

        assert outcome(task_created("t", str(link / Path(image).name)))["type"] == "TASK_COMPLETED"

    def test_content_that_changed_since_it_was_published_fails_the_task(
        self, outcome: Callable[[EventEnvelope], dict[str, Any]], processor: ThresholdProcessor, image: str
    ) -> None:
        event = task_created("t", image, file_hash=hashlib.sha256(b"image").hexdigest())
        Path(image).write_bytes(b"other")

        end = outcome(event)

        assert (end["type"], end["error_type"]) == ("TASK_FAILED", "FileChangedError")
        assert processor.runs == 0

    @pytest.mark.parametrize("file_hash", [hashlib.sha256(b"image").hexdigest(), None])
    def test_a_file_as_published_is_processed_and_so_is_an_older_message_without_a_hash(
        self, outcome: Callable[[EventEnvelope], dict[str, Any]], image: str, file_hash: str | None
    ) -> None:
        assert outcome(task_created("t", image, file_hash=file_hash))["type"] == "TASK_COMPLETED"


class TestLongTasks:
    """AC-TASK-1.6: a task that runs longer than Kafka waits for a poll runs once."""

    def test_with_two_workers_and_a_real_consumer_group(
        self, make_pool: Callable[..., KafkaWorkerPool], processor: ThresholdProcessor, image: str
    ) -> None:
        cluster = MockCluster()
        config = replace(
            cluster.config,
            consumer_max_poll_interval_ms=4000,  # The mock cluster needs three seconds until a group works.
            consumer_session_timeout_ms=4000,
            consumer_heartbeat_interval_ms=500,
        )
        cluster.put(TASKS, task_created("t-long", image))
        processor.may_finish.clear()
        pool = make_pool(processor, event_producer(FakeProducerClient()), config, max_workers=2, commit_batch_size=1)
        pool.start()
        assert processor.running.wait(20)

        time.sleep(7)  # longer than Kafka waits
        cluster.put(TASKS, task_created("t-next", image))
        processor.may_finish.set()
        _wait_for(lambda: cluster.committed(TASKS) == {0: 2})

        pool.raise_if_worker_died()
        assert processor.runs == 2

    def test_nothing_is_committed_for_a_task_that_still_runs(
        self, make_pool: Callable[..., KafkaWorkerPool], processor: ThresholdProcessor, image: str
    ) -> None:
        processor.may_finish.clear()
        consumer = FakeConsumerClient([_message(image), _message(image, 1)])
        pool = make_pool(processor, event_producer(FakeProducerClient()), IMPATIENT, commit_interval_sec=0)
        _start(pool, consumer)
        assert processor.running.wait(10)
        _wait_for(lambda: consumer.paused == {0, 1, 2, 3})
        time.sleep(0.2)
        assert consumer.commits == []

        processor.may_finish.set()
        _wait_for(lambda: consumer.commits != [] and consumer.commits[-1] == {(TASKS, 0): 2})
        assert processor.runs == 2

    def test_what_was_done_before_is_committed_while_a_long_task_runs(
        self, make_pool: Callable[..., KafkaWorkerPool], image: str
    ) -> None:
        class OnlyTheSecondIsLong(ThresholdProcessor):
            def run(self, image_bytes: bytes, settings: Mapping[str, Any]) -> ProcessorResult:
                if self.runs == 1:
                    self.may_finish.clear()
                return super().run(image_bytes, settings)

        processor = OnlyTheSecondIsLong()
        consumer = FakeConsumerClient([_message(image), _message(image, 1)])
        pool = make_pool(
            processor,
            event_producer(FakeProducerClient()),
            IMPATIENT,
            commit_batch_size=100,
            commit_interval_sec=0.1,
        )
        _start(pool, consumer)
        _wait_for(lambda: processor.runs == 2)

        _wait_for(lambda: consumer.commits == [{(TASKS, 0): 1}])
        processor.may_finish.set()

    def test_a_task_whose_partition_moves_to_another_worker_is_not_run_again(
        self, make_pool: Callable[..., KafkaWorkerPool], processor: ThresholdProcessor, image: str
    ) -> None:
        """Partitions move when a worker joins, also at every start."""
        message = _message(image)
        processor.may_finish.clear()
        first = FakeConsumerClient([message, lambda: first.revoke(0)])

        def when_the_first_has_lost_it() -> FakeMessage:
            _wait_for(lambda: 0 not in first.assigned)
            return message

        second = FakeConsumerClient([when_the_first_has_lost_it])
        second.assigned = {0}
        pool = make_pool(processor, event_producer(FakeProducerClient()), IMPATIENT, max_workers=2, commit_batch_size=1)
        clients = iter([first, second])
        with patch("src.streaming.consumer.Consumer", side_effect=lambda _config: next(clients)):
            pool.start(wait_for_ready=False)

        _wait_for(lambda: second.paused == {0})  # The second worker waits for the task of the first.
        assert second.commits == []
        processor.may_finish.set()
        _wait_for(lambda: second.commits != [])

        assert processor.runs == 1
        assert first.commits == []
        assert second.commits == [{(TASKS, 0): 1}]

    def test_a_partition_that_comes_back_does_not_repeat_the_task(
        self, make_pool: Callable[..., KafkaWorkerPool], processor: ThresholdProcessor, image: str
    ) -> None:
        message = _message(image)
        processor.may_finish.clear()
        consumer = FakeConsumerClient(
            [message, lambda: consumer.revoke(0), lambda: consumer.gain(0), lambda: message, processor.may_finish.set]
        )
        pool = make_pool(processor, event_producer(FakeProducerClient()), IMPATIENT, commit_batch_size=1)
        _start(pool, consumer)
        _wait_for(lambda: consumer.commits != [])

        assert processor.runs == 1
        assert consumer.commits == [{(TASKS, 0): 1}]

    def test_the_events_of_a_task_keep_the_correlation_id_of_its_message(
        self, make_pool: Callable[..., KafkaWorkerPool], image: str
    ) -> None:
        seen = []

        class Asks(ThresholdProcessor):
            def run(self, image_bytes: bytes, settings: Mapping[str, Any]) -> ProcessorResult:
                seen.append(get_correlation_id())
                return super().run(image_bytes, settings)

        message = _message(image)
        message.headers = lambda: [("x-correlation-id", b"from-the-message")]  # type: ignore[method-assign]
        consumer = FakeConsumerClient([message])
        pool = make_pool(Asks(), event_producer(FakeProducerClient()), commit_batch_size=1)
        _start(pool, consumer)
        _wait_for(lambda: consumer.commits != [])

        assert seen == ["from-the-message"]
