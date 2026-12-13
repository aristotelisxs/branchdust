# BranchDust integrations and analysis boundaries

## Settings and workspace configuration

BranchDust recognizes literal settings lookups in Pydantic, django-environ,
python-decouple, Starlette Config, Dynaconf, and `os.environ`. It also reads
literal shell and GitHub workflow references from Dockerfiles, Compose,
Makefiles, shell scripts, YAML and Helm templates, and selected Terraform
syntax. Framework analysis uses the AST alone. Dynamic lookup keys, dynamic
Pydantic prefixes, indirect factories, and runtime-only plugins can escape
analysis.

The default dotenv templates include `.env.dist` and `.env.template`, and the
scanner recognizes `settings.example.toml` declarations. Opt into explicitly
named files such as `.env.test` or `.env.development` only when they are safe
to scan as templates. `.env` remains excluded. Reports use keys and locations.
Review a deletion diff locally before sharing it because it contains removed
source text.

```toml
[env]
templates = [".env.test"]

[api]
public_modules = ["src/my_package/__init__.py"]

[flags]
call_patterns = ["flags.is_enabled", "ld_client.variation", "settings.FEATURE_*"]
files = ["config/feature-defaults.toml"]

[[suppress]]
rule = "env_var"
key = "MIGRATION_DUAL_WRITE"
reason = "Needed until the database cutover"
expires = "2026-10-01"
```

Provider lookups and literal JSON, TOML, or YAML flag defaults appear in
`flag_references` in JSON. These defaults can be overridden at runtime.
Add `# branchdust: expires=2026-10-01` on a flag's source line or immediately
above it to get a review finding after that date. CLI expiry uses the UTC date.
Set `--as-of YYYY-MM-DD` to reproduce a scan. The library takes an explicit
date through `AnalysisOptions`.

Run from the common workspace root for uv, Poetry, PDM, or a plain monorepo.
BranchDust traverses packages as a single graph, including `src` layouts and
statically resolved imports. Nested `.branchdust.toml` files layer ignores and
suppressions over the root configuration. Paths in each file are relative to
that folder, and the closest configured baseline applies. Decorated definitions,
literal exports, installed entry-point declarations, and top-level calls
provide roots for the reachability analysis. An undecodable or unreadable
Python input still prevents absence-based conclusions. For a syntax error in a
readable file, matching identifiers are withheld and other candidates remain
visible with incomplete coverage.

## Review and remediation

```bash
branchdust . --changed-since origin/main --json --agent-context
branchdust . --diff
branchdust . --fix
branchdust . --suppress-generate
```

`--changed-since` scopes output to committed changes since the merge base.
It scans the whole tree and includes candidates named in deleted source lines,
which can expose a newly orphaned definition in an unchanged file. Git must
have the base commit available. `--agent-context` adds confidence, search
terms, and candidate impact by cleanup unit. The counts measure static
locations and symbols in the unit.

The patch planner supports simple single-declaration template keys, direct
module-level dead `if` statements without a fallback, and validated
block-style GitHub Actions step deletions. It preserves surviving syntax
and refuses edits that would leave a GitHub job without steps. Code findings
remain review candidates. Suppression scaffolds go to stdout for review.

The optional `[ci]` extra recognizes literal inactive constructs in GitHub
Actions, GitLab CI, CircleCI, Buildkite, and Azure Pipelines. Local GitHub
composite actions and reusable workflows are scanned as their own files.
Dynamic conditions, inherited templates, remote reusable workflows, and
server-side availability are outside the static pipeline checks.

## GitHub Action

The root `action.yml` is suitable for a versioned action release. Consumers
can use the BranchDust repository at a published ref. A dedicated
`aristotelisxs/branchdust-action@v1` distribution requires its own repository
and tag.

```yaml
permissions:
  contents: read
  pull-requests: write
steps:
  - uses: actions/checkout@v4
    with:
      fetch-depth: 0
      ref: ${{ github.event.pull_request.head.sha || github.sha }}
  - uses: aristotelisxs/branchdust@<release-ref>
```

Inline comments are limited to changed lines in same-repository pull requests.
The checkout must match the pull request head so comment positions are valid.
Set `annotate: "false"` for scan-only operation. Fork and Dependabot requests
use scan-only operation by default. Keep the workflow on `pull_request`.

## Pre-commit and editors

Use the `branchdust` pre-commit hook from a published revision. The hook scans
the whole checkout, and you can supply `args: [--fail-on-severity, HIGH]` to
enable gating.

Start `branchdust --lsp` as a stdio language server in a generic LSP client
for VS Code or another editor. Set the workspace root to the project root and
enable Python, dotenv, and YAML files. The server publishes diagnostics after
opening or saving a file, withholds them for unsaved buffers, dims cleanup
candidates, and supplies quick fixes for validated deletions or a suppression
entry. The editor applies the proposed edits after approval.

## Evaluate a candidate build

Run `python -m tests.benchmark_scan` for repeated cold runs over the synthetic
100,000-line fixture. Record the platform, Python version, commit, and median.
Use `--repo` to repeat the measurement on an authorized working tree.

For the false-positive goal, pin each repository and candidate revision and
record the rule, finding, and reviewer verdict. Report false positives divided
by all adjudicated findings for each rule. Track unresolved reports separately.
Run `python -m tests.score_findings labels.jsonl` with `repository`, `revision`,
`rule`, `fingerprint`, and `verdict` fields per record. Verdicts are
`accepted`, `false_positive`, or `pending`.
Use the [advisory pilot protocol](advisory-pilot.md) to measure accepted cleanup
and triage time, and record adoption of expiry and PR scoping there.
