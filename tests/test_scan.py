"""Contract tests for ``scan`` and the public report shape."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from branchdust import Finding, Report, Severity, rules, scan
from branchdust.cli import _build_parser, run
from branchdust.sarif import to_sarif_str

APP_READS_FOO = """
import os

FOO = os.environ.get("FOO")
"""


def test_scan_not_a_directory_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        scan(tmp_path / "does_not_exist")


def test_empty_dir_no_findings(tmp_path: Path) -> None:
    report = scan(tmp_path)
    assert report.count == 0
    assert report.summary() == "No dead weight found (scanned 0 files)."
    assert report.counts_by_kind == {}
    assert report.counts_by_severity == {}


def test_summary_mentions_kinds(make_project, tmp_path: Path) -> None:
    root = make_project(
        tmp_path,
        env_example="FOO=1\nBAR=2\n",
        app_code=APP_READS_FOO,
    )
    report = scan(root)
    assert report.count == 1  # BAR declared, never read
    assert report.rules
    assert "BAR" in report.summary() or "env_var" in report.summary()


def test_report_sort_order_severity_desc() -> None:
    report = Report(root=Path("x"))
    report.findings = [
        Finding(kind="code", severity=Severity.LOW, message="L", path="a.py", line=1),
        Finding(
            kind="env_var",
            severity=Severity.HIGH,
            message="H",
            path="a.py",
            line=1,
        ),
        Finding(
            kind="env_var",
            severity=Severity.MEDIUM,
            message="M",
            path="a.py",
            line=1,
        ),
        Finding(
            kind="env_var",
            severity=Severity.HIGH,
            message="H2",
            path="b.py",
            line=1,
        ),
    ]
    ordered = report.sort()
    assert [f.message for f in ordered] == ["H", "H2", "M", "L"]
    assert [f.kind for f in ordered] == ["env_var", "env_var", "env_var", "code"]


def test_report_counts_and_summary_zero(tmp_path: Path) -> None:
    report = scan(tmp_path)
    assert report.counts_by_kind == {}
    assert report.counts_by_severity == {}
    assert report.count == 0


def test_finding_sort_key_deterministic() -> None:
    from branchdust import Finding

    a = Finding(
        kind="env_var", severity=Severity.HIGH, message="A", path="a.py", line=1
    )
    b = Finding(
        kind="env_var", severity=Severity.HIGH, message="B", path="a.py", line=2
    )
    c = Finding(kind="flag", severity=Severity.MEDIUM, message="C", path="a.py", line=1)
    ordered = sorted([a, b, c], key=Finding.sort_key)
    assert [f.message for f in ordered] == ["A", "B", "C"]


@pytest.mark.parametrize(
    ("bad_source", "reason"),
    [
        (b"import os\nos.getenv('FOO')\ninvalid =\n", "could not parse Python source"),
        (b"\xff", "could not decode Python source"),
        (None, "could not read Python source"),
    ],
)
def test_incomplete_scan_withholds_absence_findings(
    make_project, tmp_path, monkeypatch, capsys, bad_source, reason
):
    root = make_project(
        tmp_path, env_example="FOO=example", app_code="def _function(): pass"
    )
    skipped = root / "bad.py"
    skipped.write_bytes(bad_source or b"")
    if bad_source is None:
        import tokenize

        original_open = tokenize.open

        def selective_open(path):
            if path == skipped:
                raise PermissionError("test denial")
            return original_open(path)

        monkeypatch.setattr(tokenize, "open", selective_open)

    report = scan(root)
    assert report.incomplete
    expected_kinds = ["code"] if reason == "could not parse Python source" else []
    assert [finding.kind for finding in report.findings] == expected_kinds
    assert report.files_scanned == 2
    expected = {"path": "bad.py", "reason": reason}
    args = _build_parser().parse_args([str(root), "--json"])
    assert run(args) == 0
    first = capsys.readouterr().out
    assert json.loads(first)["skipped"] == [expected]
    assert json.loads(first)["incomplete"] is True
    assert run(args) == 0
    assert capsys.readouterr().out == first
    assert to_sarif_str(scan(root)) == to_sarif_str(report)
    assert run(_build_parser().parse_args([str(root), "--quiet"])) == 0
    human = capsys.readouterr()
    assert "Scan incomplete" in human.out
    assert f"Skipped bad.py: {reason}" in human.err


def test_raising_rule_does_not_stop_later_rules(make_project, tmp_path, monkeypatch):
    def broken_rule(project):
        raise ValueError("synthetic rule failure")

    root = make_project(tmp_path, env_example="FOO=example", app_code="")
    monkeypatch.setattr(rules, "RULES", [broken_rule, *rules.RULES])
    report = scan(root)
    assert {f.kind for f in report.findings} == {"error", "env_var"}
    error = next(f for f in report.findings if f.kind == "error")
    assert error.severity == Severity.LOW and error.evidence
