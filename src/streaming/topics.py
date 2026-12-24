"""Creates the topics with the configured partitions, before the broker creates them with its own default."""

from __future__ import annotations

from typing import TYPE_CHECKING

from confluent_kafka import KafkaError, KafkaException
from confluent_kafka.admin import AdminClient, NewTopic

from src.streaming.config import build_security_config
from src.utils.logging import get_logger

if TYPE_CHECKING:
    from src.streaming.config import KafkaConfig

logger = get_logger(__name__)

_TIMEOUT_SEC = 10.0


def create_missing_topics(config: KafkaConfig, workers: int) -> None:
    """Create the topics that do not exist. Those that do are not changed.

    A topic that cannot be created is logged: someone else may have to create it.

    Raises:
        KafkaException: Kafka does not answer

    """
    admin = AdminClient(
        {
            "bootstrap.servers": config.bootstrap_servers,
            "client.id": f"{config.client_id}-admin",
            **build_security_config(config),
        }
    )
    wanted = {
        config.topic_jobs: config.jobs_partitions,
        config.topic_results: config.results_partitions,
        config.topic_metrics: config.metrics_partitions,
        config.topic_audit_log: config.audit_log_partitions,
        config.topic_aggregates: config.aggregates_partitions,
    }
    existing = {name: len(topic.partitions) for name, topic in admin.list_topics(timeout=_TIMEOUT_SEC).topics.items()}
    missing = [NewTopic(name, partitions) for name, partitions in wanted.items() if name not in existing]
    if missing:
        for name, future in admin.create_topics(missing, request_timeout=_TIMEOUT_SEC).items():
            try:
                future.result()
            except KafkaException as error:
                if error.args[0].code() != KafkaError.TOPIC_ALREADY_EXISTS:  # type: ignore[attr-defined]
                    logger.error(  # noqa: TRY400  the message says it all
                        "The topic %s could not be created with %d partitions: %s", name, wanted[name], error
                    )
                continue
            logger.info("Created the topic %s with %d partitions", name, wanted[name])

    partitions = existing.get(config.topic_jobs, config.jobs_partitions)
    if partitions < workers:
        logger.warning(
            "The topic %s has %d partitions for %d workers, so %d workers have nothing to do. Add partitions with the "
            "tools of Kafka, or lower max_workers",
            config.topic_jobs,
            partitions,
            workers,
            workers - partitions,
        )
