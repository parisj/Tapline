"""The processors that can be used, by name and version."""

from __future__ import annotations

import sys
from collections.abc import Callable
from functools import partial
from importlib import import_module, invalidate_caches, reload
from importlib.util import find_spec
from pathlib import Path
from typing import TYPE_CHECKING

from src.utils.logging import get_logger

if TYPE_CHECKING:
    from src.algorithms.base import Processor

logger = get_logger(__name__)

ProcessorFactory = Callable[[], "Processor"]

# (name, version): "module:class". A module is imported when its processor is used, so an unused one costs nothing.
PROCESSORS = {
    ("analysis_probe", "1.0.0"): "src.algorithms.cv.analysis_probe:AnalysisProbeProcessor",
    ("blob_detection", "1.1.0"): "src.algorithms.cv.blob_detection:BlobDetectionProcessor",
    ("contour_analysis", "2.0.0"): "src.algorithms.cv.contour_analysis:ContourAnalysisProcessor",
    ("edge_detection", "2.0.0"): "src.algorithms.cv.edge_detection:EdgeDetectionProcessor",
    ("histogram_analysis", "2.0.0"): "src.algorithms.cv.histogram_analysis:HistogramAnalysisProcessor",
    ("image_quality", "2.0.0"): "src.algorithms.cv.image_quality:ImageQualityProcessor",
    ("log_scan", "1.0.0"): "src.algorithms.data.log_scan:LogScanProcessor",
    ("model_inference", "0.1.0"): "src.algorithms.models.inference:ModelInferenceProcessor",
    ("model_yolo_segmentation", "1.1.0"): "src.algorithms.models.yolo_segmentation:YoloSegmentationProcessor",
    ("sound_level", "1.0.0"): "src.algorithms.data.sound_level:SoundLevelProcessor",
    ("table_check", "1.0.0"): "src.algorithms.data.table_check:TableCheckProcessor",
    ("vibration", "1.0.0"): "src.algorithms.data.vibration:VibrationProcessor",
}


class ProcessorRegistry:
    """Registry mapping (name, version) to processor factory.

    Enables declarative routing via routes.toml without hardcoding
    processor selection in application code.
    """

    def __init__(self) -> None:
        self._factories: dict[tuple[str, str], ProcessorFactory] = {}

    def register(self, name: str, version: str, factory: ProcessorFactory) -> None:
        """Register a processor factory."""
        key = (name, version)
        if key in self._factories:
            logger.error("Attempt to re-register processor: %s %s", name, version)
            msg = f"Processor already registered: {name} {version}"
            raise ValueError(msg)
        self._factories[key] = factory

    def create(self, name: str, version: str) -> "Processor":
        """Create processor instance by name and version."""
        key = (name, version)
        if key not in self._factories:
            logger.error("Processor not found in registry: %s %s", name, version)
            raise KeyError(key)
        return self._factories[key]()

    def known(self) -> list[tuple[str, str]]:
        """Return the name and version of every processor, in the order they were registered."""
        return list(self._factories)


def _load(location: str) -> "Processor":
    module, _, class_name = location.partition(":")
    processor: Processor = getattr(import_module(module), class_name)()
    return processor


def build_default_registry() -> ProcessorRegistry:
    """Create a registry with everything in PROCESSORS."""
    registry = ProcessorRegistry()
    for (name, version), location in PROCESSORS.items():
        registry.register(name, version, partial(_load, location))
    return registry


def forget_loaded(module: str) -> None:
    """Read this file and the module of a processor again, after both were changed."""
    invalidate_caches()
    for name in (module, __name__):
        # Python takes the compiled file for current when a change has the same size and second as the one before.
        spec = find_spec(name)
        if spec and spec.cached:
            Path(spec.cached).unlink(missing_ok=True)
    sys.modules.pop(module, None)
    reload(sys.modules[__name__])


# Backwards compatibility aliases (deprecated)
AlgorithmFactory = ProcessorFactory
AlgorithmRegistry = ProcessorRegistry
