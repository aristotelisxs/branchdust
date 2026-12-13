"""Tests for SARIF output (Phase 2a)."""

from __future__ import annotations

import json
from pathlib import Path

from branchdust import Finding, Report, Severity
from branchdust.core import ScanIssue
from branchdust.sarif import to_sarif, to_sarif_str


def _report() -> Report:
    r = Report(root=Path("x"))
    r.findings = [
        Finding(
            kind="env_var",
            severity=Severity.LOW,
            message="low",
            path="src/a #.py",
            line=1,
            evidence="low evidence",
            subject="A",
        ),
        Finding(kind="code", severity=Severity.HIGH, message="hi", path="b.py", line=5),
        Finding(kind="flag", severity=Severity.MEDIUM, message="med", path=None),
        Finding(
            kind="ci_step", severity=Severity.CRITICAL, message="crit", path="ci.yml"
        ),
    ]
    return r


def test_sarif_is_valid_dict_and_version():
    out = to_sarif(_report())
    assert out["version"] == "2.1.0"
    (out,) = out["runs"]
    assert isinstance(out["results"], list)
    assert out["tool"]["driver"]["name"] == "branchdust"
    assert len(out["results"]) == 4


def test_sarif_json_string_parses():
    parsed = json.loads(to_sarif_str(_report()))
    assert parsed["version"] == "2.1.0"
    assert len(parsed["runs"][0]["results"]) == 4


def test_sarif_level_mapping():
    out = to_sarif(_report())["runs"][0]
    levels = {res["message"]["text"]: res["level"] for res in out["results"]}
    assert levels["low"] == "note"
    assert levels["med"] == "warning"
    assert levels["crit"] == "error"
    assert levels["hi"] == "warning"


def test_sarif_locations_and_region():
    out = to_sarif(_report())["runs"][0]
    by_msg = {res["message"]["text"]: res for res in out["results"]}
    a = by_msg["hi"]
    loc = a["locations"][0]["physicalLocation"]
    assert loc["artifactLocation"]["uri"] == "b.py"
    assert loc["region"]["startLine"] == 5
    # path is None -> no location entry at all.
    assert "locations" not in by_msg["med"]
    assert (
        by_msg["low"]["locations"][0]["physicalLocation"]["artifactLocation"]["uri"]
        == "src/a%20%23.py"
    )
    # no line -> location has artifact but no region.
    b = by_msg["crit"]
    assert b["locations"][0]["physicalLocation"] == {
        "artifactLocation": {"uri": "ci.yml"}
    }


def test_sarif_properties_carry_evidence():
    out = to_sarif(_report())["runs"][0]
    by_msg = {res["message"]["text"]: res for res in out["results"]}
    assert by_msg["low"]["properties"]["evidence"] == "low evidence"
    assert "properties" not in by_msg["hi"]


def test_sarif_empty_and_incomplete(tmp_path):
    report = Report(root=tmp_path)
    assert to_sarif(report)["runs"][0]["results"] == []
    report.skipped.append(ScanIssue("a.py", "could not read Python source"))
    run = to_sarif(report)["runs"][0]
    assert run["invocations"][0]["toolExecutionNotifications"][0]["level"] == "warning"
