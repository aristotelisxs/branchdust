"""Rule: declared env vars with no Python reference (dead env vars)."""

from __future__ import annotations

from pathlib import Path

import pytest

from branchdust import scan

APP_READS_FOO = """
import os

FOO = os.environ.get("FOO")
"""

APP_READS_SUBSCRIPT = """
import os

FOO = os.environ["FOO"]
"""


def test_used_env_var_not_flagged(make_project, tmp_path: Path) -> None:
    root = make_project(tmp_path, env_example="FOO=1\n", app_code=APP_READS_FOO)
    report = scan(root)
    flagged = {f.path for f in report.findings if f.kind == "env_var"}
    assert not flagged  # FOO is read -> not dead


def test_unused_env_var_flagged(make_project, tmp_path: Path) -> None:
    root = make_project(tmp_path, env_example="FOO=1\nBAR=2\n", app_code=APP_READS_FOO)
    report = scan(root)
    env_findings = [f for f in report.findings if f.kind == "env_var"]
    assert len(env_findings) == 1
    assert "BAR" in env_findings[0].message
    assert env_findings[0].path == ".env.example"
    assert env_findings[0].severity.name == "MEDIUM"


def test_subscript_access_counts_as_used(make_project, tmp_path: Path) -> None:
    root = make_project(tmp_path, env_example="FOO=1\n", app_code=APP_READS_SUBSCRIPT)
    report = scan(root)
    assert report.count == 0  # os.environ["FOO"] is detected


def test_export_line_in_env_template(make_project, tmp_path: Path) -> None:
    root = make_project(tmp_path, env_example="export FOO=1\n", app_code=APP_READS_FOO)
    report = scan(root)
    # export FOO still declares FOO; FOO is read -> nothing flagged
    assert report.count == 0


def test_quoted_value_still_declares_name(make_project, tmp_path: Path) -> None:
    root = make_project(tmp_path, env_example="FOO='1'\n", app_code=APP_READS_FOO)
    report = scan(root)
    assert report.count == 0


def test_multiple_env_files_one_unused(make_project, tmp_path: Path) -> None:
    root = make_project(tmp_path, env_example="SHARED=1\n", app_code="")
    (root / ".env.sample").write_text("ONLY_HERE=1\n", encoding="utf-8")
    report = scan(root)
    env_findings = {f.path for f in report.findings if f.kind == "env_var"}
    assert env_findings  # both SHARED and ONLY_HERE unused
    assert len(report.findings) == 2


@pytest.mark.parametrize(
    "source",
    [
        "from os import getenv\nx = getenv('FOO')",
        "from os import getenv as read\nx = read(key='FOO')",
        "from os import environ as env\nx = env['FOO']",
        "from os import environ\nx = environ.get('FOO')",
        "import os as system\nx = system.getenv('FOO')",
        "def f():\n    from os import getenv as read\n    return read('FOO')",
    ],
)
def test_direct_imports_count_as_reads(make_project, tmp_path, source):
    root = make_project(tmp_path, env_example="FOO=example", app_code=source)
    assert not [f for f in scan(root).findings if f.kind == "env_var"]


@pytest.mark.parametrize(
    "source",
    [
        "from os import getenv as read\ndef f(read): return read('FOO')",
        "from os import environ as env\nenv = {}\nx = env.get('FOO')",
        "from .os import getenv\nx = getenv('FOO')",
        "import os\nkey = 'FOO'\nx = os.getenv(key)",
        "import os\nx = os.getenv(' FOO ')",
        "import os\nos.environ['FOO'] = 'example'",
        "import os\nos.getenv = lambda key: key\nx = os.getenv('FOO')",
        "import os\nos.environ = {}\nx = os.environ.get('FOO')",
        "def f():\n    from os import getenv\n\nx = getenv('FOO')",
    ],
)
def test_only_exact_unambiguous_reads_count(make_project, tmp_path, source):
    root = make_project(
        tmp_path, env_example="# Example\nFOO=never-print-me", app_code=source
    )
    (finding,) = [f for f in scan(root).findings if f.kind == "env_var"]
    assert finding.line == 2
    assert ".env.example:2" in finding.evidence
    assert "never-print-me" not in repr(finding)
