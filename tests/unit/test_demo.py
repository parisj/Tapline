"""The demo is private unless asked."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from flask import Flask

from tools import demo


@pytest.mark.parametrize(("arguments", "host"), [([], "127.0.0.1"), (["--host", "192.0.2.7"], "192.0.2.7")])
def test_demo_listens_on_the_local_machine_unless_told_otherwise(arguments: list[str], host: str) -> None:
    with patch.object(demo, "serve") as serve, patch.object(demo, "create_demo", return_value=Flask("demo")):
        demo.main(arguments)

    assert serve.call_args.args[1] == host


def test_everybody_may_look_at_the_demo_on_every_address() -> None:
    client = demo.create_demo("empty").test_client()

    assert client.get("/api/session").get_json()["needs_sign_in"] is False
    assert client.get("/api/setup").status_code == 200
