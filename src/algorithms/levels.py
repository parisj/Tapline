"""Statistics of an 8-bit image from how often each of its 256 levels occurs.

Counting is one pass over the image, and everything after it works on 256 numbers. The results are those numpy gives for
the pixels themselves, up to the last digits of a float.
"""

from __future__ import annotations

import math

import cv2
import numpy as np

_LEVELS = np.arange(256)
_COUNTED_EXACTLY = 2**24  # OpenCV returns the counts as 32-bit floats


def count_levels(channel: np.ndarray) -> np.ndarray:
    """Return how many pixels have each of the 256 levels."""
    rows = max(1, _COUNTED_EXACTLY // max(1, channel.shape[1]))
    counts = np.zeros(256, np.int64)
    for top in range(0, channel.shape[0], rows):
        counts += cv2.calcHist([channel[top : top + rows]], [0], None, [256], [0, 256]).ravel().astype(np.int64)
    return counts


def mean_level(counts: np.ndarray) -> float:
    """Return the mean, like ``numpy.mean`` of the pixels."""
    return float((counts @ _LEVELS) / counts.sum())


def deviation(counts: np.ndarray) -> float:
    """Return the standard deviation, like ``numpy.std`` of the pixels."""
    return math.sqrt((counts @ (_LEVELS - mean_level(counts)) ** 2) / counts.sum())


def percentile(counts: np.ndarray, percent: float) -> float:
    """Return the level below which this share of the pixels is, like ``numpy.percentile`` of the pixels."""
    up_to = np.cumsum(counts)
    place = (int(up_to[-1]) - 1) * percent / 100
    below, above = np.searchsorted(up_to, [math.floor(place), math.ceil(place)], side="right")
    return float(below + (above - below) * (place - math.floor(place)))


def contrast_at(counts: np.ndarray, level: int) -> float:
    """Return how much brighter the pixels above a level are than the others, on average.

    Minus infinity when all pixels are on one side: then there is no contrast to speak of, not even 0.
    """
    others, above = counts.copy(), counts.copy()
    others[level + 1 :] = above[: level + 1] = 0
    return mean_level(above) - mean_level(others) if others.any() and above.any() else -math.inf
