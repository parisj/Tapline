"""Contour analysis processor.

Detects and analyzes contours (shapes) in images:
- Contour count
- Largest contour area
- Total contour area
- Average circularity
- Centroid positions (for 2D spatial analysis)
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import cv2
import numpy as np

from src.algorithms.base import Processor
from src.algorithms.image import decode_image
from src.algorithms.settings import Setting
from src.domain.evaluation import AggregationType
from src.domain.results import Artifact, Measurement, ProcessorResult
from src.utils.logging import get_logger

if TYPE_CHECKING:
    from collections.abc import Mapping

logger = get_logger(__name__)


class ContourAnalysisProcessor(Processor):
    """Contour analysis processor using OpenCV.

    Detects contours and computes shape metrics useful for
    object detection and spatial analysis.
    """

    description = "Finds the outlines of objects and measures their number and shape."
    settings = (
        Setting(
            "detector.min_contour_area",
            100.0,
            "Smallest outline, in square pixels",
            low=0,
            at_most="detector.max_contour_area",
        ),
        Setting("detector.max_contour_area", 1e7, "Largest outline, in square pixels", low=0),
        Setting(
            "detector.threshold_method",
            "otsu",
            "How dark and light are separated: one level found per image, a level per region, or a fixed level",
            choices=("otsu", "adaptive", "simple"),
        ),
        Setting("detector.threshold_value", 127, "The fixed level, used by simple only", low=0, high=255),
        Setting(
            "detector.objects",
            "auto",
            "Brightness of the objects. auto takes the rim of the image for the ground, and what differs for objects",
            choices=("auto", "light", "dark"),
        ),
        Setting(
            "detector.min_contrast",
            20.0,
            "Difference in brightness objects need to the ground, for otsu and adaptive. Keeps noise from being one",
            low=0,
            high=255,
        ),
        Setting("algorithm.min_contour_count", 1, "Outlines an image needs to pass", low=0),
    )

    _min_contour_area: float
    _max_contour_area: float
    _threshold_method: str
    _threshold_value: int
    _objects: str
    _min_contrast: float
    _min_contour_count: int

    @property
    def name(self) -> str:
        return "contour_analysis"

    @property
    def version(self) -> str:
        return "2.0.0"

    def initialize(self, settings: Mapping[str, Any]) -> None:
        """Initialize with contour detection parameters from settings."""
        options = self.values(settings)

        self._min_contour_area = options["detector.min_contour_area"]
        self._max_contour_area = options["detector.max_contour_area"]
        self._threshold_method = options["detector.threshold_method"].lower()
        self._threshold_value = options["detector.threshold_value"]
        self._objects = options["detector.objects"].lower()
        self._min_contrast = options["detector.min_contrast"]

        self._min_contour_count = options["algorithm.min_contour_count"]

        logger.info(
            "ContourAnalysisProcessor initialized: area=[%.1f,%.1f], thresh=%s, min_count=%d",
            self._min_contour_area,
            self._max_contour_area,
            self._threshold_method,
            self._min_contour_count,
        )

    def _threshold_image(self, gray: np.ndarray) -> np.ndarray:
        """Return an image in which the objects are white and the ground is black."""
        level = float(self._threshold_value)
        if self._threshold_method != "simple":
            level, _ = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
            is_above = gray > level
            # This level divides every image, also the noise of an empty one.
            is_even = is_above.all() or not is_above.any()
            if is_even or gray[is_above].mean() - gray[~is_above].mean() < self._min_contrast:
                return np.zeros_like(gray)
        is_light = self._are_objects_light(gray, level)
        mode = cv2.THRESH_BINARY if is_light else cv2.THRESH_BINARY_INV
        if self._threshold_method == "adaptive":
            # An object has to differ from what is around it, otherwise every even area would be one.
            difference = -2 if is_light else 2
            return cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, mode, 11, difference)
        return cv2.threshold(gray, level, 255, mode)[1]

    def _are_objects_light(self, gray: np.ndarray, level: float) -> bool:
        if self._objects != "auto":
            return self._objects == "light"
        rim = np.concatenate([gray[0], gray[-1], gray[:, 0], gray[:, -1]])
        return bool(np.mean(rim > level) <= 0.5)

    def _compute_circularity(self, contour: np.ndarray) -> float | None:
        """Compute circularity of a contour.

        Circularity = 4 * pi * Area / Perimeter^2
        Perfect circle = 1.0, less circular shapes < 1.0
        A circle of pixels reaches about 0.9, because its outline has steps.
        """
        area = cv2.contourArea(contour)
        perimeter = cv2.arcLength(contour, closed=True)

        if perimeter == 0:
            return None  # a single pixel has no shape

        circularity = 4 * np.pi * area / (perimeter**2)
        return float(min(1.0, circularity))  # Clamp to 1.0 max

    def _compute_centroid(self, contour: np.ndarray) -> tuple[float, float]:
        """Compute centroid of a contour using moments."""
        moments = cv2.moments(contour)
        if moments["m00"] == 0:
            # Fallback to bounding box center
            x, y, w, h = cv2.boundingRect(contour)
            return x + (w - 1) / 2, y + (h - 1) / 2  # A pixel counts from its middle.

        cx = moments["m10"] / moments["m00"]
        cy = moments["m01"] / moments["m00"]
        return float(cx), float(cy)

    def run(self, image_bytes: bytes, settings: Mapping[str, Any]) -> ProcessorResult:  # noqa: ARG002
        """Detect and analyze contours."""
        img = decode_image(image_bytes)

        # Convert to grayscale
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)

        # Apply Gaussian blur to reduce noise
        gray = cv2.GaussianBlur(gray, (5, 5), 0)

        # Threshold to create binary image
        binary = self._threshold_image(gray)

        # Find contours
        contours, _ = cv2.findContours(binary, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)

        # Filter contours by area
        valid_contours = [c for c in contours if self._min_contour_area <= _area(c) <= self._max_contour_area]

        contour_count = len(valid_contours)
        contour_detected = bool(contour_count >= self._min_contour_count)

        # Compute metrics
        areas = [_area(c) for c in valid_contours]
        found = (self._compute_circularity(c) for c in valid_contours)
        circularities = [circularity for circularity in found if circularity is not None]

        largest_contour_area = max(areas) if areas else None
        total_contour_area = float(sum(areas))
        avg_circularity = float(np.mean(circularities)) if circularities else None

        # Build contour data for artifact
        contour_data = []
        for i, contour in enumerate(valid_contours):
            cx, cy = self._compute_centroid(contour)
            contour_data.append(
                {
                    "index": i,
                    "area": areas[i],
                    "perimeter": float(cv2.arcLength(contour, closed=True)),
                    "circularity": self._compute_circularity(contour),
                    "centroid": {"x": cx, "y": cy},
                    "bounding_box": list(cv2.boundingRect(contour)),
                },
            )

        # Build metrics dict
        metrics: dict[str, Measurement] = {
            "contour_count": Measurement(
                value=contour_count,
                aggregation=AggregationType.STATS | AggregationType.HISTOGRAM,
                meta={
                    "units": "count",
                    "threshold": self._min_contour_count,
                },
            ),
            "total_contour_area": Measurement(
                value=total_contour_area,
                aggregation=AggregationType.STATS | AggregationType.HISTOGRAM,
                meta={"units": "pixels_squared"},
            ),
            "contour_detected": Measurement(
                value=contour_detected,
                aggregation=AggregationType.TALLY | AggregationType.RATE,
                meta={
                    "true_label": "detected",
                    "false_label": "none",
                    "threshold": self._min_contour_count,
                    "contour_count": contour_count,
                    "largest_area": largest_contour_area,
                    "total_area": total_contour_area,
                },
            ),
        }

        # Without an outline there is no largest one, no shape and no position.
        if valid_contours:
            centroid_x, centroid_y = self._compute_centroid(valid_contours[int(np.argmax(areas))])
            metrics["largest_contour_area"] = Measurement(
                value=largest_contour_area,
                aggregation=AggregationType.STATS | AggregationType.HISTOGRAM | AggregationType.OUTLIERS,
                meta={
                    "units": "pixels_squared",
                    "min_area": self._min_contour_area,
                    "max_area": self._max_contour_area,
                },
            )
            metrics["contour_centroid_xy"] = Measurement(
                value={"x": centroid_x, "y": centroid_y},
                aggregation=AggregationType.SCATTER_ELLIPSE | AggregationType.DENSITY_MAP,
                meta={
                    "coordinate_system": "image",
                    "units": "pixels",
                    "contour_count": contour_count,
                    "description": "Centroid of largest contour",
                },
            )
        if avg_circularity is not None:
            metrics["avg_contour_circularity"] = Measurement(
                value=avg_circularity,
                aggregation=AggregationType.STATS | AggregationType.HISTOGRAM,
                meta={
                    "units": "ratio",
                    "range": [0.0, 1.0],
                    "description": "Mean circularity (1.0 = perfect circle)",
                },
            )

        # Generate JSON artifact with detailed results
        artifact_data = {
            "algorithm": self.name,
            "version": self.version,
            "metrics": {
                "contour_count": contour_count,
                "largest_contour_area": largest_contour_area,
                "total_contour_area": total_contour_area,
                "avg_contour_circularity": avg_circularity,
            },
            "contour_detected": contour_detected,
            "contours": contour_data,
            "image_shape": list(img.shape),
            "parameters": {
                "min_contour_area": self._min_contour_area,
                "max_contour_area": self._max_contour_area,
                "threshold_method": self._threshold_method,
                "threshold_value": self._threshold_value,
                "objects": self._objects,
                "min_contrast": self._min_contrast,
            },
        }

        return ProcessorResult(
            metrics=metrics,
            artifacts=(
                Artifact(
                    name="contour_analysis_report.json",
                    mime="application/json",
                    data=json.dumps(artifact_data, indent=2).encode("utf-8"),
                ),
            ),
        )


def _area(contour: np.ndarray) -> float:
    """Return how many pixels an outline surrounds, with those it runs through.

    OpenCV measures between the middles of the pixels on the rim. By Pick's theorem half of the steps along the rim
    and 1 are missing.
    """
    steps = len(contour) if len(contour) > 1 else 0
    return float(cv2.contourArea(contour) + steps / 2 + 1)


# Backwards compatibility alias
ContourAnalysisAlgo = ContourAnalysisProcessor
