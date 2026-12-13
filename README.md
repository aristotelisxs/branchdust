# BranchDust

<img src="docs/logo.svg" alt="BranchDust logo" width="640">

BranchDust finds stale configuration and code in Python projects. It scans
the checkout offline, without importing or executing the application. The
base install has zero runtime dependencies and requires Python 3.11 or later.

## Quickstart

```bash
pip install branchdust
branchdust .
branchdust . --json
```

For example, with `RETIRED_API_KEY=` in `.env.example` and no supported
lookup in `app.py`, an advisory run reports:

```text
BranchDust found 1 issue(s) across 2 scanned file(s): env_var=1.

  [MEDIUM   ] Env var `RETIRED_API_KEY` has no supported literal lookup in scanned Python. (.env.example:1)
            evidence: Declared in .env.example:1. Checked literal os.environ and os.getenv lookups.
```

## What it checks

| Rule | Evidence and scope |
|---|---|
| `env_var` | Finds declared keys without a supported literal read. Reads `.env.example`, `.env.sample`, and `.env.local.example` and reports keys and locations. Supports literal `os.getenv`, `os.environ[...]`, and `os.environ.get` through direct, unambiguous imports and aliases. |
| `flag` | Checks direct module-level conditions after a single literal Boolean assignment. Skips nested guards and ambiguous bindings. |
| `code` | Identifies private top-level functions and classes without a matching name reference in scanned Python. `--aggressive` includes public definitions. |
| `ci_step` | Checks GitHub Actions for steps with a literal false condition or an empty command. `--aggressive` also checks jobs without work and missing or idle job dependencies. Install with `pip install "branchdust[ci]"`. |

Review findings before removing anything. Settings frameworks, indirect or
dynamic lookups, deployment and shell consumers, and runtime mutation can
hide env and flag uses. Dynamic registration, decorators, and external
consumers can hide references to definitions. Alias detection covers direct
imports in modules and functions and skips names with competing visible
bindings. Workflow analysis covers the supported job and step structures.

Skipped inputs appear on stderr in human output and under `skipped` in JSON.
The JSON `incomplete` field indicates incomplete coverage. If a Python file
cannot be analyzed, env and unused-code conclusions are withheld because that
file could contain a reference. Install the optional CI extra to check
workflows when the report says those checks were unavailable. Directory
symlinks are outside the scan scope.

## Adopt it in CI

Start with an advisory run. Use `--units` to review findings grouped around
a known flag assignment or workflow job. Within a workflow, a reported
`needs` dependency can connect jobs. JSON includes cleanup groups and their
source locations. Use `--sarif branchdust.sarif.json` for SARIF 2.1.0 output.
For GitHub code scanning, run from the repository root so artifact URIs
match the checkout.

Use the scan root's `.branchdust.toml` to suppress paths, known findings, or a
specific key. Existing `.deadweight.toml` files still work when no
`.branchdust.toml` exists. Each suppression requires a rule. Omit `key` to suppress the
whole rule. An optional reason records why the suppression exists.

```toml
ignore.paths = ["generated/", "tests/fixtures/"]
baseline.file = "branchdust.baseline"

[[suppress]]
rule = "env_var"
key = "DEPLOYMENT_REGION"
reason = "Read by the deployment wrapper"
```

```bash
branchdust . --baseline-update branchdust.baseline
branchdust . --baseline branchdust.baseline --fail-on
branchdust . --fail-on-severity high
```

A baseline update records findings after path ignores and targeted
suppressions, before applying any previous baseline. That invocation uses
the new baseline. Configured baseline paths are relative to the project root.
CLI paths are relative to the working directory. Exit status `0` means the
scan ran without a gating finding, `1` means the selected CI gate found an
unsuppressed finding, and `2` means a usage, input, or output error.
`--fail-on` gates on any finding and takes precedence over a severity
threshold. Check coverage separately if your CI requires a complete scan.

The [local GitHub Action](.github/actions/branchdust/action.yml) installs from
the action's checkout and can write SARIF without upload permissions. This
repository's CI preserves the file as a workflow artifact. Set the repository
variable `BRANCHDUST_CODE_SCANNING` to `true` where code scanning is enabled
and the job can use `security-events: write`. CI skips code scanning uploads
for fork pull requests. GitHub displays findings that have source locations.

## Library API

```python
from branchdust import scan

report = scan(".")
for finding in report.sort():
    print(finding.severity.name, finding.path, finding.line, finding.message)
```

Rules live in `branchdust/rules/`. Each callable accepts a `Project` and
returns a list of findings. Register new rules in
[`branchdust/rules/__init__.py`](branchdust/rules/__init__.py).

Run pytest, Ruff lint and formatting, and mypy before submitting changes.
See the [release specification](docs/release-spec.md) for acceptance checks.
