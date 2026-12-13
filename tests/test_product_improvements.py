"""Regression coverage for the product specification."""

from __future__ import annotations

import io
import json
import subprocess
from pathlib import Path

import pytest

from branchdust import scan
from branchdust.cli import _build_parser, run
from branchdust.lsp import serve


def _write(root: Path, path: str, text: str) -> None:
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


def _cli(root: Path, *args: str) -> int:
    return run(_build_parser().parse_args([str(root), *args]))


def test_env_profiles_and_deployment(tmp_path):
    keys = "APP_DATABASE OLD_TOKEN TOKEN DJANGO_SECRET DECOUPLE STAR DYNA_PORT"
    keys += " SHELL COMPOSE WORKFLOW BUILD_TYPE TF_VAR_region UNUSED"
    _write(tmp_path, ".env.dist", "\n".join(f"{key}=" for key in keys.split()))
    _write(
        tmp_path,
        "settings.py",
        """from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field, AliasChoices
from decouple import config as read
from starlette.config import Config
from dynaconf import Dynaconf
import environ
class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="APP_")
    database: str
    token: str = Field(validation_alias=AliasChoices("TOKEN", "OLD_TOKEN"))
env = environ.Env()
star = Config()
dyn = Dynaconf(envvar_prefix="DYNA")
env.bool("DJANGO_SECRET")
read("DECOUPLE")
star("STAR")
dyn.get("port")
""",
    )
    _write(tmp_path, "entrypoint.sh", 'echo "$SHELL"\n')
    _write(tmp_path, "compose.yaml", "image: ${COMPOSE:-local}\n")
    _write(
        tmp_path,
        ".github/workflows/test.yml",
        "jobs: {build: {steps: [{run: '${{ env.WORKFLOW }}'}]}}",
    )
    _write(tmp_path, "Dockerfile", "ARG BUILD_TYPE\n")
    _write(tmp_path, "main.tf", "name = var.region\n")
    assert {f.subject for f in scan(tmp_path).findings if f.kind == "env_var"} == {
        "UNUSED"
    }


def test_template_opt_in_and_inherited_settings_prefix(tmp_path, capsys):
    _write(tmp_path, ".env.test", "CHILD_DATABASE=\n")
    _write(tmp_path, ".env", "ACTUAL_SECRET=\n")
    _write(tmp_path, "config/settings.example.toml", "UNUSED = false\n")
    _write(tmp_path, ".branchdust.toml", '[env]\ntemplates = [".env.test", ".env"]\n')
    _write(
        tmp_path,
        "app.py",
        "from pydantic_settings import BaseSettings, SettingsConfigDict\n"
        "class Parent(BaseSettings):\n    database: str\n"
        "class Child(Parent):\n"
        "    model_config = SettingsConfigDict(env_prefix='CHILD_')\n",
    )
    assert _cli(tmp_path, "--json") == 0
    (finding,) = json.loads(capsys.readouterr().out)["findings"]
    assert finding["subject"] == "UNUSED"


def test_module_import_counts_and_reachability_survive_rebinding(tmp_path):
    _write(tmp_path, "live.py", "def _helper(): pass\n")
    _write(tmp_path, "retired.py", "def _helper(): pass\n")
    _write(
        tmp_path,
        "app.py",
        "import live as active\nimport retired as shadow\n"
        "shadow = object()\nactive._helper()\n",
    )
    (finding,) = scan(tmp_path).findings
    assert (finding.kind, finding.path, finding.subject) == (
        "code",
        "retired.py",
        "_helper",
    )


def test_scopes_graph_entry_points_and_clusters(tmp_path, capsys):
    _write(
        tmp_path,
        "pyproject.toml",
        '[project.entry-points."plugin"]\nwork = "a.app:_entry"\n',
    )
    _write(
        tmp_path,
        "packages/a/src/a/app.py",
        """def _entry():
    _live()
    def inner():
        _same = lambda: None
        _same()
    inner()
def _live(): pass
def _same(): pass
def _orphan():
    _leaf()
def _leaf(): pass
def wrapper():
    from b.api import _remote
    _remote()
wrapper()
""",
    )
    _write(
        tmp_path,
        "packages/b/src/b/api.py",
        """__all__ = ["exported"]
def exported(): pass
def _remote(): pass
@router.get("/")
def route(): pass
def internal(): pass
""",
    )
    _write(
        tmp_path,
        "packages/b/.branchdust.toml",
        '[api]\npublic_modules = ["src/b/api.py"]\n',
    )
    assert _cli(tmp_path, "--aggressive", "--json") == 0
    report = json.loads(capsys.readouterr().out)
    assert len(report["findings"]) == 3
    assert any(len(unit["findings"]) == 2 for unit in report["cleanup_units"])
    assert all(f["path"].endswith("a/app.py") for f in report["findings"])


def test_expiry_flags_and_agent_context(tmp_path, capsys):
    _write(tmp_path, ".env.example", "STALE=\n")
    _write(
        tmp_path,
        ".branchdust.toml",
        """[flags]
call_patterns = ["flags.is_enabled", "settings.FEATURE_*"]
[[suppress]]
rule = "env_var"
key = "STALE"
expires = 2026-10-01
""",
    )
    _write(tmp_path, "flags.json", '{"flags":{"feature-one":false}}')
    _write(
        tmp_path,
        "app.py",
        """flags.is_enabled("feature-one")  # branchdust: expires=2026-10-01
print(settings.FEATURE_X)
def _hidden(): pass
if False:
    _hidden()
""",
    )
    assert _cli(tmp_path, "--as-of", "2026-10-02", "--agent-context") == 0
    data = json.loads(capsys.readouterr().out)
    assert {f["kind"] for f in data["findings"]} == {
        "flag",
        "code",
        "env_var",
        "stale_flag",
        "stale_suppression",
    }
    assert {ref["key"] for ref in data["flag_references"]} == {
        "FEATURE_X",
        "feature-one",
    }
    branch = next(f for f in data["findings"] if f["kind"] == "flag")
    assert branch["span"] == {"path": "app.py", "start": 5, "end": 5}
    assert branch["confidence"] == "high"
    assert branch["blast_radius"]["downstream_symbols"] == 1


