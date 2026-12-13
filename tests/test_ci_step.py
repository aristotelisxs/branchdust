"""Tests for the dead CI step rule (rules/ci_step.py)."""

from __future__ import annotations

import sys

from branchdust.core import scan
from tests.fixtures import make_sample_repo


def _ci_findings(report) -> list:
    return [f for f in report.findings if f.kind == "ci_step"]


def test_if_false_step_flagged_default(tmp_path):
    repo = make_sample_repo(tmp_path)
    report = scan(repo, aggressive=False)
    msgs = " | ".join(f.message for f in _ci_findings(report))
    assert "if: false" in msgs.lower() or "never runs" in msgs.lower()
    # default: only if:false and empty-run steps (provably dead).
    assert "no-op" in msgs.lower()


def test_empty_run_step_flagged_default(tmp_path):
    repo = make_sample_repo(tmp_path)
    report = scan(repo, aggressive=False)
    msgs = " | ".join(f.message for f in _ci_findings(report))
    assert "Empty command" in msgs or "empty" in msgs.lower()


def test_no_steps_job_not_flagged_default(tmp_path):
    repo = make_sample_repo(tmp_path)
    report = scan(repo, aggressive=False)
    msgs = " | ".join(f.message for f in _ci_findings(report))
    assert "no steps" not in msgs.lower()
    assert "needs dead job" not in msgs.lower()


def test_no_steps_job_flagged_aggressive(tmp_path):
    repo = make_sample_repo(tmp_path)
    report = scan(repo, aggressive=True)
    msgs = " | ".join(f.message for f in _ci_findings(report))
    assert "no steps" in msgs.lower()
    assert "no-op" in msgs.lower()
    # needs on dead job also flagged aggressively.
    assert "no_steps_job" in msgs


def test_needs_on_dead_job_aggressive_only(tmp_path):
    repo = make_sample_repo(tmp_path)
    default = scan(repo, aggressive=False)
    aggressive = scan(repo, aggressive=True)
    default_msgs = " | ".join(f.message for f in _ci_findings(default))
    assert "needs dead job" not in default_msgs
    aggressive_msgs = " | ".join(f.message for f in _ci_findings(aggressive))
    assert "needs dead job" in aggressive_msgs


def test_clean_workflow_no_ci_findings(tmp_path):
    repo = tmp_path / "clean"
    (repo / ".github" / "workflows").mkdir(parents=True)
    (repo / ".github" / "workflows" / "ci.yml").write_text(
        "name: CI\non: [push]\njobs:\n  build:\n    runs-on: ubuntu-latest\n    "
        "steps:\n      - name: real\n        run: echo real\n"
    )
    report = scan(repo)
    assert _ci_findings(report) == []


def test_workflow_without_pyyaml_reports_unavailable(tmp_path, monkeypatch):
    repo = make_sample_repo(tmp_path)
    monkeypatch.setitem(sys.modules, "yaml", None)
    report = scan(repo)
    assert not _ci_findings(report)
    assert report.incomplete
    assert all("branchdust[ci]" in issue.reason for issue in report.skipped)


def test_invalid_workflow_is_distinguished_from_valid_workflow(tmp_path):
    repo = make_sample_repo(tmp_path)
    invalid = repo / ".github" / "workflows" / "invalid.yml"
    invalid.write_text("jobs: [", encoding="utf-8")
    report = scan(repo)
    assert _ci_findings(report)
    (issue,) = report.skipped
    assert issue.path.endswith("invalid.yml")
    assert issue.reason.startswith("invalid")


def test_reusable_workflow_job_and_dependency_are_live(tmp_path):
    workflows = tmp_path / ".github" / "workflows"
    workflows.mkdir(parents=True)
    (workflows / "workflow.yml").write_text(
        "jobs:\n  shared:\n    uses: ./.github/workflows/reusable.yml\n"
        "  after:\n    needs: shared\n    steps: [{run: echo hi}]\n",
        encoding="utf-8",
    )
    report = scan(tmp_path, aggressive=True)
    assert _ci_findings(report) == []
    assert not report.incomplete
