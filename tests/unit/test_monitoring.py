"""Dashboards and alerts ask only for what the processes really report."""

from __future__ import annotations

import ast
import json
import re
from collections.abc import Iterator
from functools import cache
from pathlib import Path
from typing import NamedTuple

import pytest
import yaml
from prometheus_client.metrics import MetricWrapperBase

from src.observability import metrics

OBSERVABILITY = Path("observability")
DASHBOARDS = sorted(OBSERVABILITY.rglob("*.json"))
RULES = [
    rule
    for group in yaml.safe_load((OBSERVABILITY / "alerts.yml").read_text(encoding="utf-8"))["groups"]
    for rule in group["rules"]
]

# Prometheus reports its own alerts under this name, with these labels
OF_PROMETHEUS = {"ALERTS": {"alertname", "alertstate", "severity"}}
EVERY_SERIES = {"job", "instance"}


class Query(NamedTuple):
    where: str
    expression: str
    legend: str


def panels(container: dict) -> Iterator[dict]:
    for panel in container.get("panels", []):
        yield panel
        yield from panels(panel)


def queries() -> Iterator[Query]:
    for path in DASHBOARDS:
        for panel in panels(json.loads(path.read_text(encoding="utf-8"))):
            for target in panel.get("targets", []):
                yield Query(f"{path.stem}: {panel['title']}", target["expr"], target.get("legendFormat", ""))
    for rule in RULES:
        texts = " ".join(rule.get("annotations", {}).values())
        used = " ".join(re.findall(r"\$labels\.(\w+)", texts))
        yield Query(rule.get("alert") or rule["record"], rule["expr"], re.sub(r"(\w+)", r"{{\1}}", used))


ALL_QUERIES = list(queries())
each_query = pytest.mark.parametrize("query", ALL_QUERIES, ids=[query.where for query in ALL_QUERIES])

GROUPING = r"\b(?:by|without|on|ignoring|group_left|group_right)\s*\(([^)]*)\)"


def names_in(expression: str) -> set[str]:
    """The metrics an expression reads: every word that is no function, label, number or keyword."""
    bare = re.sub(r"\{[^}]*\}|\[[^\]]*\]", " ", re.sub(r'"[^"]*"', "", expression))
    bare = re.sub(GROUPING, " ", bare)
    words = re.findall(r"(?<![\w:])[a-zA-Z_:][\w:]*(?!\s*\(|[\w:])", bare)
    return set(words) - {"and", "or", "unless", "bool", "offset", "by", "on", "ignoring"}


def test_names_in_finds_metrics_only() -> None:
    expression = 'sum by (le, job) (rate(a_total{b="c d"}[5m] offset 10m)) > bool 1 or (x:y unless on (z) d) and e / 2'

    assert names_in(expression) == {"a_total", "x:y", "d", "e"}


def updated_constants() -> set[str]:
    """The names of the metric objects on which some code calls inc, dec, set, observe or info."""
    found = set()
    for path in Path("src").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
                continue
            if node.func.attr not in {"inc", "dec", "set", "observe", "info"}:
                continue
            of = node.func.value
            if isinstance(of, ast.Call) and isinstance(of.func, ast.Attribute) and of.func.attr == "labels":
                of = of.func.value
            if isinstance(of, ast.Name):
                found.add(of.id)
    return found


@cache
def reported() -> dict[str, set[str]]:
    """Every series the processes export and update, with its labels. Rules that record a series count as well."""
    updated = updated_constants()
    known: dict[str, set[str]] = dict(OF_PROMETHEUS)
    for constant, metric in vars(metrics).items():
        if isinstance(metric, MetricWrapperBase) and constant in updated:
            for family in metric.describe():
                endings = {"counter": ["_total"], "histogram": ["_bucket", "_sum", "_count"]}.get(family.type, [""])
                known |= {family.name + ending: set(metric._labelnames) for ending in endings}
                if family.type == "histogram":
                    known[f"{family.name}_bucket"] = {*metric._labelnames, "le"}
    return known | {rule["record"]: set() for rule in RULES if "record" in rule}


def test_a_metric_nobody_updates_does_not_count_as_reported() -> None:
    assert "tapline_tasks_failed_total" in reported()
    assert "tapline_kafka_consumer_lag" not in reported()


@each_query
def test_every_metric_is_exported_and_updated(query: Query) -> None:
    names = names_in(query.expression)

    assert names
    assert names <= set(reported())


@each_query
def test_every_label_exists(query: Query) -> None:
    known = reported()
    exist = EVERY_SERIES.union(*(known[name] for name in names_in(query.expression)))

    grouped = {label.strip() for labels in re.findall(GROUPING, query.expression) for label in labels.split(",")}
    shown = set(re.findall(r"\{\{\s*(\w+)\s*\}\}", query.legend))

    assert (grouped | shown) - {""} <= exist


@pytest.mark.parametrize("path", DASHBOARDS, ids=lambda path: path.stem)
def test_a_dashboard_uses_a_source_that_is_set_up(path: Path) -> None:
    sources = yaml.safe_load(
        (OBSERVABILITY / "grafana/provisioning/datasources/datasources.yml").read_text(encoding="utf-8")
    )
    dashboard = json.loads(path.read_text(encoding="utf-8"))

    used = {
        panel["datasource"]["uid"] for panel in panels(dashboard) if panel["type"] != "row" and "datasource" in panel
    }

    assert used
    assert used <= {source["uid"] for source in sources["datasources"]}


def test_every_dashboard_is_where_grafana_looks() -> None:
    [provider] = yaml.safe_load(
        (OBSERVABILITY / "grafana/provisioning/dashboards/dashboards.yml").read_text(encoding="utf-8")
    )["providers"]
    mounts = yaml.safe_load(Path("compose.yaml").read_text(encoding="utf-8"))["services"]["grafana"]["volumes"]
    inside = {mount.split(":")[1]: Path(mount.split(":")[0]) for mount in mounts}

    assert {path.parent for path in DASHBOARDS} == {inside[provider["options"]["path"]]}
