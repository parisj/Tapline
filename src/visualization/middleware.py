"""Middleware for rate limiting, compression and security headers."""

from __future__ import annotations

import threading
import time
from typing import TYPE_CHECKING

from flask import Response, jsonify, request

from src.utils.logging import get_logger
from src.visualization.compression import compress
from src.visualization.constants import (
    CLEANUP_CUTOFF_SECONDS,
    RATE_LIMIT_BUCKET_CAPACITY,
    RATE_LIMIT_TOKENS_PER_SEC,
)

if TYPE_CHECKING:
    from flask import Flask

logger = get_logger(__name__)

# Type alias for Flask route responses (single Response or Response with status code)
FlaskResponse = Response | tuple[Response, int]

_POLICY = (
    "default-src 'self'",
    "script-src 'self'",
    "style-src 'self'",
    "img-src 'self' data:",
    "object-src 'none'",
    "base-uri 'none'",
    "form-action 'none'",
    "frame-ancestors 'none'",
)


class RateLimiter:
    """Simple token bucket rate limiter for API protection.

    Each client (by IP) gets a bucket of tokens that refills at a constant rate.
    Each request consumes one token. If no tokens are available, the request
    is rate limited.
    """

    def __init__(
        self,
        rate: float = RATE_LIMIT_TOKENS_PER_SEC,
        capacity: int = RATE_LIMIT_BUCKET_CAPACITY,
        cleanup_interval: float = 60.0,
    ) -> None:
        """Initialize rate limiter.

        Args:
            rate: Tokens added per second (refill rate)
            capacity: Maximum tokens in bucket
            cleanup_interval: Seconds between old entry cleanup

        """
        self._rate = rate
        self._capacity = capacity
        self._cleanup_interval = cleanup_interval
        self._tokens: dict[str, tuple[float, float]] = {}  # key -> (tokens, last_update)
        self._lock = threading.Lock()
        self._last_cleanup = time.time()

    def allow(self, key: str) -> bool:
        """Check if request should be allowed.

        Args:
            key: Client identifier (typically IP address)

        Returns:
            True if request allowed, False if rate limited

        """
        with self._lock:
            now = time.time()

            # Periodic cleanup of old entries
            if now - self._last_cleanup > self._cleanup_interval:
                self._cleanup_old_entries(now)
                self._last_cleanup = now

            # Get or create bucket for this key
            tokens, last_update = self._tokens.get(key, (float(self._capacity), now))

            # Refill tokens based on time elapsed
            elapsed = now - last_update
            tokens = min(self._capacity, tokens + elapsed * self._rate)

            if tokens >= 1.0:
                self._tokens[key] = (tokens - 1.0, now)
                return True

            # Not enough tokens - rate limited
            self._tokens[key] = (tokens, now)
            return False

    def _cleanup_old_entries(self, now: float) -> None:
        """Remove entries that have been idle for a long time."""
        cutoff = now - CLEANUP_CUTOFF_SECONDS
        to_remove = [k for k, (_, last) in self._tokens.items() if last < cutoff]
        for k in to_remove:
            del self._tokens[k]


# Global rate limiter instance
rate_limiter = RateLimiter()


def register_middleware(app: Flask) -> None:
    """Register middleware on a Flask app.

    Args:
        app: Flask application instance

    """

    @app.before_request
    def check_rate_limit() -> FlaskResponse | None:
        """Apply rate limiting to API endpoints."""
        if request.path.startswith(("/api/", "/mcp")):
            client_ip = request.remote_addr or "unknown"
            if not rate_limiter.allow(client_ip):
                logger.warning("Rate limit exceeded for client: %s", client_ip)
                response = jsonify({"error": "Rate limit exceeded. Please slow down."})
                response.headers["Retry-After"] = "5"
                return response, 429
        return None

    @app.before_request
    def refuse_requests_of_other_pages() -> FlaskResponse | None:
        """Let only the dashboard's own page change something.

        Another website can make a browser send a request here, with the cookie. It cannot add a header of its own
        without asking first, and this server never allows it.
        """
        if request.method in {"GET", "HEAD", "OPTIONS"} or request.path == "/mcp":  # Programs bring a key instead.
            return None
        origin = request.headers.get("Sec-Fetch-Site", "same-origin")
        if request.headers.get("X-Requested-By") != "tapline" or origin != "same-origin" or not request.is_json:
            return jsonify({"error": "This request did not come from the dashboard"}), 403
        return None

    app.after_request(compress)

    @app.after_request
    def add_security_headers(response: Response) -> Response:
        """Add security and cache headers to all responses."""
        # Security headers (OWASP recommendations)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-XSS-Protection"] = "1; mode=block"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"

        # The page uses only its own files. A route may set a stricter policy for what it returns.
        response.headers.setdefault("Content-Security-Policy", "; ".join(_POLICY))

        # No-cache headers for API responses to prevent stale data
        if request.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-cache, no-store, must-revalidate")

        return response
