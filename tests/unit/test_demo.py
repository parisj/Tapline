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


def test_the_files_of_the_demo_are_the_ones_its_figures_count() -> None:
    client = demo.create_demo("data").test_client()

    figures = client.get("/api/overview?range=1h").get_json()
    end = figures["series"][-1]["time"]
    asked = f"/api/files?processor=edge_detection&since={end - 3600}&until={end}&limit=200"
    files = client.get(asked).get_json()["files"]

    edges = next(row for row in figures["processors"] if row["name"] == "edge_detection")
    assert [file["state"] for file in files].count("failed") == edges["failed"] > 0
    assert len(files) == edges["completed"] + edges["failed"]
    assert client.get(f"/api/files/{files[0]['task_id']}/picture").mimetype == "image/webp"
