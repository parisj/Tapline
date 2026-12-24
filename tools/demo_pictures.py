"""Made-up pictures for the demo: parts as a camera above a table sees them, and what a processor finds in them."""

from __future__ import annotations

from functools import lru_cache
from typing import Any

import cv2
import numpy as np

VARIANTS = 8  # different pictures per processor
_SIZE = (480, 720)
_FOUND = (208, 120, 75)  # blue
_EDGE = (43, 69, 214)  # red

Image = np.ndarray[Any, np.dtype[np.uint8]]


def _table(rng: np.random.Generator, colour: tuple[int, int, int]) -> np.ndarray[Any, Any]:
    """Return a ground that is lit from the upper left and has a little grain."""
    height, width = _SIZE
    y, x = np.mgrid[0:height, 0:width]
    light = 1.07 - 0.17 * (x / width * 0.6 + y / height * 0.4)
    grain = rng.normal(0, 1.6, _SIZE)
    return np.asarray(np.array(colour) * light[..., None] + grain[..., None])


def _lay(ground: np.ndarray[Any, Any], mask: Image, colour: tuple[int, int, int], height: float = 9) -> None:
    """Lay a part on the ground: its shadow first, then a body that is brighter where the light comes from."""
    shadow = cv2.GaussianBlur(np.roll(mask, (int(height * 0.8), int(height * 0.6)), (0, 1)), (0, 0), height * 0.6)
    ground *= 1 - 0.42 * (shadow[..., None] / 255.0)
    depth = cv2.GaussianBlur(mask, (0, 0), 5).astype(np.float64)
    slope = -(cv2.Sobel(depth, cv2.CV_64F, 1, 0) + cv2.Sobel(depth, cv2.CV_64F, 0, 1)) / 255.0
    part = np.array(colour) * (1 - 0.9 * np.clip(slope, -0.35, 0.6))[..., None]
    alpha = (cv2.GaussianBlur(mask, (0, 0), 0.8) / 255.0)[..., None]
    ground[:] = ground * (1 - alpha) + part * alpha


def _around(ground: np.ndarray[Any, Any], at: tuple[int, int], reach: int) -> tuple[Any, Image, tuple[int, int]]:
    """Return the ground near a place, an empty mask for it, and the place in there. Drawing on all of it is slow."""
    left, top = max(0, at[0] - reach), max(0, at[1] - reach)
    near = ground[top : at[1] + reach, left : at[0] + reach]
    return near, np.zeros(near.shape[:2], np.uint8), (at[0] - left, at[1] - top)


def _places(rng: np.random.Generator, count: int, radius: int) -> list[tuple[int, int]]:
    """Return places that do not touch each other."""
    found: list[tuple[int, int]] = []
    for _ in range(4000):
        place = (int(rng.integers(radius + 14, 706 - radius)), int(rng.integers(radius + 14, 466 - radius)))
        if all(np.hypot(place[0] - x, place[1] - y) > 2 * radius + 10 for x, y in found):
            found.append(place)
        if len(found) == count:
            break
    return found


