# BranchDust

<img src="docs/logo.svg" alt="BranchDust logo" width="640">

BranchDust finds stale configuration and code in Python projects. It scans
the checkout offline, without importing or executing the application. The
base install has zero runtime dependencies and requires Python 3.11 or later.

See the [integration guide](docs/integrations.md) for framework-aware settings
checks, PR-only reporting, cleanup diffs, and editor diagnostics.

## Benchmarks

![Median scan times. Starlette 0.70 seconds, FastAPI 2.78 seconds, SQLAlchemy 13.73 seconds, Django 17.64 seconds.](docs/benchmark-scan-times.svg)

Median scan time for full release checkouts, including tests and examples.
Each bar represents seven fresh CLI runs on Windows with Python 3.12,
including startup and analysis. Labels show the Python lines in each checkout.
See the [exact timings, pinned releases, and methodology](docs/benchmarks.md).

On the upstream checkouts, Starlette, FastAPI, and Django returned no
candidates. In SQLAlchemy, BranchDust flagged two literal `if True` guards
used to preserve import formatting. Its code graph also reported eight
private definitions with no path from a recognized entry point. A source
check found callers for `_distill_params_20`, `_distill_raw_params`,
`_unconfigured_mappers`, `_shallow_annotate`, and `_start_current_test`.
The other three candidates, `_set_binops_check_loose`,
`_preconfigure_traversals`, and `_string_deprecation_expect`, still need
review.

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
            evidence: Declared in .env.example:1. Checked literal Python settings and supported deployment references.
```

## What it checks

| Rule | Evidence and scope |
|---|---|
| `env_var` | Finds template keys without a supported reference in Python settings APIs or deployment files. Reports keys and source locations. |
| `flag` | Checks direct module-level Boolean guards and reports unreachable branch spans. Configured flag providers and defaults appear in the JSON inventory. |
| `code` | Identifies private top-level functions and classes unreachable from recognized entry points. `--aggressive` includes public definitions outside configured and exported APIs. |
| `ci_step` | Checks GitHub Actions and literal inactive constructs in GitLab CI, CircleCI, Buildkite, and Azure Pipelines. Install with `pip install "branchdust[ci]"`. |

Review findings before removing anything. Unsupported settings patterns,
dynamic lookups, and runtime mutation can hide env and flag uses. Dynamic
registration and external consumers can hide references to definitions. Alias detection covers direct
imports in modules and functions and skips names with competing visible
bindings. Workflow analysis covers the supported job and step structures.

Skipped inputs appear on stderr in human output and under `skipped` in JSON.
The JSON `incomplete` field indicates incomplete coverage. An unreadable
Python file can withhold env and unused-code conclusions. If a readable file
has invalid syntax, matching identifiers are withheld and other candidates
can still be reviewed. Install the optional CI extra to check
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

The [local GitHub Action](action.yml) installs from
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
