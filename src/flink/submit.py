"""Starts the Flink SQL job that aggregates the metrics, and makes sure that it runs.

Either the job runs, or it does not and nothing of it is left. Then the Python aggregation can take over completely.
"""

from __future__ import annotations

import os
import re
import subprocess
import time
from pathlib import Path
from typing import Any

import requests

from src.flink.config import load_flink_config
from src.flink.kafka_options import JOB_NAME, FlinkSettingsError, aggregation_sql
from src.streaming.config import load_kafka_config
from src.utils.logging import get_logger

logger = get_logger("pipeline.flink.submit")

DEFAULT_FLINK_URL = "http://localhost:8081"

_KAFKA = Path("src/config/kafka.toml")
_FLINK = Path("src/config/flink.toml")

_CONTAINER = "flink-jobmanager"
_ENDED = {"FINISHED", "FAILED", "CANCELED", "SUSPENDED"}
_REST_TIMEOUT_SEC = 5
_CLIENT_SEC = 60  # for the SQL client to submit the job
_DOCKER_SEC = 30  # more than that for docker to answer
_LOOK_AGAIN_SEC = 2.0
_APPEAR_SEC = 10  # Flink can answer with a list of jobs that is a few seconds old.
_START_SEC = 90  # for the job to run
_STEADY_LOOKS = 5  # A job that cannot reach Kafka runs for a moment before it fails.
_CANCEL_SEC = 30

# The statements can contain passwords. They come over standard input, because everybody on the machine can see
# arguments, and are in a file only their owner can read for as long as the client runs. The client is stopped in the
# container: stopping docker would let it go on, and submit the job later.
_RUN_CLIENT = """
umask 077
file=$(mktemp) || exit 1
trap 'rm -f "$file"' EXIT
trap 'exit 1' HUP INT TERM
cat > "$file" || exit 1
timeout -k 5 "$1" "${FLINK_HOME:-/opt/flink}/bin/sql-client.sh" -f "$file"
"""


class FlinkJobError(RuntimeError):
    """Nobody can say whether the job runs. Starting another aggregation could count everything twice."""


def ensure_aggregation_job_running(flink_url: str | None = None) -> bool:
    """Start the job unless it runs already.

    Returns:
        True when it runs, False when it does not and will not

    Raises:
        FlinkJobError: When that cannot be told

    """
    url = flink_url or os.environ.get("FLINK_REST_URL") or DEFAULT_FLINK_URL
    try:
        is_there = _find(url) is not None
    except requests.exceptions.RequestException as error:
        logger.warning("Flink does not answer at %s: %s", url, error)
        return False

    if is_there:
        logger.info("The Flink job %s is there already. It keeps the settings it was submitted with", JOB_NAME)
    else:
        try:
            sql = aggregation_sql(load_kafka_config(_KAFKA), load_flink_config(_FLINK))
        except FlinkSettingsError as error:
            logger.error("The Flink job was not submitted: %s", error)  # noqa: TRY400  the message says what to fix
            return False
        logger.info("Submitting the Flink job %s", JOB_NAME)
        if not _submit(sql):
            return False

    if _stays_up(url):
        logger.info("The Flink job %s runs", JOB_NAME)
        return True
    logger.error("The Flink job %s does not run. The log of Flink says why", JOB_NAME)
    _cancel(url)
    return False


def _find(url: str) -> dict[str, Any] | None:
    """Return the aggregation job when there is one that has not ended. Other jobs of the cluster do not count."""
    response = requests.get(f"{url}/jobs/overview", timeout=_REST_TIMEOUT_SEC)
    response.raise_for_status()
    jobs: list[dict[str, Any]] = response.json().get("jobs", [])
    return next((job for job in jobs if job.get("name") == JOB_NAME and job.get("state") not in _ENDED), None)


def _submit(sql: str) -> bool:
    """Run the statements in the SQL client of the cluster. False means that they never got there.

    What the client says about success is not used: it can end without an error although nothing was submitted.
    """
    command = ["docker", "exec", "-i", _CONTAINER, "sh", "-c", _RUN_CLIENT, "sh", str(_CLIENT_SEC)]
    try:
        done = subprocess.run(
            command, input=sql, check=False, capture_output=True, text=True, timeout=_CLIENT_SEC + _DOCKER_SEC
        )
    except FileNotFoundError:
        logger.error("The Flink job was not submitted: there is no docker here")  # noqa: TRY400  as above
        return False
    except subprocess.TimeoutExpired:
        msg = "docker did not answer while the Flink job was submitted, so it may start later"
        raise FlinkJobError(msg) from None  # The original error holds what the client said.
    if done.returncode != 0:
        logger.error(
            "The Flink SQL client ended with code %d: %s", done.returncode, _reason(done.stdout + done.stderr, sql)
        )
    return True


def _reason(output: str, sql: str) -> str:
    """Return what the client said about an error.

    It repeats the statements, also parts of them. When they contain a secret, only the kinds of errors are safe to log.
    """
    if re.search(r"sasl\.jaas\.config|ssl\.keystore\.key|ssl\.key\.password", sql):
        kinds = dict.fromkeys(re.findall(r"\b(?:\w+\.)+\w+(?:Exception|Error)\b", output))
        return f"{', '.join(kinds) or 'no reason given'} (shortened, because it could contain a password)"
    lines = [line.strip() for line in output.splitlines() if "ERROR" in line or "Exception" in line or "Error" in line]
    return " | ".join(lines)[:500] or "no reason given"


def _stays_up(url: str) -> bool:
    """Wait until the job runs with all of its tasks, and look several times whether it still does."""
    begin = time.monotonic()
    steady = 0
    error: Exception | None = None
    while time.monotonic() - begin < _START_SEC:
        try:
            job = _find(url)
        except requests.exceptions.RequestException as failure:
            error, steady = failure, 0
        else:
            error = None
            if job is None and time.monotonic() - begin >= min(_APPEAR_SEC, _START_SEC / 2):
                return False
            steady = steady + 1 if job and _is_up(job) else 0
            if steady >= _STEADY_LOOKS:
                return True
        time.sleep(_LOOK_AGAIN_SEC)
    if error:
        msg = f"Flink does not say whether the job {JOB_NAME} runs: {error}"
        raise FlinkJobError(msg)
    return False


def _is_up(job: dict[str, Any]) -> bool:
    tasks = job.get("tasks", {})
    total = tasks.get("total")
    return bool(total and job.get("state") == "RUNNING" and tasks.get("running") == total)


def _cancel(url: str) -> None:
    """End a job that does not work. It could recover later, and go on beside the aggregation that replaced it."""
    until = time.monotonic() + _CANCEL_SEC
    reason: object = "it is still there"
    while time.monotonic() < until:
        try:
            job = _find(url)
            if job is None:
                return
            requests.patch(f"{url}/jobs/{job['jid']}", params={"mode": "cancel"}, timeout=_REST_TIMEOUT_SEC)
        except requests.exceptions.RequestException as error:
            reason = error
        time.sleep(_LOOK_AGAIN_SEC)
    msg = f"The Flink job {JOB_NAME} does not work and could not be cancelled: {reason}. Cancel it in Flink"
    raise FlinkJobError(msg)
