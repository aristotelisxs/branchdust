"""Tests for cleanup units (Phase 3)."""

from __future__ import annotations

import json
from pathlib import Path

from branchdust import scan
from branchdust.cli import _build_parser, run
from tests.fixtures import make_sample_repo


def test_build_groups_two_dead_steps(tmp_path: Path) -> None:
    """Two dead steps in the same CI job -> one unit (subject == job id)."""
    root = make_sample_repo(tmp_path)
    units = scan(root).cleanup_units()
    build = next(u for u in units if u.subject == "build")
    assert len(build.findings) == 2
    assert {f.kind for f in build.findings} == {"ci_step"}


def test_units_sorted_by_size_then_subject(tmp_path: Path) -> None:
    root = make_sample_repo(tmp_path)
    units = scan(root).cleanup_units()
    sizes = [len(u.findings) for u in units]
    assert sizes == sorted(sizes, reverse=True)


def test_flag_findings_form_own_unit(tmp_path: Path) -> None:
    r = tmp_path / "repo"
    r.mkdir()
    (r / "app.py").write_text(
        "ENABLE_BETA = False\n\nif ENABLE_BETA:\n    pass\n", encoding="utf-8"
    )
    units = scan(r).cleanup_units()
    beta = next(u for u in units if u.subject == "ENABLE_BETA")
    assert len(beta.findings) == 1
    assert beta.findings[0].kind == "flag"


def test_no_subject_findings_excluded_from_units(tmp_path: Path) -> None:
    r = tmp_path / "repo"
    r.mkdir()
    (r / ".env.example").write_text("ONLY_HERE=1\n", encoding="utf-8")
    units = scan(r).cleanup_units()
    for u in units:
        assert u.subject is not None
    assert len(units) == 1
    assert units[0].subject == "ONLY_HERE"


def test_units_summary_mentions_subject_and_count(tmp_path: Path) -> None:
    root = make_sample_repo(tmp_path)
    units = scan(root).cleanup_units()
    build = next(u for u in units if u.subject == "build")
    s = build.summary()
    assert "build" in s
    assert "2" in s


def test_cli_units_prints_subjects(tmp_path: Path, capsys) -> None:
    root = make_sample_repo(tmp_path)
    ns = _build_parser().parse_args([str(root), "--units"])
    run(ns)
    assert "build" in capsys.readouterr().out


def test_cli_units_no_findings(tmp_path: Path, capsys) -> None:
    # Empty dir: no subject-tagged findings -> friendly message, exit 0.
    ns = _build_parser().parse_args([str(tmp_path), "--units"])
    code = run(ns)
    out = capsys.readouterr().out
    assert code == 0
    assert "No cleanup units" in out


def test_workflow_needs_links_only_jobs_in_the_same_workflow(tmp_path, capsys):
    workflows = tmp_path / ".github" / "workflows"
    workflows.mkdir(parents=True)
    (workflows / "linked.yml").write_text(
        "jobs:\n  idle: {}\n  build:\n    needs: idle\n"
        "    steps: [{if: false, run: echo hi}]\n",
        encoding="utf-8",
    )
    (workflows / "independent.yml").write_text("jobs:\n  idle: {}\n", encoding="utf-8")
    (tmp_path / "settings.py").write_text("build = False\nif build: pass")
    (tmp_path / ".env.example").write_text("build=\n")
    (tmp_path / "other.py").write_text("build = False\nif build: pass")

    report = scan(tmp_path, aggressive=True)
    linked, *independent = report.cleanup_units()
    assert len(linked.findings) == 3
    assert len(independent) == 4 and all(
        len(unit.findings) == 1 for unit in independent
    )
    ns = _build_parser().parse_args([str(tmp_path), "--aggressive", "--json"])
    assert run(ns) == 0
    data = json.loads(capsys.readouterr().out)
    (link,) = [f for f in data["cleanup_units"][0]["findings"] if "related_anchor" in f]
    assert link["line"] == 4
    assert link["related_anchor"]["path"].endswith("linked.yml")
    assert link["related_anchor"]["line"] == 2
