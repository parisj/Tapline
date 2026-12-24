"""Runs the dashboard on waitress, a server made for production."""

from __future__ import annotations

import signal
from typing import TYPE_CHECKING, Any

from waitress.server import create_server  # type: ignore[import-untyped]  # its types are a package of their own

if TYPE_CHECKING:
    from types import FrameType

    from flask import Flask

# A page asks about eight things at once, and each can wait 5 s for a storage that hangs. One trial takes up to two
# minutes. A waiting thread costs next to nothing, so there are enough for a few of these and all others.
THREADS = 32
# A browser keeps up to six connections open, so the default of 100 would be used up by 16 readers.
_CONNECTIONS = 500
# The largest request the application accepts is one of an assistant with code, 512 KB. waitress stores what is larger
# before it asks the application, up to 1 GB, also for strangers.
MAX_BODY_BYTES = 1024 * 1024
IDLE_SECONDS = 120  # A connection with a running request is not idle, however long that takes.


def create(app: Flask, host: str, port: int, *, behind_proxy: bool = False, cleanup_seconds: int = 30) -> Any:  # noqa: ANN401  no types
    """Listen on an address. ``run()`` of what is returned answers requests until it is interrupted."""
    return create_server(
        app,
        host=host,
        port=port,
        threads=THREADS,
        connection_limit=_CONNECTIONS,
        asyncore_use_poll=True,  # select() cannot handle more than 1024 open files
        max_request_body_size=MAX_BODY_BYTES,
        channel_timeout=IDLE_SECONDS,
        cleanup_interval=cleanup_seconds,
        # waitress removes the headers of a proxy unless told. With one, trust_proxy() of the application reads them.
        clear_untrusted_proxy_headers=not behind_proxy,
    )


def serve(app: Flask, host: str, port: int, *, behind_proxy: bool = False) -> None:
    """Answer requests until SIGINT or SIGTERM. Requests that are running then have 5 seconds to finish."""
    server = create(app, host, port, behind_proxy=behind_proxy)
    signal.signal(signal.SIGTERM, _stop)
    server.run()


def _stop(_number: int, _frame: FrameType | None) -> None:
    raise SystemExit(0)  # As for SIGINT, waitress catches it and stops in order.
