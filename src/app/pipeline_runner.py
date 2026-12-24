"""Unified pipeline runner that spawns all components.

Starts:
1. Main pipeline (ingest + workers)
2. Python-based metric aggregation (writes to MinIO directly)
3. Aggregate sink (consumes Flink output if available, also runs metric values collector)

Usage:
    pixi run pipeline

Ends with 0 when it was asked to stop. When the main pipeline ends by itself, the runner stops the rest, shows the last
output of the pipeline and ends with an error, so that a supervisor starts it again.
"""

from __future__ import annotations

import atexit
import os
import signal
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path
from typing import TYPE_CHECKING

from dotenv import load_dotenv

from src.observability.config import load_observability_config
from src.utils.logging import configure_logging, get_logger

if TYPE_CHECKING:
    from collections.abc import Callable

logger = get_logger("pipeline.runner")

# Time for the children to end after SIGTERM. Each one gives up by itself before that (`src/app/signals.py`).
_STOP_GRACE_SEC = 35

_READER_PREFIX = "output-"

# Lines shown again after a crash. A traceback fits.
_LAST_LINES = 40

# Track child processes for cleanup
_child_processes: list[subprocess.Popen] = []


class Restarts:
    """Decides when a process that ended is started again: at once, then after pauses that double, up to a minute."""

    _LONGEST_SEC = 60.0

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._started = clock()
        self._at: float | None = None  # when to start it, while it does not run
        self._next_pause = 0.0

    def is_due(self) -> bool:
        """Say whether to start the process now. Ask only while it does not run."""
        now = self._clock()
        if self._at is None:
            if now - self._started > self._LONGEST_SEC:
                self._next_pause = 0.0
            self._at = now + self._next_pause
            self._next_pause = min(self._LONGEST_SEC, max(1.0, self._next_pause * 2))
        if now < self._at:
            return False
        self._started, self._at = now, None
        return True


