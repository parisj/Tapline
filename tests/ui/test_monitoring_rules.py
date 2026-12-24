"""Alerts and dashboards, read by Prometheus itself."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

PROMTOOL = shutil.which("promtool")
pytestmark = pytest.mark.skipif(PROMTOOL is None and "CI" not in os.environ, reason="promtool is not installed")

DASHBOARDS = sorted(Path("observability/grafana/dashboards").glob("*.json"))


def promtool(*arguments: str | Path) -> None:
    run = subprocess.run([str(PROMTOOL), *map(str, arguments)], capture_output=True, text=True, check=False)

    assert run.returncode == 0, run.stdout + run.stderr


def test_the_configuration_is_valid() -> None:
    promtool("check", "config", "observability/prometheus.yml")


def test_the_alerts_fire_when_they_should() -> None:
    promtool("test", "rules", "observability/alerts.test.yml")


@pytest.mark.parametrize("path", DASHBOARDS, ids=lambda path: path.stem)
def test_prometheus_understands_every_query_of_a_dashboard(path: Path, tmp_path: Path) -> None:
    targets = [target for panel in json.loads(path.read_text())["panels"] for target in panel["targets"]]
    rules = [
        {"record": f"query_{number}", "expr": target["expr"].replace("$__rate_interval", "1m")}
        for number, target in enumerate(targets)
    ]
    rules_file = tmp_path / "rules.yml"
    rules_file.write_text(json.dumps({"groups": [{"name": "dashboard", "rules": rules}]}))  # JSON is valid YAML.

    assert rules
    promtool("check", "rules", rules_file)
