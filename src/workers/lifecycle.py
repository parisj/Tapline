from __future__ import annotations

import threading
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from src.algorithms.base import Processor
    from src.dispatch.dispatcher import DispatchPlan


class AlgoLifecycle:
    """Ensures every processor instance is initialized once in this process.

    Each route has its own instance, so two directories can run the same processor with different settings.
    """

    def __init__(self) -> None:
        self._init_lock = threading.Lock()
        # Holding the instance keeps its id from being reused by another one
        self._initialized: dict[int, Processor] = {}

    def ensure_initialized(self, plan: DispatchPlan) -> None:
        processor = plan.processor
        if id(processor) in self._initialized:
            return

        with self._init_lock:
            if id(processor) in self._initialized:
                return
            processor.initialize(plan.settings)
            self._initialized[id(processor)] = processor
