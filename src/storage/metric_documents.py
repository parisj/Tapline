"""Where the documents of the metrics are in the storage, and how one is written.

    <processor>/<version>/<metric>/<YYYY-MM-DD>/<HHMMSS>-<short hash>.json

The storage lists by prefix and in the order of the keys. So the metrics that exist are three levels of folders, one
metric is one prefix, and a time range is a few days below it. No document has to be read for any of that. What a list
of metrics shows is kept as metadata of the object as well, and MinIO returns it with the listing.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, NamedTuple
from urllib.parse import unquote_to_bytes

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from src.storage.minio_service import MinioStorageService

MIME = "application/json"
_METADATA = "facts"
_METADATA_HEADER = f"x-amz-meta-{_METADATA}"
_SUMMARY = ("count", "numeric_count", "sum", "min", "max")
_NUMBERS = ("aggregation_mask", "window_start_unix", "window_end_unix")

_SAFE = frozenset(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._-")
_EMPTY = "%"  # no name is encoded like this, because % is always followed by two digits
_CUT = "%-"  # neither is this
_MAX_PART = 200  # MinIO takes 255 characters between two slashes, S3 takes 1024 for the whole key
_KEPT_OF_LONG = 120

_OLD_FOLDER = re.compile(r"[0-9a-f]{2}")
_KEY = re.compile(r"(?P<prefix>[^/]+/[^/]+/[^/]+/)(?P<day>\d{4}-\d\d-\d\d)/\d{6}-[0-9a-f]+\.json")


class Metric(NamedTuple):
    """What identifies a metric. The names are free text."""

    processor: str
    version: str
    name: str

    @classmethod
    def of(cls, payload: Mapping[str, Any]) -> Metric:
        """Read the names in an event or a document. A name that is not text becomes text, a missing one a default."""
        return cls(
            _text(payload.get("processor_name"), "unknown"),
            _text(payload.get("processor_version"), "0.0.0"),
            _text(payload.get("metric_name"), "unknown"),
        )

    @property
    def prefix(self) -> str:
        """Where all documents of this metric are."""
        return "".join(f"{encode_part(part)}/" for part in self)


def _text(name: object, default: str) -> str:
    return default if name is None else str(name)


def encode_part(name: str) -> str:
    """Make a name safe between two slashes of a key. Different names stay different.

    Everything but letters, digits, dot, dash and underscore becomes %XX, as in a web address. So does a dot before
    another dot, because `..` has a meaning in paths, and the first of two characters that look like a folder of the
    old layout. A name that gets too long is cut and ends with its hash.
    """
    raw = name.encode("utf-8", "surrogatepass")
    if not raw:
        return _EMPTY
    encoded = "".join(chr(byte) if byte in _SAFE else f"%{byte:02X}" for byte in raw)
    encoded = re.sub(r"\.(?=\.)|^\.$", "%2E", encoded)
    if is_old_folder(encoded):
        encoded = f"%{raw[0]:02X}{encoded[1:]}"
    if len(encoded) > _MAX_PART:
        return f"{encoded[:_KEPT_OF_LONG]}{_CUT}{hashlib.sha256(raw).hexdigest()}"
    return encoded


def is_old_folder(name: str) -> bool:
    """Tell whether this is a folder of the layout before this one, in which keys were hashes: `ab/cd/<hash>`."""
    return _OLD_FOLDER.fullmatch(name) is not None


def decode_part(part: str) -> str | None:
    """Return the name that was encoded, or None if it was cut and only the document has all of it."""
    if part == _EMPTY:
        return ""
    if _CUT in part:
        return None
    return unquote_to_bytes(part).decode("utf-8", "surrogatepass")


def document_key(metric: Metric, window_start: float, identity: str) -> str:
    """Return the key of a document. The identity keeps the documents of one window apart."""
    digest = hashlib.sha256(identity.encode("utf-8", "surrogatepass")).hexdigest()[:12]
    return f"{metric.prefix}{place_in_time(window_start)}-{digest}.json"


def place_in_time(seconds: float) -> str:
    """Return the folder of the day and the time, which put the keys of a metric in order: `2026-01-31/235900`."""
    time = datetime(1970, 1, 1, tzinfo=UTC) + timedelta(seconds=math.floor(seconds))
    return f"{time.date().isoformat()}/{time:%H%M%S}"


def is_document_key(key: str) -> bool:
    """Tell whether a key belongs to this layout. Other objects may share the bucket."""
    return _KEY.fullmatch(key) is not None


def store_document(
    storage: MinioStorageService,
    bucket: str,
    metric: Metric,
    document: dict[str, Any],
    identity: str,
) -> str:
    """Write a document with a window and return its path. The same identity replaces the object.

    Args:
        storage: Where to write
        bucket: `aggregates` or `metric-values`, the names used in the code
        metric: What the document is about
        document: Its content, with `window_start_unix`
        identity: What tells it from other documents of the same metric and window

    """
    name = storage.buckets[bucket]
    key = document_key(metric, document["window_start_unix"], identity)
    data = json.dumps(document, allow_nan=False).encode()
    storage.store_with_key(data=data, bucket=name, key=key, mime=MIME, metadata=metadata_of(document))
    return f"{name}/{key}"


def by_station(values: Sequence[Any], stations: Sequence[str | None]) -> dict[str, dict[str, Any]]:
    """Sum up the values of a window for each station they came from. Values whose station is unknown are left out.

    Numbers have ``sum``, ``min`` and ``max``, names a ``tally``. Places are only counted.
    """
    found: dict[str, dict[str, Any]] = {}
    for value, station in zip(values, stations, strict=True):
        if station is None:
            continue
        own = found.setdefault(station, {"count": 0, "numeric_count": 0, "sum": 0.0, "min": None, "max": None})
        own["count"] += 1
        if isinstance(value, str):
            tally = own.setdefault("tally", {})
            tally[value] = tally.get(value, 0) + 1
        number = _number(value)
        if number is None:
            continue
        own["numeric_count"] += 1
        own["sum"] += number
        own["min"] = number if own["min"] is None else min(own["min"], number)
        own["max"] = number if own["max"] is None else max(own["max"], number)
    return found


def facts_of(document: Mapping[str, Any]) -> dict[str, Any]:
    """Return the few numbers of a document that a list of metrics and a time range need."""
    summary = document.get("summary")
    return {
        **{name: _number(document.get(name)) for name in _NUMBERS},
        "summary": {name: _number(summary[name]) for name in _SUMMARY if name in summary}
        if isinstance(summary, dict)
        else {},
    }


def metadata_of(document: Mapping[str, Any]) -> dict[str, str]:
    """Return the metadata to store with a document."""
    return {_METADATA: json.dumps(facts_of(document), separators=(",", ":"))}


def facts_in(metadata: Mapping[str, str]) -> dict[str, Any] | None:
    """Return the facts from the metadata in a listing, or None when the storage did not list them."""
    try:
        facts = json.loads(metadata[_METADATA_HEADER])
    except (KeyError, ValueError):
        return None
    return facts_of(facts) if isinstance(facts, dict) else None


def _number(value: object) -> float | None:
    try:
        return value if isinstance(value, int | float) and math.isfinite(value) else None
    except OverflowError:
        return None
