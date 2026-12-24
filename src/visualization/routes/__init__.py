"""Route blueprints for the Tapline dashboard API."""

from src.visualization.routes.access import access_bp
from src.visualization.routes.artifacts import artifacts_bp
from src.visualization.routes.audit import audit_bp
from src.visualization.routes.files import files_bp
from src.visualization.routes.integrity import integrity_bp
from src.visualization.routes.mcp import mcp_bp
from src.visualization.routes.metrics import metrics_bp
from src.visualization.routes.pipeline import pipeline_bp

__all__ = [
    "access_bp",
    "artifacts_bp",
    "audit_bp",
    "files_bp",
    "integrity_bp",
    "mcp_bp",
    "metrics_bp",
    "pipeline_bp",
]
