"""Made-up pictures for the demo: parts as a camera above a dark bench sees them, and what a processor finds in them."""

from __future__ import annotations

from functools import lru_cache
from typing import Any

import cv2
import numpy as np

VARIANTS = 8  # different pictures per processor
_SIZE = (480, 720)
# Colours are blue, green, red, as OpenCV has them.
_FOUND = (236, 198, 164)  # ice
_EDGE = (108, 152, 240)  # copper
_COLD = np.array((1.16, 1.02, 0.90))  # the lamp on the upper left
_WARM = np.array((74, 116, 176))  # and a weaker one on the lower right

Image = np.ndarray[Any, np.dtype[np.uint8]]
Ground = np.ndarray[Any, Any]


def _bench(rng: np.random.Generator, colour: tuple[int, int, int], grain: float = 1.5) -> Ground:
    """Return a ground with a pool of light on it that falls off towards the corners."""
    height, width = _SIZE
    y, x = np.mgrid[0:height, 0:width]
    far = np.hypot((x - 0.42 * width) / width, (y - 0.4 * height) / height)
    light = 0.42 + 0.95 * np.exp(-((far / 0.46) ** 2))
    return np.asarray(np.array(colour) * light[..., None] + rng.normal(0, grain, _SIZE)[..., None])


def _lay(ground: Ground, mask: Image, colour: tuple[int, int, int], height: float = 9) -> None:
    """Lay a part on the ground: its shadow, then a body that is cold towards the lamp and warm away from it."""
    shadow = cv2.GaussianBlur(np.roll(mask, (int(height * 0.8), int(height * 0.7)), (0, 1)), (0, 0), height * 0.7)
    ground *= 1 - 0.7 * (shadow[..., None] / 255.0)
    depth = cv2.GaussianBlur(mask, (0, 0), 3.2).astype(np.float64)
    slope = (cv2.Sobel(depth, cv2.CV_64F, 1, 0) + cv2.Sobel(depth, cv2.CV_64F, 0, 1)) / 255.0
    lit, away = np.clip(slope, 0, 1)[..., None], np.clip(-slope, 0, 1)[..., None]
    part = np.array(colour) * (1 + 1.5 * lit * _COLD - 0.55 * away) + _WARM * np.clip(away - 0.12, 0, 1) * 0.9
    alpha = (cv2.GaussianBlur(mask, (0, 0), 0.8) / 255.0)[..., None]
    ground[:] = ground * (1 - alpha) + part * alpha


def _around(ground: Ground, at: tuple[int, int], reach: int) -> tuple[Any, Image, tuple[int, int]]:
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


def _washers(rng: np.random.Generator, variant: int) -> tuple[Ground, int]:
    ground = _bench(rng, (44, 37, 32))
    places = _places(rng, 5 + variant, 42)
    for place in places:
        near, mask, middle = _around(ground, place, 80)
        radius = int(rng.integers(24, 42))
        cv2.circle(mask, middle, radius, 255, -1, cv2.LINE_AA)
        cv2.circle(mask, middle, int(radius * 0.42), 0, -1, cv2.LINE_AA)
        _lay(near, mask, (138, 124, 114))
    return ground, len(places)


def _plates(rng: np.random.Generator, _: int) -> tuple[Ground, int]:
    """Two sheets of steel with a seam between them."""
    ground = _bench(rng, (92, 80, 70))
    ground += cv2.GaussianBlur(rng.normal(0, 60, _SIZE), (0, 0), sigmaX=24, sigmaY=0.6)[..., None]
    middle = 240 + int(rng.integers(-20, 20))
    heat = np.exp(-(((np.arange(_SIZE[0]) - middle) / 62.0) ** 2))[:, None, None]
    ground *= 1 + heat * np.array((-0.34, -0.08, 0.34))  # the steel is tinted where it was hot
    for x in range(0, _SIZE[1] + 10, 13):
        near, mask, at = _around(ground, (x, middle + int(rng.normal(0, 2.5))), 60)
        cv2.ellipse(mask, at, (17, 32 + int(rng.normal(0, 2))), 0, 0, 360, 255, -1, cv2.LINE_AA)
        _lay(near, mask, (126, 114, 106), 4)
    return ground, 1


def _label(rng: np.random.Generator, _: int) -> tuple[Ground, int]:
    ground = _bench(rng, (52, 70, 92), 2.5)
    mask = np.zeros(_SIZE, np.uint8)
    cv2.rectangle(mask, (150, 90), (570, 390), 255, -1)
    _lay(ground, mask, (186, 190, 190), 6)
    ink = (34, 30, 28)
    x = 180
    while x < 535:
        width = int(rng.choice([2, 3, 5, 8]))
        cv2.rectangle(ground, (x, 120), (x + width, 270), ink, -1)
        x += width + int(rng.choice([3, 4, 7]))
    text = f"{rng.integers(1000, 9999)} {rng.integers(1000, 9999)}"
    cv2.putText(ground, text, (180, 345), cv2.FONT_HERSHEY_SIMPLEX, 1.5, ink, 3, cv2.LINE_AA)
    return cv2.GaussianBlur(ground, (0, 0), float(rng.choice([0.6, 0.9, 1.4]))), 1


