"""Small previews of stored images, so that a page of results does not load the originals."""

from __future__ import annotations

import cv2
import numpy as np

MAX_SIDE = 360


def thumbnail(data: bytes) -> bytes | None:
    """Return the image as a small WebP, or None when the data is not an image that can be read."""
    encoded = np.frombuffer(data, np.uint8)
    if encoded.size == 0:
        return None
    try:
        image = cv2.imdecode(encoded, cv2.IMREAD_COLOR)
    except cv2.error:
        return None
    if image is None:
        return None
    height, width = image.shape[:2]
    scale = min(1.0, MAX_SIDE / max(height, width))
    size = (max(1, round(width * scale)), max(1, round(height * scale)))
    small = cv2.resize(image, size, interpolation=cv2.INTER_AREA)
    return cv2.imencode(".webp", small, [cv2.IMWRITE_WEBP_QUALITY, 82])[1].tobytes()
