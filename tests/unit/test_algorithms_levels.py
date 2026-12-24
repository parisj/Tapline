"""Counting levels is faster than asking every pixel. It must not change what is measured."""

from __future__ import annotations

import cv2
import numpy as np
import pytest

from src.algorithms import levels
from src.algorithms.cv.edge_detection import EdgeDetectionProcessor
from src.algorithms.cv.histogram_analysis import HistogramAnalysisProcessor
from src.algorithms.cv.image_quality import _NOISE_FILTER, ImageQualityProcessor
from src.algorithms.levels import contrast_at, count_levels, deviation, mean_level, percentile


def _images() -> dict[str, np.ndarray]:
    random = np.random.default_rng(7)
    slope = np.tile(np.linspace(0, 255, 301), (200, 1))
    return {
        "noise": random.integers(0, 256, (211, 307, 3), np.uint8),
        "photo": np.clip(np.stack([slope, slope[::-1], slope * 0.5], -1) + random.normal(0, 9, (200, 301, 3)), 0, 255)
        .round()
        .astype(np.uint8),
        "even": np.full((50, 60, 3), 100, np.uint8),
        "black": np.zeros((50, 60, 3), np.uint8),
        "white": np.full((50, 60, 3), 255, np.uint8),
        "two levels": np.repeat(np.array([[[3] * 3, [250] * 3]], np.uint8), 5, axis=0),
        "one pixel": np.array([[[1, 2, 3]]], np.uint8),
    }


@pytest.fixture(params=list(_images()))
def image(request: pytest.FixtureRequest) -> np.ndarray:
    return _images()[request.param]


def _close(expected: float) -> object:
    return pytest.approx(expected, rel=1e-9, abs=1e-9)


def test_the_levels_say_the_same_as_the_pixels(image: np.ndarray) -> None:
    gray = image[:, :, 1]
    counts = count_levels(gray)

    assert counts.tolist() == np.bincount(gray.ravel(), minlength=256).tolist()
    assert mean_level(counts) == _close(np.mean(gray))
    assert deviation(counts) == _close(np.std(gray))
    for percent in (0, 1, 33.3, 50, 99, 100):
        assert percentile(counts, percent) == _close(np.percentile(gray, percent))


def test_a_large_image_is_counted_exactly_in_parts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(levels, "_COUNTED_EXACTLY", 1000)
    gray = _images()["noise"][:, :, 0]

    assert count_levels(gray).tolist() == np.bincount(gray.ravel(), minlength=256).tolist()


def test_the_contrast_at_a_level_is_that_of_the_pixels(image: np.ndarray) -> None:
    gray = image[:, :, 1]
    for level in (0, 99, 100, 254, 255):
        above, others = gray[gray > level], gray[gray <= level]
        expected = above.mean() - others.mean() if above.size and others.size else -np.inf
        assert contrast_at(count_levels(gray), level) == _close(expected)


def test_image_quality_measures_what_it_did(image: np.ndarray) -> None:
    processor = ImageQualityProcessor()
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)

    assert processor._compute_sharpness(gray) == _close(cv2.Laplacian(gray, cv2.CV_64F).var())
    assert processor._compute_brightness(gray) == _close(np.mean(gray))
    assert processor._compute_contrast(gray) == _close(np.std(gray))
    assert processor._compute_saturation(image) == _close(np.mean(hsv[:, :, 1].astype(np.float64)) / 255)
    if min(gray.shape) >= 3:
        filtered = cv2.filter2D(gray, cv2.CV_64F, _NOISE_FILTER)[1:-1, 1:-1]
        noise = np.sqrt(np.pi / 2) * np.abs(filtered).mean() / 6 / 255
        assert processor._compute_noise_estimate(gray) == _close(min(1.0, noise))


def test_histogram_analysis_measures_what_it_did(image: np.ndarray) -> None:
    processor = HistogramAnalysisProcessor()
    gray = image[:, :, 2]
    low, high = np.percentile(gray, 1), np.percentile(gray, 99)
    means = [np.mean(image[:, :, i]) for i in range(3)]
    balance = max(0.0, 1.0 - np.std(means) / np.mean(means) * 2) if any(means) else 1.0

    assert processor._compute_dynamic_range(gray) == _close((low, high, (high - low) / 255))
    assert processor._compute_channel_balance(image) == _close(balance)


@pytest.mark.parametrize("turn", range(0, 180, 20))
def test_the_direction_of_edges_is_exactly_what_it_was(turn: int) -> None:
    """The blurred image and its slope are multiples of 1/256, which 32 bits hold without rounding."""
    image = _images()["noise"][:, :, 0] // 8
    middle = np.array([150.0, 100.0])
    along = np.array([np.cos(np.radians(turn)), -np.sin(np.radians(turn))]) * 90
    ends = [tuple(int(v) for v in middle + sign * along) for sign in (1, -1)]
    cv2.line(image, ends[0], ends[1], 255, 7)
    edges = cv2.Canny(image, 100, 200)

    found = EdgeDetectionProcessor()._compute_dominant_orientation(image, edges)

    blurred = cv2.GaussianBlur(image.astype(np.float64), (5, 5), 0)
    dx, dy = (cv2.Sobel(blurred, cv2.CV_64F, *axis, ksize=3)[edges > 0] for axis in ((1, 0), (0, 1)))
    steps = np.rint((np.degrees(np.arctan2(-dy, dx)) + 90) / 5).astype(int) % 36
    assert found == np.bincount(steps, weights=np.hypot(dx, dy)).argmax() * 5
    small = cv2.GaussianBlur(image.astype(np.float32), (5, 5), 0)
    assert np.array_equal(small, blurred)
    assert np.array_equal(cv2.Sobel(small, cv2.CV_32F, 1, 0, ksize=3), cv2.Sobel(blurred, cv2.CV_64F, 1, 0, ksize=3))
