"""Check that every acceptance criterion is covered by a test, and every cited criterion exists.

Criteria live in ``docs/requirements.md``. A Python test cites them with ``@pytest.mark.req("AC-UI-1.1")``, a
JavaScript test with ``[AC-UI-1.1]`` in its title. A criterion nobody has built yet is marked
``*(open: task-key)*``.

Run with: pixi run trace            (exit code 1 when something is missing)
Or:       pixi run trace --matrix   (print the table criterion -> tests)
"""

from __future__ import annotations

import argparse
import ast
import re
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

_REQUIREMENT = re.compile(r"^### (REQ-[A-Z]+-\d+):")
_CRITERION = re.compile(r"^- \*\*(AC-[A-Z]+-\d+\.\d+)\*\* (.+?)(?: \*\(open: ([\w-]+)\)\*)?$")
_JS_TITLE = re.compile(r"""\b(?:test|it)\(\s*(["'`])(.+?)\1""")
_JS_CITATION = re.compile(r"\[(AC-[A-Z]+-\d+\.\d+)\]")

Citations = dict[str, list[str]]


@dataclass(frozen=True)
class Criterion:
    """One acceptance criterion from the requirements document."""

    id: str
    requirement: str
    text: str
    open_task: str | None


def parse_requirements(text: str) -> list[Criterion]:
    """Read the criteria of every requirement, in document order."""
    criteria: list[Criterion] = []
    requirement = ""
    for line in text.splitlines():
        if heading := _REQUIREMENT.match(line):
            requirement = heading.group(1)
        elif item := _CRITERION.match(line):
            criteria.append(Criterion(item.group(1), requirement, item.group(2), item.group(3)))
    return criteria


def scan_tests(root: Path) -> Citations:
    """Map each cited criterion to the tests that cite it."""
    citations: defaultdict[str, list[str]] = defaultdict(list)
    for path in sorted(root.rglob("test_*.py")):
        for name, criterion in _python_citations(ast.parse(path.read_text(encoding="utf-8"))):
            citations[criterion].append(f"{path.relative_to(root)}::{name}")
    for path in sorted(root.rglob("*.test.js")):
        for match in _JS_TITLE.finditer(path.read_text(encoding="utf-8")):
            title = match.group(2)
            for criterion in _JS_CITATION.findall(title):
                citations[criterion].append(f"{path.relative_to(root)}::{_JS_CITATION.sub('', title).strip()}")
    return dict(citations)


def _python_citations(node: ast.AST, prefix: str = "") -> Iterator[tuple[str, str]]:
    for child in ast.iter_child_nodes(node):
        if not isinstance(child, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        name = f"{prefix}{child.name}"
        for decorator in child.decorator_list:
            if isinstance(decorator, ast.Call) and ast.unparse(decorator.func) == "pytest.mark.req":
                for arg in decorator.args:
                    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                        yield name, arg.value
        yield from _python_citations(child, f"{name}::")


def check(criteria: Sequence[Criterion], citations: Citations) -> list[str]:
    """Return one line per problem; an empty list means the trace is complete."""
    problems: list[str] = []
    seen: set[str] = set()
    for criterion in criteria:
        if criterion.id in seen:
            problems.append(f"{criterion.id} is defined twice")
        seen.add(criterion.id)
        if criterion.id.rsplit(".", 1)[0] != criterion.requirement.replace("REQ-", "AC-", 1):
            problems.append(f"{criterion.id} is listed under {criterion.requirement or 'no requirement'}")
        if criterion.open_task and criterion.id in citations:
            problems.append(f"{criterion.id} is marked open but has a test: remove the open mark")
        if not criterion.open_task and criterion.id not in citations:
            problems.append(f"{criterion.id} has no test and is not marked open")
    problems += [
        f"{criterion} is cited by {', '.join(tests)} but not defined"
        for criterion, tests in citations.items()
        if criterion not in seen
    ]
    return problems


def matrix(criteria: Sequence[Criterion], citations: Citations) -> str:
    """Render the trace as a Markdown table."""
    rows = ["| Criterion | Text | Tests |", "|---|---|---|"]
    for criterion in criteria:
        tests = ", ".join(f"`{test}`" for test in citations.get(criterion.id, []))
        rows.append(f"| {criterion.id} | {criterion.text} | {tests or f'open: {criterion.open_task}'} |")
    return "\n".join(rows)


def main(argv: Sequence[str] | None = None) -> int:
    """Run the check from the command line."""
    parser = argparse.ArgumentParser(description="Check requirements against tests.")
    parser.add_argument("--requirements", type=Path, default=Path("docs/requirements.md"))
    parser.add_argument("--tests", type=Path, default=Path("tests"))
    parser.add_argument("--matrix", action="store_true", help="print the table criterion -> tests")
    args = parser.parse_args(argv)

    criteria = parse_requirements(args.requirements.read_text(encoding="utf-8"))
    citations = scan_tests(args.tests)
    problems = check(criteria, citations)
    if args.matrix:
        sys.stdout.write(matrix(criteria, citations) + "\n")
    still_open = sum(1 for criterion in criteria if criterion.open_task)
    summary = f"{len(criteria)} criteria, {still_open} open, {len(problems)} problems"
    sys.stdout.write("\n".join([*problems, summary]) + "\n")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
