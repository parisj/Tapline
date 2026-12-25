from __future__ import annotations

import abc
from typing import TYPE_CHECKING, Any

from src.algorithms.settings import read

if TYPE_CHECKING:
    from collections.abc import Mapping

    from src.algorithms.settings import Setting
    from src.domain.results import ProcessorResult


class Processor(abc.ABC):
    """Shared interface for everything that turns the bytes of a file into measurements.

    Contract:
    - initialize(...) is called once per worker instance (not per file).
    - run(...) is pure compute (no DB, no threading, no filesystem writes).
    - Return ProcessorResult only.

    ``description`` is one sentence for the dashboard. ``settings`` declares what the settings file may contain; the
    file is checked against it before the pipeline starts. ``files`` names the endings it reads, such as ``(".csv",)``,
    or ``("*",)`` for every file; without it the list of the pipeline holds. ``leading`` names the
    measurement that stands for the processor where there is room for one.
    """

    description: str = ""
    settings: tuple[Setting, ...] = ()
    files: tuple[str, ...] = ()
    leading: str = ""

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
        """Load model weights, allocate resources, and prepare what every file needs.

        Called once per worker instance.
        """
        return

    @abc.abstractmethod
    def run(self, data: bytes, settings: Mapping[str, Any]) -> ProcessorResult:
        """Pure compute: takes the bytes of one file and the settings, returns metrics + optional artifacts."""
        raise NotImplementedError


# Backwards compatibility alias (deprecated)
Algorithm = Processor
