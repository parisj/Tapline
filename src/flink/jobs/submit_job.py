"""Submits the aggregation job to the Flink cluster, unless it runs already.

The job is SQL, so the containers of Flink need no Python. It takes the address of Kafka, the topics, the security
settings and the length of a window from the configuration.

Usage:
    pixi run run-flink-job
"""

from __future__ import annotations

import sys

from dotenv import load_dotenv

from src.flink.submit import FlinkJobError, ensure_aggregation_job_running
from src.utils.logging import get_logger

logger = get_logger("pipeline.flink.submit_job")


def main() -> None:
    """Submit the job, and end with an error unless it runs."""
    load_dotenv()
    try:
        is_running = ensure_aggregation_job_running()
    except FlinkJobError as error:
        logger.error("%s", error)  # noqa: TRY400  the message says what to do
        is_running = False
    if not is_running:
        sys.exit(1)


if __name__ == "__main__":
    main()
