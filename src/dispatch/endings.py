"""Which files of a folder are processed: those with an ending its processor reads.

The route of a folder decides first, then what the processor declares, then the list for all folders.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Mapping

    from src.dispatch.dispatcher import DispatchPlan
    from src.dispatch.routes import LoadedRoute

ANY = "*"
UNFINISHED = ".tapline-part"  # a copy from another device that is still being written


def takes(name: str, endings: Collection[str]) -> bool:
    """Say whether a file is processed. ``*`` allows every ending, but never what is hidden or still being copied."""
    ending = os.path.splitext(name)[1].lower()  # noqa: PTH122  a Path for each of many files is slow
    if ANY in endings:
        return not name.startswith(".") and ending != UNFINISHED
    return ending in endings


def endings_of(route: LoadedRoute, declared: Iterable[str], usual: Iterable[str]) -> frozenset[str]:
    """Return the endings of one folder: from its route, its processor, or those that hold for all."""
    return frozenset(route.files or tuple(declared) or tuple(usual))


def endings_by_folder(
    routes: Mapping[str, LoadedRoute], plans: Mapping[str, DispatchPlan], usual: Iterable[str]
) -> dict[str, frozenset[str]]:
    """Return the endings of every folder that has a processor."""
    usual = tuple(usual)
    return {key: endings_of(route, plans[key].processor.files, usual) for key, route in routes.items()}
