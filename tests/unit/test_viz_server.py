"""The production server in front of the application, over real connections."""

from __future__ import annotations

import http.client
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor

import pytest
from flask import Flask, jsonify, request

from src.visualization import server as server_module
from src.visualization.api_server import trust_proxy
from src.visualization.server import MAX_BODY_BYTES, THREADS, create

Start = Callable[..., int]


@pytest.fixture
def app() -> Flask:
    app = Flask(__name__)

    @app.route("/who", methods=["GET", "POST"])
    def who() -> object:
        return jsonify({"address": request.remote_addr, "https": request.is_secure})

    return app


@pytest.fixture
def start() -> Iterator[Start]:
    """Return start(app, **options): the port where it answers."""
    running = []

    def start_(app: Flask, **options: bool) -> int:
        server = create(app, "127.0.0.1", 0, **options)
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        running.append((server, thread))
        return server.effective_port

    yield start_
    for server, thread in running:
        server.task_dispatcher.shutdown(timeout=1)
        server.close()
        thread.join(timeout=3)


def ask(port: int, method: str = "GET", path: str = "/who", **options: object) -> tuple[int, bytes]:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        connection.request(method, path, **options)
        answer = connection.getresponse()
        return answer.status, answer.read()
    finally:
        connection.close()


FORWARDED = {"X-Forwarded-For": "192.0.2.9", "X-Forwarded-Proto": "https"}


class TestAddressOfTheReader:
    """The limits for signing in count per address."""

    def test_one_proxy_names_the_reader(self, app: Flask, start: Start) -> None:
        trust_proxy(app)

        _, body = ask(start(app, behind_proxy=True), headers=FORWARDED)

        assert app.json.loads(body) == {"address": "192.0.2.9", "https": True}

    def test_a_reader_cannot_pass_the_proxy_with_an_address_of_their_own(self, app: Flask, start: Start) -> None:
        trust_proxy(app)
        headers = {**FORWARDED, "X-Forwarded-For": "198.51.100.1, 192.0.2.9"}

        _, body = ask(start(app, behind_proxy=True), headers=headers)

        assert app.json.loads(body)["address"] == "192.0.2.9"

    def test_without_a_proxy_nobody_can_pretend(self, app: Flask, start: Start) -> None:
        _, body = ask(start(app), headers=FORWARDED)

        assert app.json.loads(body) == {"address": "127.0.0.1", "https": False}


class TestSlowRequests:
    def test_a_few_do_not_block_the_others(self, app: Flask, start: Start) -> None:
        release = threading.Event()

        @app.get("/slow")
        def slow() -> str:
            release.wait(10)
            return "done"

        port = start(app)
        with ThreadPoolExecutor(THREADS - 1) as pool:
            waiting = [pool.submit(ask, port, "GET", "/slow") for _ in range(THREADS - 1)]
            time.sleep(0.3)
            started = time.monotonic()
            assert ask(port)[0] == 200
            assert time.monotonic() - started < 1
            release.set()
            assert {future.result() for future in waiting} == {(200, b"done")}

    def test_a_request_may_take_longer_than_an_idle_connection_stays_open(
        self, app: Flask, start: Start, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A trial takes up to two minutes, which is as long as an idle connection is kept."""
        monkeypatch.setattr(server_module, "IDLE_SECONDS", 1)

        @app.post("/trial")
        def trial() -> str:
            time.sleep(3.5)
            return "compared"

        port = start(app, cleanup_seconds=1)
        assert ask(port, "POST", "/trial", body=b"{}") == (200, b"compared")


class TestSize:
    def test_a_huge_request_is_refused_before_it_is_received(self, app: Flask, start: Start) -> None:
        headers = {"Content-Length": str(MAX_BODY_BYTES + 1)}
        with socket.create_connection(("127.0.0.1", start(app)), timeout=5) as connection:
            lines = "".join(f"{name}: {value}\r\n" for name, value in headers.items())
            connection.sendall(f"POST /who HTTP/1.1\r\nHost: x\r\n{lines}\r\n".encode())

            assert b" 413 " in connection.recv(200)


PROGRAM = """
import signal, sys, time
from flask import Flask
from src.visualization.server import serve

app = Flask("x")

@app.get("/")
def index():
    return "up"

@app.get("/slow")
def slow():
    print("working", flush=True)
    time.sleep(1.5)
    return "finished"

# A shell lets what it starts in the background ignore SIGINT, and then these tests too.
signal.signal(signal.SIGINT, signal.default_int_handler)
serve(app, "127.0.0.1", int(sys.argv[1]))
print("stopped", flush=True)
"""


@pytest.mark.parametrize("number", [signal.SIGTERM, signal.SIGINT])
def test_a_signal_lets_running_requests_finish_and_ends_the_process(number: signal.Signals) -> None:
    with socket.create_server(("127.0.0.1", 0)) as free:
        port = free.getsockname()[1]
    process = subprocess.Popen(
        [sys.executable, "-c", PROGRAM, str(port)], stdout=subprocess.PIPE, text=True, env={**os.environ}
    )
    try:
        for _ in range(100):
            try:
                assert ask(port, path="/") == (200, b"up")
                break
            except ConnectionRefusedError:
                time.sleep(0.1)
        with ThreadPoolExecutor(1) as pool:
            running = pool.submit(ask, port, "GET", "/slow")
            assert process.stdout.readline() == "working\n"
            process.send_signal(number)
            assert running.result(timeout=10) == (200, b"finished")
        assert process.wait(timeout=10) == 0
        assert process.stdout.read() == "stopped\n"
    finally:
        process.kill()
        process.wait()
        process.stdout.close()


def test_a_port_in_use_is_an_error(app: Flask) -> None:
    with socket.create_server(("127.0.0.1", 0)) as taken, pytest.raises(OSError, match="in use"):
        create(app, "127.0.0.1", taken.getsockname()[1])
