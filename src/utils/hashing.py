from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path


def compute_fingerprint(path: Path) -> str:
    """Compute a fast dedup fingerprint (NOT a content hash).

    Uses path + size + mtime_ns.
    """
    st = path.stat()
    payload = f"{path.resolve()}|{st.st_size}|{int(st.st_mtime_ns)}".encode("utf-8", "surrogateescape")
    return hashlib.sha256(payload).hexdigest()
