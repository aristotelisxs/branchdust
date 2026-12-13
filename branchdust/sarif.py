"""Export SARIF 2.1.0 using only the standard library."""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import quote

from .core import Finding, Report

__all__ = ["SEVERITY_TO_SARIF_LEVEL", "to_sarif", "to_sarif_str"]

SEVERITY_TO_SARIF_LEVEL = {
    "LOW": "note",
    "MEDIUM": "warning",
    "HIGH": "warning",
    "CRITICAL": "error",
}


def _location(path: str, line: int | None = None) -> dict[str, Any]:
    physical: dict[str, Any] = {"artifactLocation": {"uri": quote(path, safe="/")}}
    if line is not None:
        physical["region"] = {"startLine": line}
    return {"physicalLocation": physical}


def _result(finding: Finding, rule_index: int) -> dict[str, Any]:
    result: dict[str, Any] = {
        "level": SEVERITY_TO_SARIF_LEVEL[finding.severity.name],
        "message": {"text": finding.message},
        "ruleId": finding.kind,
        "ruleIndex": rule_index,
    }
    if finding.path is not None:
        result["locations"] = [_location(finding.path, finding.line)]
    if finding.evidence:
        result["properties"] = {"evidence": finding.evidence}
    related: list[dict[str, Any]] = []
    for anchor in (finding.anchor, finding.related_anchor or finding.cluster):
        if anchor is not None:
            location = _location(anchor.path, anchor.line)
            location["id"] = len(related) + 1
            location["message"] = {"text": f"{anchor.kind}: {anchor.subject}"}
            related.append(location)
    if finding.span:
        span = finding.span
        location = _location(span.path, span.start)
        location["physicalLocation"]["region"]["endLine"] = span.end
        location["id"] = len(related) + 1
        location["message"] = {"text": "Cleanup candidate span"}
        related.append(location)
    if related:
        result["relatedLocations"] = related
    return result


def to_sarif(report: Report) -> dict[str, Any]:
    """Return a SARIF 2.1.0 log with one run for the scan."""
    kinds = sorted(report.counts_by_kind)
    indexes = {kind: index for index, kind in enumerate(kinds)}
    run: dict[str, Any] = {
        "tool": {
            "driver": {
                "name": "branchdust",
                "rules": [
                    {"id": kind, "shortDescription": {"text": f"BranchDust {kind}"}}
                    for kind in kinds
                ],
            }
        },
        "results": [_result(f, indexes[f.kind]) for f in report.sort()],
    }
    if report.skipped:
        run["invocations"] = [
            {
                "executionSuccessful": True,
                "toolExecutionNotifications": [
                    {
                        "level": "warning",
                        "message": {"text": issue.reason},
                        "locations": [_location(issue.path)],
                    }
                    for issue in report.skipped
                ],
            }
        ]
    return {
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [run],
    }


def to_sarif_str(report: Report) -> str:
    """Serialize a scan report as readable SARIF JSON."""
    return json.dumps(to_sarif(report), indent=2, ensure_ascii=False)
