"""Small previews of stored images, so that a page of results does not load the originals."""

from __future__ import annotations

import struct
import threading

import cv2
import numpy as np

MAX_SIDE = 360
# The longest side of a picture by the name of its size. Medium fills the width of a phone with a sharp screen.
SIDES = {"small": MAX_SIDE, "medium": 960, "large": 1440}
MAX_PIXELS = 50_000_000

# A decoded image takes 3 bytes per pixel. One at a time keeps that at 150 MB, however many readers there are.
_decoding = threading.Lock()


def thumbnail(data: bytes, side: int = MAX_SIDE) -> bytes | None:
    """Return a PNG or JPEG as a small WebP, or None when it is something else, damaged or too large."""
    size = _size(data)
    if size is None or size[0] * size[1] > MAX_PIXELS:
        return None
    with _decoding:
        image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        return None
    height, width = image.shape[:2]
    scale = min(1.0, side / max(height, width))
    target = (max(1, round(width * scale)), max(1, round(height * scale)))
    small = cv2.resize(image, target, interpolation=cv2.INTER_AREA)
    return cv2.imencode(".webp", small, [cv2.IMWRITE_WEBP_QUALITY, 82])[1].tobytes()


def _size(data: bytes) -> tuple[int, int] | None:
    """Read width and height from the header. A small file can decode to gigabytes, so this comes first."""
    if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24:
        width, height = struct.unpack(">II", data[16:24])
        return width, height
    if data[:2] != b"\xff\xd8":
        return None
    at = 2
    while at + 9 <= len(data) and data[at] == 0xFF:
        marker = data[at + 1]
        is_frame = 0xC0 <= marker <= 0xCF and marker not in {0xC4, 0xC8, 0xCC}
        if is_frame:
            height, width = struct.unpack(">HH", data[at + 5 : at + 9])
            return width, height
        at += 2 + struct.unpack(">H", data[at + 2 : at + 4])[0]
    return None
