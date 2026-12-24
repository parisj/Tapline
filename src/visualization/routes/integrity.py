"""Whether what is stored is still what was written: the history of events, the files and the log of changes.

Each part answers for itself, so a storage that is away does not hide what is known about the rest.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields
from typing import TYPE_CHECKING, Any, cast

from flask import Blueprint, Response, current_app, jsonify

from src.audit import check, files
from src.utils.logging import get_logger
from src.visualization.routes.access import ACCESS_KEY

if TYPE_CHECKING:
    from collections.abc import Callable

    from src.access.journal import Journal
    from src.audit.check import LogCheck
    from src.audit.files import FileCheck

logger = get_logger(__name__)

INTEGRITY_KEY = "tapline.integrity"

integrity_bp = Blueprint("integrity", __name__, url_prefix="/api")


@dataclass(frozen=True)
class IntegrityServices:
    """The checks of the storage. The application puts them into ``app.extensions`` once the storage has answered."""

    events: LogCheck
    files: FileCheck


@integrity_bp.get("/integrity")
def integrity() -> Response:
    """Check for a few seconds and return what is known so far."""
    return jsonify(integrity_of(current_app.extensions[ACCESS_KEY].journal))


def integrity_of(journal: Journal) -> dict[str, Any]:
    """Return the three parts. A part that is not completely checked is never called valid."""
    services = cast("IntegrityServices | None", current_app.extensions.get(INTEGRITY_KEY))
    return {
        "events": _part(services.events.run if services else None, check.Result),
        "files": _part(services.files.run if services else None, files.FilesResult),
        "changes": asdict(journal.verify()),
    }


def _part(run: Callable[[], Any] | None, kind: type) -> dict[str, Any]:
    """Return the result of a check, or the same fields without values when it cannot say anything."""
    if run is not None:
        try:
            return asdict(run())
        except Exception:  # The storage raises many kinds. Whatever it is, the other parts must still answer.
            logger.exception("A check of the stored data failed")
    lists: dict[str, list[Any]] = {field.name: [] for field in fields(kind) if field.name in {"problems", "recent"}}
    return {**dict.fromkeys(field.name for field in fields(kind)), **lists, "status": "unknown"}
