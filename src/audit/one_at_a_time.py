"""Lets one check run at a time, without holding up those who ask meanwhile."""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Generic, TypeVar

if TYPE_CHECKING:
    from collections.abc import Callable

R = TypeVar("R")


class OneAtATime(Generic[R]):
    """A check takes seconds. Who asks while one runs gets the last result, and only waits when there is none."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.last: R | None = None

    def run(self, check: Callable[[], R]) -> R:
        """Run a check, or return the last result when another one is running."""
        last = self.last
        if not self._lock.acquire(blocking=last is None):
            return last  # type: ignore[return-value]  # it waits when there is none
        try:
            result = check()
        except BaseException:
            self.last = None  # Nobody may take the older result for the present state.
            raise
        else:
            self.last = result
            return result
        finally:
            self._lock.release()
