"""Windows by the time a measurement was taken, whenever it is read.

After an outage a backlog spreads over the minutes it was measured in, and several windows are open at the same time.
A window is stored once its end and the allowed lateness have passed on the clock. What arrives after that opens the
window again and becomes another document of it; readers add the documents of a window up.
"""

from __future__ import annotations

import heapq
import math
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Generic, TypeVar

from src.app import unstored_windows
from src.app.stored_offsets import Partition, Progress, StoredOffsets
from src.app.unstored_windows import UnstoredWindows
from src.utils.logging import get_logger

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

    from src.streaming.consumer import MessagePosition

logger = get_logger("pipeline.app.event_windows")

# A window whose time is over when it is opened belongs to a backlog. It collects for this long, so that a backlog
# becomes one document per window and not one per measurement.
COLLECT_SEC = 10.0

# Clocks of different machines differ a little. A time further ahead than this is wrong. It would keep a window open,
# and with it the offsets of everything read since.
MAX_AHEAD_SEC = 60.0

W = TypeVar("W")


def utc_now() -> datetime:
    """Return the current time."""
    return datetime.now(UTC)


def window_boundaries(timestamp: datetime, window_size_sec: int) -> tuple[datetime, datetime]:
    """Calculate the start and the end of the window that contains a time."""
    start = math.floor(timestamp.timestamp()) // window_size_sec * window_size_sec
    return datetime.fromtimestamp(start, tz=UTC), datetime.fromtimestamp(start + window_size_sec, tz=UTC)


class EventWindows(Generic[W]):
    """The windows of one consumer: open ones, closed ones that wait for storage, and the offsets of both."""

    def __init__(
        self,
        window_size_sec: int,
        allowed_lateness_sec: float,
        create: Callable[[datetime, datetime], W],
        store: Callable[[W, float], bool],
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        """Start without windows.

        Args:
            window_size_sec: Length of a window
            allowed_lateness_sec: How long after its end a window waits for late measurements
            create: Makes an empty window from its start and end
            store: See `UnstoredWindows`. It calls `release` for the measurements it has stored.
            clock: Current time

        """
        self._size = window_size_sec
        self._lateness = timedelta(seconds=allowed_lateness_sec)
        self._create = create
        self._clock = clock
        self._open: dict[datetime, W] = {}
        self._due: list[tuple[datetime, datetime]] = []  # heap of (time to store, start), one entry per open window
        self._unstored = UnstoredWindows(store)
        self._offsets = StoredOffsets()
        self._without_time = 0

    def time_of(self, stamp: object) -> datetime:
        """Return when a measurement was taken, from the time in its event.

        A time that is missing, unreadable or more than MAX_AHEAD_SEC ahead of the clock cannot be right. Such a
        measurement counts when it is read.
        """
        now = self._clock()
        try:
            time = stamp if isinstance(stamp, datetime) else datetime.fromisoformat(stamp)  # type: ignore[arg-type]
            time = time.replace(tzinfo=UTC) if time.tzinfo is None else time.astimezone(UTC)
            window_boundaries(time, self._size)
            if time <= now + timedelta(seconds=MAX_AHEAD_SEC):
                return time
        except (TypeError, ValueError, OverflowError, OSError):
            pass  # logged below, together with times in the future
        self._without_time += 1
        if self._without_time in {1, 10, 100} or self._without_time % 1000 == 0:
            logger.warning(
                "%d measurements without a usable time count when they are read, the last one said %.100r",
                self._without_time,
                stamp,
            )
        return now

    def window_at(self, time: datetime) -> W:
        """Return the open window for a time, a new one if there is none."""
        start, end = window_boundaries(time, self._size)
        if start not in self._open:
            now = self._clock()
            due = end + self._lateness
            heapq.heappush(self._due, (due if now < due else now + timedelta(seconds=COLLECT_SEC), start))
            self._open[start] = self._create(start, end)
        return self._open[start]

    def is_new(self, position: MessagePosition, committed_note: Callable[[str, int], str]) -> bool:
        """Remember that a message was read. Return False when it is stored already.

        Args:
            position: Where the message is
            committed_note: Asks Kafka for the note at the committed offset of a topic and partition

        """
        partition = (position.topic, position.partition)
        if partition not in self._offsets:
            self._offsets.start(partition, position.offset, committed_note(*partition))
        return self._offsets.read(partition, position.offset)

    def hold(self, position: MessagePosition) -> None:
        """Remember that the measurement in this message is in a window now."""
        self._offsets.hold((position.topic, position.partition), position.offset)

    def release(self, stored: Mapping[Partition, Iterable[int]]) -> None:
        """Remember that these measurements are stored."""
        self._offsets.release(stored)

    def store_due(self) -> None:
        """Store the windows whose time is over, including those that failed before.

        All others are stored early when too much is held, or when what is stored is so scattered over the log that
        Kafka cannot keep a note of it.
        """
        everything = self.held >= unstored_windows.MAX_BUFFERED_MEASUREMENTS or self._offsets.is_scattered
        self._close(None if everything else self._clock())
        self._unstored.store_waiting()

    def store_all(self) -> None:
        """Store all windows, also those whose time is not over."""
        self._close(None)
        self._unstored.store_waiting(force=True)

    def _close(self, now: datetime | None) -> None:
        """Let the windows that are due by now wait for storage, or all of them."""
        closed = []
        while self._due and (now is None or self._due[0][0] <= now):
            closed.append(heapq.heappop(self._due)[1])
        for start in sorted(closed):
            self._unstored.append(self._open.pop(start))

    def progress(self) -> list[Progress]:
        """Return the offsets to commit, until they are confirmed."""
        return self._offsets.due()

    def confirm(self, committed: list[Progress]) -> None:
        """Remember that these offsets are committed."""
        self._offsets.confirm(committed)

    def clear(self) -> None:
        """Forget everything that is not stored. Kafka delivers it again, from the committed offsets on."""
        self._open.clear()
        self._due.clear()
        self._unstored.clear()
        self._offsets.clear()

    @property
    def held(self) -> int:
        """Number of measurements in memory."""
        return self._offsets.held

    @property
    def is_empty(self) -> bool:
        """True when nothing waits to be stored."""
        return not self._open and not self._unstored

    @property
    def is_full(self) -> bool:
        """True when storage fails and no more measurements may be taken in."""
        return bool(self._unstored) and self.held >= unstored_windows.MAX_BUFFERED_MEASUREMENTS
