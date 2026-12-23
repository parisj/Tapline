from __future__ import annotations

import abc
from typing import TYPE_CHECKING, Any

from src.algorithms.settings import read

if TYPE_CHECKING:
    from collections.abc import Mapping

    from src.algorithms.settings import Setting
    from src.domain.results import ProcessorResult


class Processor(abc.ABC):
    """Shared interface for both traditional CV processors and trained-model inference.

    Contract:
    - initialize(...) is called once per worker instance (not per file).
    - run(...) is pure compute (no DB, no threading, no filesystem writes).
    - Return ProcessorResult only.

    ``description`` is one sentence for the dashboard. ``settings`` declares what the settings file may contain; the
    file is checked against it before the pipeline starts.
    """

    description: str = ""
    settings: tuple[Setting, ...] = ()

    @property
    @abc.abstractmethod
    def name(self) -> str:
        raise NotImplementedError

    @property
    @abc.abstractmethod
    def version(self) -> str:
        raise NotImplementedError

    def values(self, settings: Mapping[str, Any]) -> dict[str, Any]:
        """Return the value of every declared setting by its name, with defaults for those the file leaves out."""
        return read(self.settings, settings)

    def initialize(self, _settings: Mapping[str, Any]) -> None:
        """Load model weights, allocate resources, build CV kernels, etc.

        Called once per worker instance.
        """
        return

    @abc.abstractmethod
    def run(self, image_bytes: bytes, settings: Mapping[str, Any]) -> ProcessorResult:
        """Pure compute: takes bytes and settings, returns metrics + optional artifacts."""
        raise NotImplementedError


# Backwards compatibility alias (deprecated)
Algorithm = Processor