def cleanup_children() -> None:
    """Terminate all child processes, all at the same time."""
    running = [proc for proc in _child_processes if proc.poll() is None]
    for proc in running:
        logger.info("Terminating child process %d", proc.pid)
        proc.terminate()

    deadline = time.monotonic() + _STOP_GRACE_SEC
    for proc in running:
        try:
            proc.wait(timeout=max(0.0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            logger.warning("Force killing process %d", proc.pid)
            proc.kill()

    # The last lines often say why something stopped
    for thread in threading.enumerate():
        if thread.name.startswith(_READER_PREFIX):
            thread.join(timeout=1.0)


def start_process(name: str, cmd: list[str], last_lines: deque[str] | None = None) -> subprocess.Popen:
    """Start a subprocess and track it.

    Args:
        name: Human-readable name for logging
        cmd: Command to execute
        last_lines: Receives a copy of what the process prints

    Returns:
        Started process

    """
    logger.info("Starting %s: %s", name, " ".join(cmd))
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
        bufsize=1,
    )
    _child_processes.append(proc)
    # In a thread, so that a child never blocks on a full pipe, whatever this process waits for
    threading.Thread(
        target=forward_output, args=(proc, name, last_lines), name=f"{_READER_PREFIX}{name}", daemon=True
    ).start()
    logger.info("%s started with PID %d", name, proc.pid)
    return proc


def forward_output(proc: subprocess.Popen, prefix: str, last_lines: deque[str] | None = None) -> None:
    """Copy what a process prints to stderr until it ends."""
    if proc.stdout is None:
        return
    for line in proc.stdout:
        # Use sys.stderr.write for subprocess output forwarding
        sys.stderr.write(f"[{prefix}] {line.rstrip()}\n")
        if last_lines is not None:
            last_lines.append(line.rstrip())


def report_end(returncode: int, last_lines: deque[str]) -> int:
    """Say how the main pipeline ended without being asked, and return the exit code for the runner. It is never 0."""
    how = f"signal {-returncode}" if returncode < 0 else f"exit code {returncode}"
    logger.error("The main pipeline ended by itself, with %s. Its last output:", how)
    for line in last_lines.copy():  # Its reader may still be at work
        sys.stderr.write(f"  {line}\n")
    # As a shell reports a signal
    return 128 - returncode if returncode < 0 else returncode or 1


def main() -> int:
    """Run all processes until asked to stop, and return the exit code."""
    load_dotenv()

    # Configure logging
    obs_config = load_observability_config(Path("src/config/observability.toml"))
    configure_logging(obs_config)

    logger.info("=" * 60)
    logger.info("Tapline Pipeline Runner")
    logger.info("=" * 60)

    # Register cleanup
    atexit.register(cleanup_children)

    # Handle signals
    def signal_handler(signum: int, _frame: object) -> None:
        logger.info("Received signal %d, shutting down...", signum)
        cleanup_children()
        sys.exit(0)

    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    # Get pixi executable path (use same Python environment)
    python_exe = sys.executable

    # Check if user wants to use Flink SQL (default: use Python aggregation)
    use_flink_sql = os.environ.get("TAPLINE_USE_FLINK_SQL", "").lower() == "true"

    # Step 1: Start aggregation
    if use_flink_sql:
        logger.info("Step 1: Starting Flink SQL aggregation...")
        from src.flink.submit import FlinkJobError, ensure_aggregation_job_running

        try:
            use_flink_sql = ensure_aggregation_job_running()
        except FlinkJobError as error:
            logger.error("Stopped, because metrics could be missing or counted twice: %s", error)  # noqa: TRY400  says what to do
            raise SystemExit(1) from error
        if use_flink_sql:
            logger.info("Flink aggregation job is running")
        else:
            logger.warning("Flink job not running - falling back to Python aggregation")
            # The aggregate sink reads this too. It must not wait for a job that does not run.
            os.environ["TAPLINE_USE_FLINK_SQL"] = "false"

    if not use_flink_sql:
        logger.info("Step 1: Starting Python-based metric aggregation...")
        agg_proc = start_process(
            "python-aggregation",
            [python_exe, "-m", "src.app.flink_aggregation"],
        )

    # Step 2: Start aggregate sink (also runs metric values collector)
    logger.info("Step 2: Starting aggregate sink + metric values collector...")
    sink_proc = start_process(
        "aggregate-sink",
        [python_exe, "-m", "src.app.aggregate_sink"],
    )

    # Give processes a moment to start
    time.sleep(1)

    # Step 3: Start main pipeline
    logger.info("Step 3: Starting main pipeline...")
    last_lines: deque[str] = deque(maxlen=_LAST_LINES)
    main_proc = start_process(
        "main-pipeline",
        [python_exe, "-m", "src.app.main"],
        last_lines,
    )

    logger.info("=" * 60)
    logger.info("All components started!")
    logger.info("  - Main pipeline: PID %d", main_proc.pid)
    if not use_flink_sql:
        logger.info("  - Python aggregation: PID %d", agg_proc.pid)
    else:
        logger.info("  - Flink SQL job: running in cluster")
    logger.info("  - Aggregate sink: PID %d", sink_proc.pid)
    logger.info("")
    logger.info("Dashboard: pixi run dashboard")
    logger.info("Press Ctrl+C to stop all components")
    logger.info("=" * 60)

    # Monitor processes
    agg_restarts, sink_restarts = Restarts(), Restarts()
    crashed = False
    try:
        while True:
            # Check if main pipeline is still running
            if main_proc.poll() is not None:
                logger.error("Main pipeline exited with code %d, stopping the rest", main_proc.returncode)
                crashed = True
                break

            # Check if aggregation is still running (Python mode)
            if not use_flink_sql and agg_proc.poll() is not None and agg_restarts.is_due():
                logger.warning("Python aggregation exited with code %d, restarting...", agg_proc.returncode)
                _child_processes.remove(agg_proc)
                agg_proc = start_process(
                    "python-aggregation",
                    [python_exe, "-m", "src.app.flink_aggregation"],
                )

            # Check if sink is still running
            if sink_proc.poll() is not None and sink_restarts.is_due():
                logger.warning("Aggregate sink exited with code %d, restarting...", sink_proc.returncode)
                _child_processes.remove(sink_proc)
                sink_proc = start_process(
                    "aggregate-sink",
                    [python_exe, "-m", "src.app.aggregate_sink"],
                )

            time.sleep(0.5)

    except KeyboardInterrupt:
        logger.info("Keyboard interrupt received")

    finally:
        cleanup_children()
        logger.info("Pipeline runner stopped.")

    # Last, so that what the others print while they stop does not hide it
    return report_end(main_proc.returncode, last_lines) if crashed else 0


if __name__ == "__main__":
    sys.exit(main())
