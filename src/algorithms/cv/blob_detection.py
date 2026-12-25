from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import cv2

from src.algorithms.base import Processor
from src.algorithms.image import decode_image
from src.algorithms.settings import Setting
from src.domain.evaluation import AggregationType
from src.domain.results import Artifact, Measurement, ProcessorResult
from src.utils.gpu import GPUContext, get_gpu_state
from src.utils.logging import get_logger

if TYPE_CHECKING:
    from collections.abc import Mapping

    import numpy as np

logger = get_logger(__name__)

_JUST_ABOVE = 0.01


class BlobDetectionProcessor(Processor):
    """Blob detection processor using OpenCV's SimpleBlobDetector.

    Detects and counts objects/blobs in images, returning metrics about
    blob count, sizes, and positions for downstream analysis.

    Supports optional GPU acceleration via OpenCV CUDA when available.
    """

    description = "Counts blobs in an image and measures their size and position."
    leading = "blob_count"
    settings = (
        Setting(
            "detector.min_threshold",
            10.0,
            "Lowest grey level tried to separate blobs",
            low=0,
            high=255,
            at_most="detector.max_threshold",
        ),
        Setting("detector.max_threshold", 200.0, "Highest grey level tried", low=0, high=255),
        Setting("detector.threshold_step", 10.0, "Distance between two tried grey levels", low=1),
        Setting("detector.min_area", 100.0, "Smallest blob, in square pixels", low=0, at_most="detector.max_area"),
        Setting("detector.max_area", 50000.0, "Largest blob, in square pixels", low=0),
        Setting("detector.min_circularity", 0.1, "How round a blob must be. 1 is a circle", low=0, high=1),
        Setting("detector.min_convexity", 0.5, "How few dents a blob may have. 1 is none", low=0, high=1),
        Setting("detector.min_inertia_ratio", 0.1, "How stretched a blob may be. 1 is not at all", low=0, high=1),
        Setting("detector.filter_by_color", True, "Look only for blobs of one brightness"),  # noqa: FBT003
        Setting("detector.blob_color", 0, "That brightness: 0 is dark, 255 is light", choices=("0", "255")),
        Setting("algorithm.min_blob_count", 1, "Blobs an image needs to pass", low=0),
    )

    _detector: cv2.SimpleBlobDetector
    _use_gpu: bool
    _gpu_context: GPUContext | None

    @property
    def name(self) -> str:
        return "blob_detection"

    @property
    def version(self) -> str:
        return "1.1.0"

    def initialize(self, settings: Mapping[str, Any]) -> None:
        """Initialize the blob detector with parameters from settings."""
        options = self.values(settings)

        params = cv2.SimpleBlobDetector_Params()  # type: ignore[attr-defined]

        # Thresholding
        params.minThreshold = options["detector.min_threshold"]
        # OpenCV stops before the highest level.
        params.maxThreshold = options["detector.max_threshold"] + _JUST_ABOVE
        params.thresholdStep = options["detector.threshold_step"]
        # A blob has to be there at two levels, unless only one is tried.
        is_one_level = params.minThreshold + params.thresholdStep >= params.maxThreshold
        params.minRepeatability = 1 if is_one_level else 2

        # Filter by area
        params.filterByArea = True
        params.minArea = options["detector.min_area"]
        params.maxArea = options["detector.max_area"] + _JUST_ABOVE

        # Filter by circularity
        params.filterByCircularity = True
        params.minCircularity = options["detector.min_circularity"]

        # Filter by convexity
        params.filterByConvexity = True
        params.minConvexity = options["detector.min_convexity"]

        # Filter by inertia
        params.filterByInertia = True
        params.minInertiaRatio = options["detector.min_inertia_ratio"]

        # Filter by color
        params.filterByColor = options["detector.filter_by_color"]
        params.blobColor = options["detector.blob_color"]

        self._detector = cv2.SimpleBlobDetector_create(params)  # type: ignore[attr-defined]

        # Initialize GPU context
        self._gpu_context = GPUContext()
        gpu_state = get_gpu_state()
        self._use_gpu = gpu_state.opencv_cuda

        if self._use_gpu:
            logger.info(
                "BlobDetectionProcessor: GPU acceleration enabled (device: %s)",
                gpu_state.device_name,
            )
        else:
            logger.info("BlobDetectionProcessor: Using CPU processing")

    def _preprocess_gpu(self, img: np.ndarray) -> np.ndarray:
        """Preprocess image using GPU acceleration.

        Uses CUDA for:
        - Color conversion (BGR to grayscale)
        - Gaussian blur (noise reduction)
        - Contrast enhancement (CLAHE)

        Args:
            img: Input BGR image.

        Returns:
            Preprocessed grayscale image.

        """
        # Upload to GPU
        gpu_img = cv2.cuda_GpuMat()  # type: ignore[attr-defined]
        gpu_img.upload(img)

        # Convert to grayscale on GPU
        gpu_gray = cv2.cuda.cvtColor(gpu_img, cv2.COLOR_BGR2GRAY)  # type: ignore[attr-defined]

        # Apply Gaussian blur on GPU for noise reduction
        gpu_blur = cv2.cuda.createGaussianFilter(  # type: ignore[attr-defined]
            cv2.CV_8UC1,
            cv2.CV_8UC1,
            (5, 5),
            0,
        )
        gpu_blurred = gpu_blur.apply(gpu_gray)

        # Download result back to CPU
        # Note: SimpleBlobDetector doesn't have CUDA version, so we process on CPU
        return gpu_blurred.download()  # type: ignore[no-any-return]

    def _preprocess_cpu(self, img: np.ndarray) -> np.ndarray:
        """Preprocess image using CPU.

        Args:
            img: Input BGR image.

        Returns:
            Preprocessed grayscale image.

        """
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        # Apply Gaussian blur for noise reduction (matching GPU path)
        return cv2.GaussianBlur(gray, (5, 5), 0)

    def run(self, data: bytes, settings: Mapping[str, Any]) -> ProcessorResult:
        """Detect blobs in the image and return metrics."""
        min_blob_count = self.values(settings)["algorithm.min_blob_count"]

        img = decode_image(data)

        # Preprocess image (GPU or CPU path)
        assert self._gpu_context is not None
        with self._gpu_context as gpu:
            if gpu.use_opencv_cuda:
                try:
                    gray = self._preprocess_gpu(img)
                    accelerator = "gpu"
                except cv2.error as e:
                    logger.warning("GPU preprocessing failed, falling back to CPU: %s", e)
                    gray = self._preprocess_cpu(img)
                    accelerator = "cpu"
            else:
                gray = self._preprocess_cpu(img)
                accelerator = "cpu"

        # Detect blobs (CPU - SimpleBlobDetector has no CUDA version)
        keypoints = self._detector.detect(gray)

        blob_count = len(keypoints)
        detection_passed = bool(blob_count >= min_blob_count)

        # Calculate blob metrics
        sizes = [kp.size for kp in keypoints]
        avg_size = sum(sizes) / len(sizes) if sizes else None

        # Build blob data for artifact
        blob_data = [{"x": float(kp.pt[0]), "y": float(kp.pt[1]), "size": float(kp.size)} for kp in keypoints]

        # Build metrics dict
        metrics: dict[str, Measurement] = {
            "blob_count": Measurement(
                value=blob_count,
                aggregation=AggregationType.STATS | AggregationType.HISTOGRAM,
                meta={"units": "count"},
            ),
            "detection_passed": Measurement(
                value=detection_passed,
                aggregation=AggregationType.TALLY | AggregationType.RATE,
                meta={
                    "true_label": "pass",
                    "false_label": "fail",
                    "threshold": min_blob_count,
                    "blob_count": blob_count,
                    "avg_blob_size": avg_size,
                },
            ),
        }

        # Without a blob there is no size and no position.
        if keypoints:
            metrics["avg_blob_size"] = Measurement(
                value=avg_size,
                aggregation=AggregationType.STATS | AggregationType.HISTOGRAM | AggregationType.OUTLIERS,
                meta={"units": "pixels", "range": [0.0, max(sizes)], "description": "Mean diameter"},
            )
            # Single 2D metric: centroid of all detected blobs per image
            # Aggregates across images to show spatial distribution of blob centroids
            metrics["blob_centroid_xy"] = Measurement(
                value={
                    "x": sum(kp.pt[0] for kp in keypoints) / blob_count,
                    "y": sum(kp.pt[1] for kp in keypoints) / blob_count,
                },
                aggregation=AggregationType.SCATTER_ELLIPSE | AggregationType.DENSITY_MAP,
                meta={
                    "coordinate_system": "image",
                    "units": "pixels",
                    "blob_count": blob_count,
                },
            )

        # Generate JSON artifact with detection results
        artifact_data = {
            "algorithm": self.name,
            "version": self.version,
            "accelerator": accelerator,
            "blob_count": blob_count,
            "detection_passed": detection_passed,
            "avg_blob_size": avg_size,
            "blobs": blob_data,
            "image_shape": list(img.shape),
        }

        return ProcessorResult(
            metrics=metrics,
            artifacts=(
                Artifact(
                    name="blob_detection_report.json",
                    mime="application/json",
                    data=json.dumps(artifact_data, indent=2).encode("utf-8"),
                ),
            ),
        )


# Backwards compatibility alias
BlobDetectionAlgo = BlobDetectionProcessor
