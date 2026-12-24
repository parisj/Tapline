"""Reads the image a processor gets."""

from __future__ import annotations

import cv2
import numpy as np

_SHOWN = 16


class ImageError(ValueError):
    """The file is no image that can be read. It fails the task: a 0 would look like a measurement."""


def decode_image(image_bytes: bytes) -> np.ndarray:
    """Return an image as blue, green and red with 8 bits each.

    16 bits are scaled to 8, a grey image gets three equal channels, and transparency is left out.

    Raises:
        ImageError: When the file is empty, damaged, cut off or of a kind OpenCV does not know

    """
    if not image_bytes:
        msg = "The file is empty"
        raise ImageError(msg)
    begin = image_bytes[:_SHOWN]
    shown = repr(begin.decode()) if begin.isascii() and begin.decode().isprintable() else begin.hex(" ")
    msg = f"The image cannot be decoded: {len(image_bytes)} bytes that begin with {shown}"
    try:
        image = cv2.imdecode(np.frombuffer(image_bytes, np.uint8), cv2.IMREAD_COLOR)
    except cv2.error as error:  # for example more pixels than OpenCV allows
        reason = f"{msg}. {error.err}"
        raise ImageError(reason) from error
    if image is None:
        raise ImageError(msg)
    return image
