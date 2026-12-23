"""Prepare stored files for the page: images and JSON. Other types can only be downloaded."""

from src.visualization.viewers.base import Viewer, ViewerResult
from src.visualization.viewers.registry import (
    ViewerRegistry,
    build_default_registry,
    get_default_viewer_registry,
)

__all__ = [
    "Viewer",
    "ViewerRegistry",
    "ViewerResult",
    "build_default_registry",
    "get_default_viewer_registry",
]
