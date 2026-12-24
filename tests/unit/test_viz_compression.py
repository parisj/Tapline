"""Tests for what the dashboard sends compressed, and how the page loads its files."""

from __future__ import annotations

import gzip
import re
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from flask import Blueprint, Flask, Response, jsonify

from src.visualization.middleware import register_middleware

if TYPE_CHECKING:
    from flask.testing import FlaskClient

STATIC = Path("src/visualization/static")
GZIP = {"Accept-Encoding": "gzip, br"}
LONG = {"values": list(range(1000))}


@pytest.fixture
def client() -> FlaskClient:
    app = Flask(__name__, static_folder=str(STATIC.resolve()))
    register_middleware(app)
    access = Blueprint("access", __name__)
    access.add_url_rule("/api/keys", "keys", lambda: jsonify(LONG))
    app.register_blueprint(access)
    app.add_url_rule("/api/metrics", "metrics", lambda: jsonify(LONG))
    app.add_url_rule("/api/small", "small", lambda: jsonify({"a": 1}))
    app.add_url_rule("/api/image", "image", lambda: Response(b"\x89PNG" * 1000, mimetype="image/png"))
    app.add_url_rule("/api/broken", "broken", lambda: (jsonify(LONG), 500))
    return app.test_client()


def test_a_long_answer_is_compressed_and_the_same(client: FlaskClient) -> None:
    plain, packed = client.get("/api/metrics"), client.get("/api/metrics", headers=GZIP)

    assert "Content-Encoding" not in plain.headers
    assert packed.headers["Content-Encoding"] == "gzip"
    assert gzip.decompress(packed.data) == plain.data
    assert int(packed.headers["Content-Length"]) == len(packed.data) < len(plain.data) / 2
    assert plain.headers["Vary"] == packed.headers["Vary"] == "Accept-Encoding"


@pytest.mark.parametrize("path", ["/api/keys", "/api/small", "/api/image", "/api/broken"])
def test_what_is_secret_short_packed_already_or_an_error_is_sent_as_it_is(client: FlaskClient, path: str) -> None:
    assert "Content-Encoding" not in client.get(path, headers=GZIP).headers


def test_a_browser_that_refuses_gzip_gets_none(client: FlaskClient) -> None:
    assert "Content-Encoding" not in client.get("/api/metrics", headers={"Accept-Encoding": "gzip;q=0"}).headers


def test_files_of_the_page_are_compressed_and_not_sent_again_when_they_are_the_same(client: FlaskClient) -> None:
    first = client.get("/static/css/app.css", headers=GZIP)

    assert gzip.decompress(first.data) == (STATIC / "css/app.css").read_bytes()
    again = client.get("/static/css/app.css", headers={**GZIP, "If-None-Match": first.headers["ETag"]})
    assert (again.status_code, again.data) == (304, b"")


def test_the_page_names_all_its_modules_so_that_they_load_at_the_same_time() -> None:
    """Otherwise the browser learns about a module only from the one that imports it, one trip after the other."""
    page = (STATIC / "index.html").read_text()

    named = re.findall(r'<link rel="modulepreload" href="/static/(.+?)">', page)
    modules = {str(path.relative_to(STATIC)) for path in (STATIC / "js").rglob("*.js")}
    assert sorted(named) == sorted(modules - {"js/main.js"})
