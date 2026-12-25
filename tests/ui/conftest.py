"""Runs the demo in the background and opens it in a browser."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator

import pytest

pytest.importorskip("playwright", reason="needs the ui environment: pixi run -e ui test-ui")

from playwright.sync_api import Browser, Page, sync_playwright
from werkzeug.serving import make_server

from src.visualization import api_server
from src.visualization.middleware import rate_limiter
from tools.demo import create_demo
from tools.demo_facility import FEW, Station

Open = Callable[..., Page]


@pytest.fixture(scope="session")
def browser() -> Iterator[Browser]:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        yield browser
        browser.close()


@pytest.fixture(scope="session")
def address_of_server() -> Iterator[str]:
    server = make_server("127.0.0.1", 0, api_server.app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


@pytest.fixture
def open_page(browser: Browser, address_of_server: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[Open]:
    """Return open(address, state, width, scheme, prepare, stations).

    `prepare` gets the page before it loads. Any script error or blocked request fails the test.
    """
    monkeypatch.setattr(rate_limiter, "allow", lambda _key: True)
    contexts, problems = [], []

    def open_(
        address: str = "",
        state: str = "data",
        width: int = 1280,
        scheme: str = "light",
        prepare: Callable[[Page], None] | None = None,
        stations: tuple[Station, ...] = FEW,
    ) -> Page:
        create_demo(state, stations=stations)
        context = browser.new_context(viewport={"width": width, "height": 900}, color_scheme=scheme)
        contexts.append(context)
        page = context.new_page()
        page.on("pageerror", lambda error: problems.append(str(error)))
        page.on("console", lambda message: "Content Security Policy" in message.text and problems.append(message.text))
        page.on("request", lambda request: "127.0.0.1" in request.url or problems.append(request.url))
        if prepare:
            prepare(page)
        page.goto(f"{address_of_server}/{address}")
        page.locator("main h1").wait_for()
        page.get_by_text("Loading", exact=True).first.wait_for(state="detached")
        return page

    yield open_
    for context in contexts:
        for page in context.pages:
            page.unroute_all(behavior="ignoreErrors")  # A changed answer can still be on its way.
        context.close()
    assert problems == []
