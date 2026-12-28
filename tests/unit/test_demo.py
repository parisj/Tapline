"""The demo is private unless asked."""

from __future__ import annotations

import time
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


def test_what_the_demo_measures_over_time_is_what_its_reports_say() -> None:
    client = demo.create_demo("data").test_client()

    metrics = client.get("/api/metrics?refresh=true&time_range=60&algorithm=edge_detection").get_json()["metrics"]
    newest = client.get("/api/files?processor=edge_detection&limit=50").get_json()["files"]
    report = next(file for file in newest if file["state"] == "done")["artifacts"][0]
    content = client.get(f"/api/artifacts/view/{report['bucket']}/{report['key']}").get_json()

    (density,) = (metric for metric in metrics if metric["metric_name"] == "edge_density")
    last = next(step for step in reversed(density["trend"]) if step["avg"] is not None)
    assert last["min"] <= content["data"]["edge_density"] <= last["max"]


def test_files_keep_coming_while_the_demo_runs() -> None:
    app = demo.create_demo("data")
    client = app.test_client()

    def newest() -> str:
        return client.get("/api/files?processor=blob_detection&limit=1").get_json()["files"][0]["at"]

    before = newest()
    # Blobs come in most minutes, and in ten of them for certain.
    app.extensions[demo.COMING_KEY].catch_up(time.time() + 600)
    time.sleep(2.1)  # An answer about files is kept for two seconds.

    assert newest() > before
    assert client.get("/api/audit/verify").status_code == 200


def test_the_large_demo_has_a_thousand_folders_and_the_problems_of_the_other_one() -> None:
    from tools.demo_facility import FACILITY, FAILING, LARGE, SILENT

    assert len(LARGE.folders) > 1000
    assert len({folder.key for folder in LARGE.folders}) == len(LARGE.folders)
    assert set(FACILITY.folders) < set(LARGE.folders)
    known = {folder.key for folder in LARGE.folders}
    assert {key for trouble in (FAILING, SILENT) for where in trouble.where for key in where} <= known


def test_the_figures_of_the_demo_add_up_whatever_period_is_asked_for() -> None:
    watched = demo.FACILITY.folders[:3]
    asked = demo.DemoPrometheus("data", "", watched)
    end = int(time.time())
    whole = sum(asked._amounts("completed", [one], [end], 7200)[0] for one in watched)
    earlier, later = asked._amounts("completed", list(watched), [end - 3600, end], 3600)

    assert earlier + later == whole
    minutes = range((end - 3600) // 60, end // 60)
    assert later == sum(demo.files_in(one, minute)[0] for one in watched for minute in minutes)
