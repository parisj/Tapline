from __future__ import annotations

import logging
import os
import signal
import threading
from typing import TYPE_CHECKING

from src.utils.logging import get_logger

if TYPE_CHECKING:
    from types import FrameType

logger = get_logger("pipeline.app.signals")

# Longest time between the request to stop and the end of the process. The pipeline runner kills after 35 seconds.
STOP_TIMEOUT_SEC = 28.0


def limit_stop_time() -> None:
    """End the process with an error if it is still there after STOP_TIMEOUT_SEC.

    Some waits cannot be cut short from outside: a write to a storage server that stays silent, a processor in the
    middle of a computation. Whatever they were doing is not committed, so it is repeated after the next start.
    """
    timer = threading.Timer(STOP_TIMEOUT_SEC, _give_up)
    timer.name = "stop-time-limit"
    timer.daemon = True
    timer.start()


def _give_up() -> None:
    logger.error("Not stopped after %.0f seconds, giving up; uncommitted work is repeated", STOP_TIMEOUT_SEC)
    logging.shutdown()
    os._exit(1)  # sys.exit() would only end this thread, and a normal exit waits for the threads that hang


def install_signal_handlers(stop_event: threading.Event) -> None:
    """Set stop_event on SIGINT/SIGTERM, and make sure that the process ends soon after."""

    def _handler(signum: int, _frame: FrameType | None) -> None:
        logger.info("Received signal %d, stopping...", signum)
        if not stop_event.is_set():
            limit_stop_time()
        stop_event.set()

    signal.signal(signal.SIGINT, _handler)
    signal.signal(signal.SIGTERM, _handler)