def test_syntax_error_only_withholds_matching_candidates(tmp_path):
    _write(tmp_path, ".env.example", "KEEP=\nDROP=\n")
    _write(tmp_path, "scratch.py", "_keep()\nprint('KEEP')\ninvalid =\n")
    _write(tmp_path, "main.py", "def _keep(): pass\ndef _drop(): pass\n")
    report = scan(tmp_path)
    assert report.incomplete
    assert {f.subject for f in report.findings} == {"DROP", "_drop"}


def test_dotenv_multiline_content_is_not_an_independent_declaration(tmp_path, capsys):
    _write(
        tmp_path, ".env.example", 'CONTEXT="line one\nNOT_A_KEY=example\nend"\nDROP=\n'
    )
    assert _cli(tmp_path, "--diff") == 0
    patch = capsys.readouterr().out
    assert "-DROP=" in patch
    assert "-NOT_A_KEY" not in patch
    assert "-CONTEXT" not in patch


def test_alt_pipelines_and_composite_actions(tmp_path):
    for path, contents in {
        ".gitlab-ci.yml": "build: {script: echo hi, when: never}\n",
        ".circleci/config.yml": "workflows: {build: {when: false, jobs: [test]}}\n",
        ".buildkite/pipeline.yml": "steps: [{label: X, skip: true}]\n",
        "azure-pipelines.yml": "steps: [{script: echo hi, enabled: false}]\n",
        ".github/actions/local/action.yml": (
            "runs: {using: composite, steps: [{if: false, run: echo hi}]}\n"
        ),
    }.items():
        _write(tmp_path, path, contents)
    findings = [f for f in scan(tmp_path).findings if f.kind == "ci_step"]
    assert len(findings) == 5


def test_diff_fix_and_suppression_output(tmp_path, capsys):
    _write(tmp_path, ".env.example", "ORPHAN=\n")
    _write(tmp_path, "app.py", "if False:\n    print('retired')\nprint('live')\n")
    _write(
        tmp_path,
        ".github/workflows/ci.yml",
        "jobs:\n  build:\n    steps:\n      - if: false\n        run: echo old\n"
        "      - run: echo live\n",
    )
    assert _cli(tmp_path, "--diff") == 0
    output = capsys.readouterr().out
    assert (
        "-ORPHAN=" in output
        and "-if False:" in output
        and "-        run: echo old" in output
    )
    assert "retired" in (tmp_path / "app.py").read_text()
    assert _cli(tmp_path, "--suppress-generate") == 0
    assert 'path = ".env.example"' in capsys.readouterr().out
    assert _cli(tmp_path, "--fix", "--fail-on") == 0
    assert (tmp_path / "app.py").read_text() == "print('live')\n"
    assert "echo old" not in (tmp_path / ".github/workflows/ci.yml").read_text()


def test_changed_since_keeps_symbol_orphaned_in_unchanged_file(tmp_path, capsys):
    def git(*args):
        return subprocess.check_output(
            ["git", "-C", str(tmp_path), *args], text=True
        ).strip()

    git("init", "--initial-branch=main")
    git("config", "user.name", "Fixture")
    git("config", "user.email", "fixture@example.test")
    _write(tmp_path, "library.py", "def _helper(): pass\ndef _old(): pass\n")
    _write(tmp_path, "runner.py", "from library import _helper\n_helper()\n")
    git("add", ".")
    git("-c", "commit.gpgsign=false", "commit", "-m", "base")
    base = git("rev-parse", "HEAD")
    _write(tmp_path, "runner.py", "print('replacement')\n")
    git("add", ".")
    git("-c", "commit.gpgsign=false", "commit", "-m", "remove caller")
    assert _cli(tmp_path, "--changed-since", base, "--json") == 0
    (finding,) = json.loads(capsys.readouterr().out)["findings"]
    assert "_helper" in finding["message"]


def _packet(**message):
    body = json.dumps(message).encode()
    return f"Content-Length: {len(body)}\r\n\r\n".encode() + body


def test_lsp_publishes_and_offers_edits(tmp_path):
    source = "if False:\n    print('retired')\n"
    _write(tmp_path, "demo.py", source)
    uri = (tmp_path / "demo.py").as_uri()
    messages = [
        _packet(id=1, method="initialize", params={"rootUri": tmp_path.as_uri()}),
        _packet(
            method="textDocument/didOpen",
            params={"textDocument": {"uri": uri, "text": source}},
        ),
        _packet(
            id=2,
            method="textDocument/codeAction",
            params={
                "textDocument": {"uri": uri},
                "context": {"diagnostics": [{"source": "branchdust", "data": 0}]},
            },
        ),
        _packet(id=3, method="shutdown"),
        _packet(method="exit"),
    ]
    out = io.BytesIO()
    assert serve(io.BytesIO(b"".join(messages)), out) == 0
    assert b"publishDiagnostics" in out.getvalue()
    assert b"Remove BranchDust finding" in out.getvalue()
    assert b"Add BranchDust suppression" in out.getvalue()
    assert (tmp_path / "demo.py").read_text() == source


@pytest.mark.parametrize("filename", [".env", ".env.development", ".env.test"])
def test_runtime_env_files_are_not_implicitly_read(tmp_path, filename):
    _write(tmp_path, filename, "PRIVATE_VALUE=present\n")
    assert not scan(tmp_path).findings
