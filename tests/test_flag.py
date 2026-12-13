"""Rule: always-true / always-false module-level flags in branches."""

from __future__ import annotations

from pathlib import Path

import pytest

from branchdust import scan


def test_false_flag_then_never_runs(make_project, tmp_path: Path) -> None:
    root = make_project(
        tmp_path,
        app_code="ENABLE_BETA = False\n\nif ENABLE_BETA:\n    pass\n",
    )
    report = scan(root)
    flag_findings = [f for f in report.findings if f.kind == "flag"]
    assert len(flag_findings) == 1
    assert "ENABLE_BETA" in flag_findings[0].message
    assert flag_findings[0].severity.name == "HIGH"


@pytest.mark.parametrize(
    "source",
    [
        "FLAG = False\ndef run(FLAG):\n    if FLAG:\n        pass\n",
        "FLAG = False\ndef run():\n    FLAG = True\n    if FLAG:\n        pass\n",
        "FLAG = False\nFLAG = input()\nif FLAG:\n    pass\n",
        "FLAG = False\nif input():\n    FLAG = True\nif FLAG:\n    pass\n",
        "if FLAG:\n    pass\nFLAG = False\n",
        "FLAG = False\ndel FLAG\nif FLAG:\n    pass\n",
        "FLAG = False\nfrom switches import *\nif FLAG:\n    pass\n",
        "FLAG = False\nwhile not FLAG:\n    FLAG = True\n",
        "FLAG = False\ntry:\n    pass\nexcept Exception as FLAG:\n    pass\n"
        "if FLAG:\n    pass\n",
    ],
)
def test_unproven_flag_is_skipped(make_project, tmp_path: Path, source: str) -> None:
    root = make_project(tmp_path, app_code=source)
    assert not [f for f in scan(root).findings if f.kind == "flag"]


def test_literal_flag_conditional_expression(make_project, tmp_path: Path) -> None:
    root = make_project(tmp_path, app_code="FLAG = True\nvalue = 1 if FLAG else 2\n")
    (finding,) = [f for f in scan(root).findings if f.kind == "flag"]
    assert finding.line == 2
    assert "else branch is unreachable" in finding.message
    assert finding.evidence == "`FLAG = True` (module-level assignment on line 1)"


def test_true_flag_with_else_else_unreachable(make_project, tmp_path: Path) -> None:
    root = make_project(
        tmp_path,
        app_code="ENABLE_BETA = True\n\nif ENABLE_BETA:\n    pass\nelse:\n    pass\n",
    )
    report = scan(root)
    flag_findings = [f for f in report.findings if f.kind == "flag"]
    assert len(flag_findings) == 1
    assert flag_findings[0].severity.name == "MEDIUM"
    assert "else branch is unreachable" in flag_findings[0].message


def test_true_flag_no_else_noop(make_project, tmp_path: Path) -> None:
    root = make_project(
        tmp_path,
        app_code="ENABLE_BETA = True\n\nif ENABLE_BETA:\n    pass\n",
    )
    report = scan(root)
    flag_findings = [f for f in report.findings if f.kind == "flag"]
    assert len(flag_findings) == 1
    assert "guard is a no-op" in flag_findings[0].message
    assert flag_findings[0].severity.name == "MEDIUM"


def test_not_negates_flag(make_project, tmp_path: Path) -> None:
    root = make_project(
        tmp_path,
        app_code="ENABLE_BETA = True\n\nif not ENABLE_BETA:\n    pass\n",
    )
    report = scan(root)
    # `not True` is effectively False -> then branch never runs
    flag_findings = [f for f in report.findings if f.kind == "flag"]
    assert len(flag_findings) == 1
    assert flag_findings[0].severity.name == "HIGH"
    assert "ENABLE_BETA" in flag_findings[0].message


def test_flag_not_in_branch_not_reported(make_project, tmp_path: Path) -> None:
    root = make_project(tmp_path, app_code="ENABLE_BETA = True\nx = ENABLE_BETA\n")
    report = scan(root)
    assert not [f for f in report.findings if f.kind == "flag"]


def test_while_loop_flag(make_project, tmp_path: Path) -> None:
    root = make_project(
        tmp_path,
        app_code="RUN = False\n\nwhile RUN:\n    pass\n",
    )
    report = scan(root)
    flag_findings = [f for f in report.findings if f.kind == "flag"]
    assert len(flag_findings) == 1
    assert flag_findings[0].severity.name == "HIGH"
