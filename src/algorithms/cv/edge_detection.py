"""Edge detection processor.

Detects edges in images using various methods (Canny, Sobel, Laplacian)
and returns metrics about edge density, count, and orientation.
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
    from collections.abc import Callable, Mapping

logger = get_logger(__name__)

# Response a pixel needs to be an edge, as a share of the strongest one in the image
_SOBEL_SHARE = 0.2
_LAPLACIAN_SHARE = 0.12
_ORIENTATION_STEP = 5  # degrees
_ROUNDING = 1e-9


class EdgeDetectionProcessor(Processor):
    """Edge detection processor using OpenCV.

    Supports multiple edge detection methods and returns metrics
    about edge characteristics.
    """

    description = "Finds edges and measures how dense they are and where they point."
    leading = "edge_density"
    settings = (
        Setting("detector.method", "canny", "How edges are found", choices=("canny", "sobel", "laplacian")),
        Setting(
            "detector.canny_threshold1",
            100.0,
            "Canny: a weaker gradient is no edge",
            low=0,
            at_most="detector.canny_threshold2",
        ),
        Setting("detector.canny_threshold2", 200.0, "Canny: a stronger gradient is always an edge", low=0),
        Setting("detector.sobel_ksize", 3, "Sobel: size of the filter", choices=("1", "3", "5", "7")),
        Setting(
            "detector.min_step",
            20.0,
            "Sobel and Laplacian: a smaller step between two grey levels is no edge",
            low=0,
            high=255,
        ),
        Setting("algorithm.min_edge_density", 0.01, "Share of edge pixels an image needs to pass", low=0, high=1),
    )

    _method: str
    _canny_threshold1: float
    _canny_threshold2: float
    _sobel_ksize: int
    _min_step: float
    _min_edge_density: float

    @property
    def name(self) -> str:
        return "edge_detection"

    @property
    def version(self) -> str:
        return "2.0.0"

    def initialize(self, settings: Mapping[str, Any]) -> None:
        """Initialize with edge detection parameters from settings."""
        options = self.values(settings)

        self._method = options["detector.method"].lower()
        self._canny_threshold1 = options["detector.canny_threshold1"]
        self._canny_threshold2 = options["detector.canny_threshold2"]
        self._sobel_ksize = options["detector.sobel_ksize"]
        self._min_step = options["detector.min_step"]

        self._min_edge_density = options["algorithm.min_edge_density"]

        logger.info(
            "EdgeDetectionProcessor initialized: method=%s, canny=[%.1f,%.1f], sobel_k=%d",
            self._method,
            self._canny_threshold1,
            self._canny_threshold2,
            self._sobel_ksize,
        )

    def _detect_edges_canny(self, gray: np.ndarray) -> np.ndarray:
        """Detect edges using Canny edge detector."""
        return cv2.Canny(_smooth(gray), self._canny_threshold1, self._canny_threshold2)

    def _detect_edges_sobel(self, gray: np.ndarray) -> np.ndarray:
        """Detect edges using Sobel operator."""
        return self._strongest(gray, self._sobel_response, _SOBEL_SHARE)

    def _detect_edges_laplacian(self, gray: np.ndarray) -> np.ndarray:
        """Detect edges using Laplacian operator."""
        return self._strongest(gray, _laplacian_response, _LAPLACIAN_SHARE)

    def _sobel_response(self, gray: np.ndarray) -> np.ndarray:
        sobel_x = cv2.Sobel(gray, cv2.CV_64F, 1, 0, ksize=self._sobel_ksize)
        sobel_y = cv2.Sobel(gray, cv2.CV_64F, 0, 1, ksize=self._sobel_ksize)
        return np.asarray(np.hypot(sobel_x, sobel_y))

    def _strongest(self, gray: np.ndarray, respond: Callable[[np.ndarray], np.ndarray], share: float) -> np.ndarray:
        """Mark the pixels that respond strongly for this image, and as strongly as the smallest step that counts.

        Compared with the image alone, the noise of a blank image would be full of edges.
        """
        # As fractions: rounded to whole grey levels, the noise the filter leaves would look like edges again.
        response = respond(_smooth(gray.astype(np.float64)))
        step = np.zeros((16, 16))
        step[:, 8:] = self._min_step
        smallest = respond(_smooth(step)).max() * (1 - _ROUNDING)
        edges = (response > 0) & (response >= max(share * response.max(), smallest))
        return np.asarray(edges, np.uint8) * np.uint8(255)

    def _compute_edge_density(self, edges: np.ndarray) -> float:
        """Compute ratio of edge pixels to total pixels."""
        total_pixels = edges.size
        edge_pixels = np.count_nonzero(edges)
        return float(edge_pixels / total_pixels) if total_pixels > 0 else 0.0

    def _count_edges(self, edges: np.ndarray) -> int:
        """Count the edges that do not touch each other, also those inside of another one."""
        labels, _ = cv2.connectedComponents(edges, connectivity=8)
        return int(labels) - 1  # The first is the background.

    def _compute_dominant_orientation(self, gray: np.ndarray, edges: np.ndarray) -> float | None:
        """Return the direction most of the edges have, in degrees from 0 to below 180, or None without edges.

        Counted anticlockwise from a level edge, in steps of 5 degrees. Stronger edges count more.
        """
        is_edge = edges > 0
        gray = _smooth(gray.astype(np.float32))  # Exact: the filters only make multiples of 1/256.
        sobel_x = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)[is_edge].astype(np.float64)
        sobel_y = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)[is_edge].astype(np.float64)
        strength = np.hypot(sobel_x, sobel_y)
        if not strength.any():
            return None
        # The brightness changes across an edge, so the edge is at a right angle to the gradient. Rows count downwards,
        # which turns the direction around.
        across = np.degrees(np.arctan2(-sobel_y, sobel_x))
        steps = np.rint((across + 90) / _ORIENTATION_STEP).astype(int) % (180 // _ORIENTATION_STEP)
        return float(np.bincount(steps, weights=strength).argmax() * _ORIENTATION_STEP)

    def run(self, data: bytes, settings: Mapping[str, Any]) -> ProcessorResult:  # noqa: ARG002
        """Detect edges and return metrics."""
        img = decode_image(data)

        # Convert to grayscale
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)

        # Detect edges using selected method, all after the same noise filter
        if self._method == "sobel":
            edges = self._detect_edges_sobel(gray)
        elif self._method == "laplacian":
            edges = self._detect_edges_laplacian(gray)
        else:  # Default to Canny
            edges = self._detect_edges_canny(gray)

        # Compute metrics
        edge_density = self._compute_edge_density(edges)
        edge_count = self._count_edges(edges)
        dominant_orientation = self._compute_dominant_orientation(gray, edges)

        # Pass/fail based on minimum edge density
        edge_detection_passed = bool(edge_density >= self._min_edge_density)

        # Build metrics dict
        metrics: dict[str, Measurement] = {
            "edge_density": Measurement(
                value=edge_density,
                aggregation=AggregationType.STATS | AggregationType.HISTOGRAM,
                meta={
                    "units": "ratio",
                    "range": [0.0, 1.0],
                    "threshold": self._min_edge_density,
                    "method": self._method,
                },
            ),
            "edge_count": Measurement(
                value=edge_count,
                aggregation=AggregationType.STATS | AggregationType.HISTOGRAM,
                meta={"units": "count", "method": self._method},
            ),
            "edge_detection_passed": Measurement(
                value=edge_detection_passed,
                aggregation=AggregationType.TALLY | AggregationType.RATE,
                meta={
                    "true_label": "pass",
                    "false_label": "fail",
                    "threshold": self._min_edge_density,
                    "edge_density": edge_density,
                    "edge_count": edge_count,
                    "dominant_orientation": dominant_orientation,
                },
            ),
        }

        if dominant_orientation is not None:
            metrics["dominant_orientation"] = Measurement(
                value=dominant_orientation,
                aggregation=AggregationType.STATS | AggregationType.HISTOGRAM,
                meta={
                    "units": "degrees",
                    "range": [0.0, 180.0],
                    "description": "Most common direction of the edges (0 = level, 45 = rising to the right)",
                },
            )

        # Encode edge map as PNG for artifact
        _, edge_png = cv2.imencode(".png", edges)

        # Generate JSON report
        report_data = {
            "algorithm": self.name,
            "version": self.version,
            "method": self._method,
            "metrics": {
                "edge_density": edge_density,
                "edge_count": edge_count,
                "dominant_orientation": dominant_orientation,
            },
            "edge_detection_passed": edge_detection_passed,
            "image_shape": list(img.shape),
            "parameters": {
                "method": self._method,
                "canny_threshold1": self._canny_threshold1,
                "canny_threshold2": self._canny_threshold2,
                "sobel_ksize": self._sobel_ksize,
                "min_step": self._min_step,
            },
        }

        return ProcessorResult(
            metrics=metrics,
            artifacts=(
                Artifact(
                    name="edge_map.png",
                    mime="image/png",
                    data=edge_png.tobytes(),
                ),
                Artifact(
                    name="edge_detection_report.json",
                    mime="application/json",
                    data=json.dumps(report_data, indent=2).encode("utf-8"),
                ),
            ),
        )


def _laplacian_response(gray: np.ndarray) -> np.ndarray:
    return np.asarray(np.abs(cv2.Laplacian(gray, cv2.CV_64F)))


def _smooth(gray: np.ndarray) -> np.ndarray:
    """Reduce noise."""
    return cv2.GaussianBlur(gray, (5, 5), 0)


# Backwards compatibility alias
EdgeDetectionAlgo = EdgeDetectionProcessor
