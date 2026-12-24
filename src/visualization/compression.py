"""Sends text compressed. Most of a page is text, and on a phone its size decides how long it takes."""

from __future__ import annotations

import gzip
from typing import TYPE_CHECKING

from flask import request

if TYPE_CHECKING:
    from flask import Response

_SMALLEST = 1000  # bytes. Less fits into one packet anyway.
_LEVEL = 5
_ALSO_TEXT = {"application/json", "image/svg+xml"}
# The length of a compressed answer can tell something about a secret in it (BREACH), so accounts and keys stay as they
# are.
_UNCOMPRESSED = "access"


def compress(response: Response) -> Response:
    """Compress an answer if the browser wants it and it is worth it."""
    kind = response.mimetype or ""
    is_text = kind.startswith("text/") or kind in _ALSO_TEXT
    if request.method != "GET" or response.status_code != 200 or not is_text or request.blueprint == _UNCOMPRESSED:
        return response
    response.vary.add("Accept-Encoding")
    if not request.accept_encodings["gzip"] or "Content-Encoding" in response.headers:
        return response
    if response.content_length is not None and response.content_length < _SMALLEST:
        return response
    response.direct_passthrough = False  # Files are otherwise sent without being read here.
    response.set_data(gzip.compress(response.get_data(), _LEVEL, mtime=0))
    response.headers["Content-Encoding"] = "gzip"
    response.headers.pop("Accept-Ranges", None)
    etag, _ = response.get_etag()
    if etag is not None:
        response.set_etag(etag, weak=True)  # The same content, but other bytes.
    return response
