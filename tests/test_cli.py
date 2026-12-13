"""CLI logic (run() + parser) exercised without subprocess."""

from __future__ import annotations

import json
from pathlib import Path

from branchdust import cli
from branchdust.cli import _build_parser, run

APP_READS_FOO = 'import os\nFOO = os.environ.get("FOO")\n'


def test_run_captures_output(make_project, tmp_path: Path, capsys) -> None:
    root = make_project(tmp_path, env_example="FOO=1\nBAR=2\n", app_code=APP_READS_FOO)
    ns = _build_parser().parse_args([str(root)])
    code = run(ns)
    assert code == 0
    out = capsys.readouterr().out
    assert "BAR" in out


def test_fail_on_nonzero(make_project, tmp_path: Path) -> None:
    root = make_project(tmp_path, env_example="FOO=1\nBAR=2\n", app_code=APP_READS_FOO)
    ns = _build_parser().parse_args([str(root), "--fail-on"])
    assert run(ns) == 1


def test_fail_on_zero_when_clean(make_project, tmp_path: Path) -> None:
    root = make_project(tmp_path, env_example="FOO=1\n", app_code=APP_READS_FOO)
    ns = _build_parser().parse_args([str(root), "--fail-on"])
    assert run(ns) == 0


def test_json_output_is_valid_json_and_has_findings(
    make_project, tmp_path: Path, capsys: object
) -> None:
    root = make_project(tmp_path, env_example="FOO=1\nBAR=2\n", app_code=APP_READS_FOO)
    ns = _build_parser().parse_args([str(root), "--json"])
    run(ns)
    out = capsys.readouterr().out
    parsed = json.loads(out)
    assert parsed["count"] >= 1
    assert "findings" in parsed
    assert any(f["kind"] == "env_var" for f in parsed["findings"])


def test_main_is_callable() -> None:
    # main() -> run(parse_args()) -> int
    assert callable(cli.main)


def test_missing_scan_path_produces_input_error(tmp_path, capsys):
    missing = tmp_path / "missing"
    assert run(_build_parser().parse_args([str(missing)])) == 2
    output = capsys.readouterr()
    assert "Not a directory" in output.err and "missing" in output.err
    assert not output.out
