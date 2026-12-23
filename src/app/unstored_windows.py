"""Closed windows that wait to be stored.

Storage can be away for a while. A closed window stays here until all of it is stored, and the Kafka offsets of its
measurements are committed only after that. Nothing is dropped: when too much waits, the consumer stops reading and the
measurements stay in Kafka.
"""

from __future__ import annotations

import time
from collections import deque
from typing import TYPE_CHECKING, Generic, Protocol, TypeVar

from src.utils.logging import get_logger

if TYPE_CHECKING:
    from collections.abc import Callable

logger = get_logger("pipeline.app.unstored_windows")

# While a window waits for storage, consumers stop reading when they hold this many measurements. One number takes
# about 32 bytes; 100,000 of them last more than 25 minutes at 60 measurements per second.
MAX_BUFFERED_MEASUREMENTS = 100_000

# One attempt starts no new write after this time, so that the consumer polls Kafka again long before
# max.poll.interval.ms (5 minutes). This does not bound the write that is running: one that hangs takes up to three
# minutes (3 attempts of 2 x read_timeout). A stopping process does not wait for it, see `src/app/signals.py`.
STORE_BUDGET_SEC = 20.0

# Pause after an attempt that did not store everything
RETRY_INTERVAL_SEC = 5.0

K = TypeVar("K")
V = TypeVar("V")


class MeasurementWindow(Protocol):
    """What the queue needs to know about a window."""

    @property
    def measurement_count(self) -> int: ...


W = TypeVar("W", bound=MeasurementWindow)


class UnstoredWindows(Generic[W]):
    """Queue of closed windows, oldest first."""

    def __init__(self, store: Callable[[W, float], bool]) -> None:
        """Create an empty queue.

        Args:
            store: Stores what it can of a window until the given `time.monotonic()` deadline and removes it from the
                window. Returns True when nothing is left.

        """
        self._store = store
        self._waiting: deque[tuple[W, int]] = deque()
        self._measurements = 0
        self._next_attempt = 0.0

    def __len__(self) -> int:
        return len(self._waiting)

    def is_full(self, open_measurements: int) -> bool:
        """Tell whether storage fails and no more measurements may be taken in.

        Args:
            open_measurements: Number of measurements in the window that is still open

        """
        return bool(self._waiting) and self._measurements + open_measurements >= MAX_BUFFERED_MEASUREMENTS

    def append(self, window: W) -> None:
        """Add a window that takes no more measurements."""
        self._waiting.append((window, window.measurement_count))
        self._measurements += window.measurement_count

    def store_waiting(self, *, force: bool = False) -> list[W]:
        """Store the waiting windows, oldest first, and return those that are now stored completely.

        Does nothing for RETRY_INTERVAL_SEC after an attempt that left something behind, unless forced.
        """
        if not force and time.monotonic() < self._next_attempt:
            return []

        stored: list[W] = []
        deadline = time.monotonic() + STORE_BUDGET_SEC
        while self._waiting:
            window, size = self._waiting[0]
            if not self._store(window, deadline):
                self._next_attempt = time.monotonic() + RETRY_INTERVAL_SEC
                logger.warning(
                    "%d windows with %d measurements wait for storage",
                    len(self._waiting),
                    self._measurements,
                )
                break
            self._waiting.popleft()
            self._measurements -= size
            stored.append(window)
        return stored

    def clear(self) -> None:
        """Forget the waiting windows, because Kafka will deliver their measurements again."""
        self._waiting.clear()
        self._measurements = 0


def store_groups(groups: dict[K, V], store_one: Callable[[K, V], None], deadline: float) -> int:
    """Store the groups of a window one by one and remove each stored one from `groups`.

    Stops at the first failure or at the `time.monotonic()` deadline. The groups that remain are the ones to store
    later, so none is written twice.

    Returns:
        Number of groups stored

    """
    stored = 0
    for key in list(groups):
        if time.monotonic() >= deadline:
            break
        try:
            store_one(key, groups[key])
        except Exception as e:
            # Whatever went wrong, the group must stay for the next attempt.
            logger.warning("Failed to store %s: %s", key, e)
            break
        del groups[key]
        stored += 1
    return stored