def _film(rng: np.random.Generator, _: int) -> tuple[Ground, int]:
    """A film that is thicker in some places, with light behind it."""
    clouds = cv2.GaussianBlur(rng.normal(0, 1, _SIZE), (0, 0), sigmaX=90, sigmaY=30)
    clouds = (clouds - clouds.min()) / (clouds.max() - clouds.min())
    thick, thin = np.array((52, 34, 24)), np.array((176, 146, 122))
    glow = np.clip(clouds - 0.72, 0, 1)[..., None] * np.array((10, 90, 170))
    return np.asarray(
        thick + (thin - thick) * clouds[..., None] ** 1.4 + glow + rng.normal(0, 1.6, _SIZE)[..., None]
    ), 1


def _rings(rng: np.random.Generator, _: int) -> tuple[Ground, int]:
    ground = _bench(rng, (58, 52, 48))
    places = _places(rng, int(rng.integers(2, 5)), 96)
    for place in places:
        near, mask, middle = _around(ground, place, 130)
        turn, outer = int(rng.integers(0, 180)), int(rng.integers(62, 90))
        end = int(rng.choice([360, 360, 332]))
        cv2.ellipse(mask, middle, (outer, int(outer * rng.uniform(0.8, 1))), turn, 0, end, 255, 20, cv2.LINE_AA)
        _lay(near, mask, (96, 126, 178), 8)
    return ground, len(places)


_DRAWN = {
    "blob_detection": _washers,
    "edge_detection": _plates,
    "image_quality": _label,
    "histogram_analysis": _film,
    "contour_analysis": _rings,
}
_LINE = 3
_AT_THE_SIDE = 14  # where the picture ends and not the seam


@lru_cache(maxsize=len(_DRAWN) * VARIANTS)
def _drawn(processor: str, variant: int) -> tuple[Image, int, Image]:
    """Return the picture, how many parts are in it, and where they are."""
    rng = np.random.default_rng([variant, *processor.encode()])
    image, count = _DRAWN[processor](rng, variant)
    pixels = np.clip(image, 0, 255).astype(np.uint8)
    gray = cv2.cvtColor(pixels, cv2.COLOR_BGR2GRAY)
    return pixels, count, cv2.GaussianBlur(gray, (0, 0), 1.2).astype(np.uint8)


@lru_cache(maxsize=len(_DRAWN) * VARIANTS)
def picture(processor: str, variant: int) -> tuple[bytes, int]:
    """Return a picture as JPEG, and how many parts are in it."""
    pixels, count, _ = _drawn(processor, variant)
    jpeg: bytes = cv2.imencode(".jpg", pixels, [cv2.IMWRITE_JPEG_QUALITY, 92])[1].tobytes()
    return jpeg, count


@lru_cache(maxsize=len(_DRAWN) * VARIANTS)
def marked(processor: str, variant: int) -> bytes:
    """Show in the picture what a processor found, as the overlay of a real one does."""
    pixels, _, smooth = _drawn(processor, variant)
    image = pixels.copy()
    if processor == "edge_detection":
        body = cv2.morphologyEx(cv2.Canny(smooth, 30, 80), cv2.MORPH_CLOSE, np.ones((9, 19), np.uint8))
        outlines, _ = cv2.findContours(body, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        cv2.drawContours(image, [max(outlines, key=cv2.contourArea)], -1, _EDGE, _LINE, cv2.LINE_AA)
        image[:, :_AT_THE_SIDE], image[:, -_AT_THE_SIDE:] = pixels[:, :_AT_THE_SIDE], pixels[:, -_AT_THE_SIDE:]
    else:
        bright = (smooth > 84).astype(np.uint8)
        whole = cv2.morphologyEx(bright, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
        outlines, _ = cv2.findContours(whole, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for outline in outlines:
            (x, y), radius = cv2.minEnclosingCircle(outline)
            if radius <= 15:
                continue
            if processor == "contour_analysis":
                cv2.drawContours(image, [cv2.convexHull(outline)], -1, _FOUND, _LINE, cv2.LINE_AA)
            else:
                cv2.circle(image, (round(x), round(y)), round(radius) + 5, _FOUND, _LINE, cv2.LINE_AA)
    png: bytes = cv2.imencode(".png", image)[1].tobytes()
    return png
