"""Tests for config, ignores, and baseline (Phase 2b)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from branchdust import scan
from branchdust.cli import _build_parser, run
from branchdust.config import load_baseline, load_config, write_baseline_file

APP_READS_FOO = 'import os\nFOO = os.environ.get("FOO")\n'


def _root(tmp_path, env_example="FOO=1\nBAR=2\n") -> Path:
    r = tmp_path / "repo"
    r.mkdir()
    if env_example:
        (r / ".env.example").write_text(env_example, encoding="utf-8")
    (r / "app.py").write_text(APP_READS_FOO, encoding="utf-8")
    return r


def test_load_config_missing_is_empty(tmp_path):
    assert load_config(tmp_path / "nope.toml") == {}


def test_load_config_reads_ignores_and_baseline(tmp_path):
    p = tmp_path / ".branchdust.toml"
    p.write_text('ignore.paths = ["tests/", "dead/*.py"]\nbaseline.file = "base"\n')
    cfg = load_config(p)
    assert cfg["ignore"]["paths"] == ["tests/", "dead/*.py"]
    assert cfg["baseline"]["file"] == "base"


def test_load_config_returns_empty_on_bad_toml(tmp_path):
    p = tmp_path / "bad.toml"
    p.write_text("this is not valid toml = [")
    assert load_config(p) == {}


def test_load_baseline_round_trip(tmp_path):
    p = tmp_path / "b"
    p.write_text("a:1:code:m\n\n# comment\n\nb:2:flag:m\n", encoding="utf-8")
    assert load_baseline(p) == {"a:1:code:m", "b:2:flag:m"}
    assert load_baseline(tmp_path / "none") == set()


def test_write_baseline_file_round_trip(tmp_path):
    from branchdust import Finding, Report, Severity

    r = Report(root=tmp_path)
    r.findings = [
        Finding(kind="flag", severity=Severity.HIGH, message="m1", path="a.py", line=1),
        Finding(
            kind="env_var", severity=Severity.MEDIUM, message="m2", path="a.py", line=2
        ),
    ]
    write_baseline_file(tmp_path / "b", r.findings)
    assert load_baseline(tmp_path / "b") == {f.fingerprint() for f in r.findings}


def test_ignore_filters_findings(tmp_path):
    root = _root(tmp_path)
    report = scan(root, ignore=[".env.example"])
    assert report.count == 0


def test_baseline_suppresses_known_findings(tmp_path):
    root = _root(tmp_path)
    report = scan(root)
    assert report.count == 1  # BAR
    write_baseline_file(tmp_path / "b", report.findings)
    report2 = scan(root, baseline=load_baseline(tmp_path / "b"))
    assert report2.count == 0


def test_baseline_partial_suppression(tmp_path):
    root = _root(tmp_path, env_example="FOO=1\nBAR=2\nBAZ=3\n")
    report = scan(root)
    assert report.count == 2  # BAR, BAZ
    write_baseline_file(tmp_path / "b", report.findings[:1])  # baseline only BAR
    report2 = scan(root, baseline=load_baseline(tmp_path / "b"))
    assert report2.count == 1
    assert "BAZ" in report2.findings[0].message


def test_cli_baseline_update_writes_and_does_not_fail(tmp_path):
    root = _root(tmp_path)
    (root / ".env.sample").write_text("IGNORED=1\n")
    out = tmp_path / "base"
    ns = _build_parser().parse_args(
        [
            str(root),
            "--baseline-update",
            str(out),
            "--ignore",
            ".env.sample",
            "--fail-on",
        ]
    )
    assert run(ns) == 0
    (fingerprint,) = load_baseline(out)
    assert "BAR" in fingerprint
    (root / ".env.example").write_text("FOO=1\nBAR=2\nNEW=3\n")
    (root / ".branchdust.toml").write_text(
        'ignore.paths = [".env.sample"]\nbaseline.file = "../base"\n'
    )
    ns = _build_parser().parse_args([str(root), "--fail-on"])
    assert run(ns) == 1


def test_cli_baseline_read_suppresses(tmp_path, capsys):
    root = _root(tmp_path)
    report = scan(root)
    write_baseline_file(tmp_path / "b", report.findings)
    ns = _build_parser().parse_args([str(root), "--baseline", str(tmp_path / "b")])
    code = run(ns)
    assert code == 0
    out = capsys.readouterr().out
    assert "BAR" not in out


def test_cli_ignore_filter(tmp_path, capsys):
    root = _root(tmp_path)
    ns = _build_parser().parse_args([str(root), "--ignore", ".env.example"])
    assert run(ns) == 0
    assert "BAR" not in capsys.readouterr().out


def test_cli_reads_config_ignores_and_baseline(tmp_path, capsys):
    root = _root(tmp_path)
    (root / ".branchdust.toml").write_text('ignore.paths = [".env.example"]\n')
    ns = _build_parser().parse_args([str(root)])
    assert run(ns) == 0
    assert "BAR" not in capsys.readouterr().out


def test_cli_prefers_branchdust_config_over_legacy_config(tmp_path, capsys):
    root = _root(tmp_path)
    (root / ".deadweight.toml").write_text('ignore.paths = [".env.example"]\n')
    ns = _build_parser().parse_args([str(root), "--fail-on"])
    assert run(ns) == 0
    assert "BAR" not in capsys.readouterr().out

    (root / ".branchdust.toml").write_text("ignore.paths = []\n")
    assert run(ns) == 1
    assert "BAR" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("config", "error"),
    [
        ("bad = [", ".branchdust.toml"),
        ("ignore = 1", "ignore must be a table"),
        ("ignore.paths = [1]", "ignore.paths"),
        ("baseline.file = true", "baseline.file"),
        ('[[suppress]]\nrule = "env_var"\nreason = 5', ".reason"),
    ],
)
def test_cli_reports_config_errors(tmp_path, config, error, capsys):
    root = _root(tmp_path)
    (root / ".branchdust.toml").write_text(config)
    assert run(_build_parser().parse_args([str(root)])) == 2
    output = capsys.readouterr()
    assert error in output.err
    assert not output.out


def test_config_baseline_is_relative_to_project_and_legacy_matches(
    tmp_path, monkeypatch
):
    root = _root(tmp_path)
    (root / ".branchdust.toml").write_text('baseline.file = "baseline.txt"')
    (root / "baseline.txt").write_text(
        "env_var:.env.example:Env var `BAR` is declared but never referenced "
        "in Python source.\n"
    )
    monkeypatch.chdir(tmp_path)
    parser = _build_parser()
    assert run(parser.parse_args([str(root), "--fail-on"])) == 0
    assert (
        run(parser.parse_args([str(root), "--fail-on", "--baseline", "baseline.txt"]))
        == 1
    )


@pytest.mark.parametrize("output", ["human", "quiet", "json", "units", "sarif"])
def test_cli_suppressions_baseline_and_threshold(tmp_path, capsys, output):
    root = _root(tmp_path, env_example="FOO=1\nBAR=2\nBASELINED=3\nREMAINING=4")
    (root / "ignored.py").write_text("def _ignored(): pass")
    (root / "app.py").write_text(
        APP_READS_FOO + "\ndef _rule_suppressed(): pass\n"
        "FLAG = True\nif not FLAG: pass\n"
    )
    baseline = tmp_path / "known"
    write_baseline_file(
        baseline, [f for f in scan(root).findings if f.subject == "BASELINED"]
    )
    (root / ".branchdust.toml").write_text(
        'ignore.paths = ["ignored.py"]\nbaseline.file = "../known"\n'
        '[[suppress]]\nrule = "env_var"\nkey = "BAR"\nreason = "Read by deployment"\n'
        '[[suppress]]\nrule = "code"\n'
        '[[suppress]]\nrule = "flag"\nkey = "FLAG"\n'
    )
    parser = _build_parser()
    sarif = tmp_path / "out.sarif"
    args = [str(root)]
    if output == "sarif":
        args += ["--sarif", str(sarif)]
    elif output != "human":
        args += [f"--{output}"]
    assert run(parser.parse_args([*args, "--fail-on-severity", "high"])) == 0
    rendered = capsys.readouterr().out
    if output == "sarif":
        results = json.loads(sarif.read_text(encoding="utf-8"))["runs"][0]["results"]
        assert len(results) == 1 and "REMAINING" in results[0]["message"]["text"]
    elif output == "json":
        findings = json.loads(rendered)["findings"]
        assert [f["kind"] for f in findings] == ["env_var"]
    elif output == "quiet":
        assert "env_var=1" in rendered
    else:
        assert "REMAINING" in rendered and "BAR" not in rendered
    assert run(parser.parse_args([*args, "--fail-on-severity", "MEDIUM"])) == 1
    assert run(parser.parse_args([*args, "--fail-on"])) == 1
