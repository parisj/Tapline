"""The traceability check: every acceptance criterion has a test, every reference exists."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from tools.traceability import check, main, matrix, parse_requirements, scan_tests

if TYPE_CHECKING:
    from pathlib import Path

REQUIREMENTS = """
# Requirements

### REQ-UI-1: Values are real

- **AC-UI-1.1** An unknown value is shown as unknown.
- **AC-UI-1.2** A stopped service is shown as down. *(open: service-status)*
"""


@pytest.fixture
def tests_dir(tmp_path: Path) -> Path:
    path = tmp_path / "tests"
    path.mkdir()
    return path


def write_python_test(tests_dir: Path, criterion: str) -> None:
    (tests_dir / "test_a.py").write_text(
        f'import pytest\n\n\n@pytest.mark.req("{criterion}")\ndef test_value() -> None:\n    assert True\n',
    )


def test_parses_criteria_with_their_requirement_and_open_task() -> None:
    first, second = parse_requirements(REQUIREMENTS)

    assert (first.id, first.requirement, first.open_task) == ("AC-UI-1.1", "REQ-UI-1", None)
    assert first.text == "An unknown value is shown as unknown."
    assert second.open_task == "service-status"
    assert second.text == "A stopped service is shown as down."


@pytest.mark.req("AC-DEV-1.1")
def test_covered_and_open_criteria_pass(tests_dir: Path) -> None:
    write_python_test(tests_dir, "AC-UI-1.1")

    assert check(parse_requirements(REQUIREMENTS), scan_tests(tests_dir)) == []


@pytest.mark.req("AC-DEV-1.1")
def test_criterion_without_test_is_reported(tests_dir: Path) -> None:
    problems = check(parse_requirements(REQUIREMENTS), scan_tests(tests_dir))

    assert problems == ["AC-UI-1.1 has no test and is not marked open"]


@pytest.mark.req("AC-DEV-1.2")
def test_reference_to_unknown_criterion_is_reported(tests_dir: Path) -> None:
    write_python_test(tests_dir, "AC-UI-9.9")

    problems = check(parse_requirements(REQUIREMENTS), scan_tests(tests_dir))

    assert "AC-UI-9.9 is cited by test_a.py::test_value but not defined" in problems


@pytest.mark.req("AC-DEV-1.2")
def test_open_criterion_with_a_test_is_reported(tests_dir: Path) -> None:
    write_python_test(tests_dir, "AC-UI-1.2")

    problems = check(parse_requirements(REQUIREMENTS), scan_tests(tests_dir))

    assert "AC-UI-1.2 is marked open but has a test: remove the open mark" in problems


def test_duplicate_and_misplaced_criteria_are_reported() -> None:
    ids = ["AC-UI-1.1", "AC-UI-1.1", "AC-UI-2.1"]
    text = "### REQ-UI-1: A\n" + "".join(f"- **{ac}** Text. *(open: a)*\n" for ac in ids)

    problems = check(parse_requirements(text), {})

    assert "AC-UI-1.1 is defined twice" in problems
    assert "AC-UI-2.1 is listed under REQ-UI-1" in problems


def test_reads_class_methods_and_several_criteria(tests_dir: Path) -> None:
    (tests_dir / "test_b.py").write_text(
        "import pytest\n\n\nclass TestB:\n"
        '    @pytest.mark.req("AC-UI-1.1", "AC-UI-1.2")\n    def test_x(self) -> None: ...\n',
    )

    assert scan_tests(tests_dir) == {
        "AC-UI-1.1": ["test_b.py::TestB::test_x"],
        "AC-UI-1.2": ["test_b.py::TestB::test_x"],
    }


def test_reads_criteria_from_javascript_test_titles(tests_dir: Path) -> None:
    (tests_dir / "format.test.js").write_text('test("shows a dash for null [AC-UI-1.1]", () => {});\n')

    assert scan_tests(tests_dir) == {"AC-UI-1.1": ["format.test.js::shows a dash for null"]}


def test_matrix_lists_tests_and_open_tasks(tests_dir: Path) -> None:
    write_python_test(tests_dir, "AC-UI-1.1")

    table = matrix(parse_requirements(REQUIREMENTS), scan_tests(tests_dir))

    assert "| AC-UI-1.1 | An unknown value is shown as unknown. | `test_a.py::test_value` |" in table
    assert "| AC-UI-1.2 | A stopped service is shown as down. | open: service-status |" in table


def test_exit_code_reports_problems(tmp_path: Path, tests_dir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    requirements = tmp_path / "requirements.md"
    requirements.write_text(REQUIREMENTS)

    assert main(["--requirements", str(requirements), "--tests", str(tests_dir)]) == 1
    assert "AC-UI-1.1 has no test" in capsys.readouterr().out

    write_python_test(tests_dir, "AC-UI-1.1")
    assert main(["--requirements", str(requirements), "--tests", str(tests_dir)]) == 0