def _disks(rng: np.random.Generator) -> tuple[np.ndarray[Any, Any], int]:
    ground = _table(rng, (222, 226, 226))
    places = _places(rng, int(rng.integers(6, 17)), 38)
    for place in places:
        near, mask, middle = _around(ground, place, 70)
        radius = int(rng.integers(20, 38))
        cv2.circle(mask, middle, radius, 255, -1, cv2.LINE_AA)
        cv2.circle(mask, middle, radius // 3, 0, -1, cv2.LINE_AA)
        _lay(near, mask, (92, 84, 78))
    return ground, len(places)


def _plates(rng: np.random.Generator) -> tuple[np.ndarray[Any, Any], int]:
    """Two sheets of steel with a seam between them."""
    ground = _table(rng, (186, 184, 180))
    ground += cv2.GaussianBlur(rng.normal(0, 60, _SIZE), (0, 0), sigmaX=22, sigmaY=0.6)[..., None]
    middle = 240 + int(rng.integers(-20, 20))
    heat = np.exp(-(((np.arange(_SIZE[0]) - middle) / 46.0) ** 2))[:, None, None]
    ground *= 1 - heat * np.array((0.10, 0.20, 0.26))  # the steel is tinted where it was hot
    for x in range(0, _SIZE[1] + 10, 13):
        near, mask, at = _around(ground, (x, middle + int(rng.normal(0, 2.5))), 60)
        cv2.ellipse(mask, at, (17, 30 + int(rng.normal(0, 2))), 0, 0, 360, 255, -1, cv2.LINE_AA)
        _lay(near, mask, (164, 160, 154), 3)
    return ground, 1


def _label(rng: np.random.Generator) -> tuple[np.ndarray[Any, Any], int]:
    ground = _table(rng, (128, 158, 186))
    mask = np.zeros(_SIZE, np.uint8)
    cv2.rectangle(mask, (150, 90), (570, 390), 255, -1)
    _lay(ground, mask, (240, 243, 244), 3)
    x = 180
    while x < 535:
        width = int(rng.choice([2, 3, 5, 8]))
        cv2.rectangle(ground, (x, 120), (x + width, 270), (44, 40, 38), -1)
        x += width + int(rng.choice([3, 4, 7]))
    text = f"{rng.integers(1000, 9999)} {rng.integers(1000, 9999)}"
    cv2.putText(ground, text, (180, 345), cv2.FONT_HERSHEY_SIMPLEX, 1.5, (44, 40, 38), 3, cv2.LINE_AA)
    return cv2.GaussianBlur(ground, (0, 0), float(rng.choice([0.6, 0.9, 1.4]))), 1


def _film(rng: np.random.Generator) -> tuple[np.ndarray[Any, Any], int]:
    """A film that is thicker in some places."""
    clouds = cv2.GaussianBlur(rng.normal(0, 1, _SIZE), (0, 0), 46)
    clouds = (clouds - clouds.min()) / (clouds.max() - clouds.min())
    thick, thin = np.array((96, 104, 74)), np.array((186, 176, 148))
    return np.asarray(thick + (thin - thick) * clouds[..., None] + rng.normal(0, 2, _SIZE)[..., None]), 1


def _rings(rng: np.random.Generator) -> tuple[np.ndarray[Any, Any], int]:
    ground = _table(rng, (206, 214, 218))
    places = _places(rng, int(rng.integers(2, 5)), 96)
    for place in places:
        near, mask, middle = _around(ground, place, 130)
        turn, outer = int(rng.integers(0, 180)), int(rng.integers(62, 90))
        end = int(rng.choice([360, 360, 332]))
        cv2.ellipse(mask, middle, (outer, int(outer * rng.uniform(0.8, 1))), turn, 0, end, 255, 20, cv2.LINE_AA)
        _lay(near, mask, (52, 50, 48), 7)
    return ground, len(places)


_DRAWN = {
    "blob_detection": _disks,
    "edge_detection": _plates,
    "image_quality": _label,
    "histogram_analysis": _film,
    "contour_analysis": _rings,
}


@lru_cache(maxsize=len(_DRAWN) * VARIANTS)
def picture(processor: str, variant: int) -> tuple[bytes, int]:
    """Return a picture as JPEG, and how many parts are in it."""
    rng = np.random.default_rng([variant, *processor.encode()])
    image, count = _DRAWN[processor](rng)
    pixels = np.clip(image, 0, 255).astype(np.uint8)
    jpeg: bytes = cv2.imencode(".jpg", pixels, [cv2.IMWRITE_JPEG_QUALITY, 90])[1].tobytes()
    return jpeg, count


@lru_cache(maxsize=len(_DRAWN) * VARIANTS)
def marked(processor: str, variant: int) -> bytes:
    """Show in the picture what a processor found, as the overlay of a real one does."""
    image = cv2.imdecode(np.frombuffer(picture(processor, variant)[0], np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    if processor == "edge_detection":
        edges = cv2.Canny(cv2.GaussianBlur(gray, (0, 0), 1.2), 40, 110)
        image[cv2.dilate(edges, np.ones((2, 2), np.uint8)) > 0] = _EDGE
    else:
        dark = (cv2.GaussianBlur(gray, (0, 0), 1) < 128).astype(np.uint8)
        outlines, _ = cv2.findContours(dark, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for outline in outlines:
            (x, y), radius = cv2.minEnclosingCircle(outline)
            if radius > 12:
                cv2.circle(image, (round(x), round(y)), round(radius) + 5, _FOUND, 3, cv2.LINE_AA)
    png: bytes = cv2.imencode(".png", image)[1].tobytes()
    return png
