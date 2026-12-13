# BranchDust 0.1.0 release specification

Prepare BranchDust for an advisory alpha on PyPI. The target user maintains a Python service with env templates, local feature flags, and GitHub Actions. A successful first run produces evidence-backed cleanup candidates that the maintainer can verify against the checkout.

## Implementation constraints

Read [AGENTS.md](../AGENTS.md) before changing code. Preserve the typed Python API, deterministic ordering, and per-rule exception isolation. Analyze target files as data. Never import or execute the target project, read its real `.env`, or require network access during a scan. Keep the base install dependency-free and PyYAML optional through `[ci]`. Use synthetic fixtures for regressions. Preserve existing CLI output and configuration semantics unless a change is specified below. Leave unrelated working-tree files alone.

## 1. Restore confidence in findings

### Constant flags

Update [the reference graph](../branchdust/graph.py) and [flag rule](../branchdust/rules/flag.py) so a finding requires a provable Boolean binding at the branch. A conservative first implementation can restrict findings to same-module uses after an unambiguous literal assignment. For nested use sites, account for Python name binding or skip sites whose binding cannot be resolved. Treat possible writes, deletion, and unresolved binding as reasons to abstain. Keep the evidence tied to the assignment and report the condition's source line.

Add negative fixtures for a parameter or local variable shadowing a module flag, a nonliteral reassignment, a conditional write, and a branch evaluated before the assignment. Add positive fixtures for a proven literal guard and its negation. Preserve the existing distinction between an unreachable branch and a redundant guard where the scanner can prove it.

### Environment variables and incomplete scans

Extend [the collector](../branchdust/collect.py) to recognize direct imports and aliases of `os.getenv` and `os.environ` when their bindings are unambiguous and the key is a literal. Preserve exact key spelling. Cover existing qualified patterns, aliased imports, shadowed imports, and dynamic keys with fixtures. Document unsupported settings frameworks, indirect lookups, and consumers in deployment configuration or shell scripts.

Report skipped Python files with a relative path and reason. Cover invalid syntax, decoding failures, and unreadable files. A scan that skips relevant inputs must indicate incomplete coverage in human and JSON output. Suppress absence-based env and code findings when skipped Python files could contain a reference. Word env findings as missing a reference in the supported lookup forms, and include the template location as evidence. Emit template keys and locations without template values. Test a malformed file containing an otherwise recognizable env lookup and verify that the corresponding key is never reported as confidently unused.

### Optional CI and dead-code checks

When PyYAML is absent, indicate that workflow checks are unavailable if workflow files were discovered. Distinguish invalid workflow files from workflows that were checked successfully. Check the aggressive CI rule against valid reusable-workflow jobs using job-level `uses`, which can legitimately have no `steps`. Describe dead-code findings as candidates within the scanned tree. Preserve the aggressive opt-in for public symbols and document dynamic registration, decorators, and external consumers as coverage limits.

## 2. Make onboarding and baselines reliable

- Fix the [README](../README.md) quickstart to use `branchdust .`, `branchdust . --json`, and `pip install "branchdust[ci]"` for GitHub Actions workflow analysis. Show real output from a small fixture and describe all four implemented rule categories, aggressive mode, path ignores, baselines, SARIF, and cleanup groups.
- Make invalid scan paths and malformed config produce actionable CLI errors on stderr with a nonzero exit and no traceback. Validate the types of known TOML settings and identify the offending key. Preserve the library API's exception for invalid scan roots. Document the distinction between input errors, successful scans, and finding-triggered exits from `--fail-on`.
- In [the CLI](../branchdust/cli.py), write `--baseline-update FILE` from the current findings after path ignores and before baseline suppression. Use the freshly written baseline for the same invocation, including when `--fail-on` is set. Preserve the fingerprint format. Test a write, a reload, a newly introduced finding, and an ignored path. Resolve TOML baseline paths relative to the scanned config's directory and explicit CLI paths relative to the working directory. Document this path convention and check existing callers before changing it.
- Present `--fail-on` as an explicit opt-in after triage. Show the advisory adoption path first and document that the flag gates on any unsuppressed finding.

## 3. Repair SARIF and the GitHub Action

- In [the exporter](../branchdust/sarif.py), emit `version: "2.1.0"` and a `runs` array with the tool driver and results in each run. Use valid SARIF levels, including `note` for `LOW`. Preserve evidence in a schema-supported field and emit repository-relative artifact URIs. Validate empty and populated reports, including findings without a location, against the SARIF 2.1.0 schema. Use the [GitHub-supported SARIF subset](https://docs.github.com/en/code-security/reference/code-scanning/sarif-files/sarif-support) when choosing fields.
- Put the [local action](../.github/actions/branchdust/action.yml) in a directory containing `action.yml` and use `runs.using: composite`. Reference its directory from the [workflow](../.github/workflows/ci.yml). Test the current checkout using `.[ci]` before the package exists on PyPI.
- Upload SARIF once, with the permissions required by the upload step. Verify the analysis and upload on a workflow run with code scanning enabled and document the expected behavior where upload permissions are unavailable. Keep scan-only output usable in those contexts.

## 4. Verify the distribution

- Align `requires-python`, classifiers, and CI. The existing Python 3.11 minimum is the default for this release. Remove the 3.10 install job and classifier, and test 3.14 before advertising it.
- Run workflow-analysis tests with `.[dev,ci]` and add a base-install smoke test without PyYAML. Verify an installed wheel from outside the checkout so the working tree cannot mask packaging errors.
- Confirm copyright attribution with the maintainer before adding the MIT license text. Use an SPDX license expression and a compatible setuptools minimum. Ensure both archives contain the license, the wheel contains `py.typed`, and the CLI entry point is present.
- Keep the logo in the GitHub README. Use an absolute image URL that resolves from the released project page and verify the rendering. Include the asset in the source distribution if its bundled README still uses a relative link.
- Confirm the intended PyPI project name and publishing access. Build the wheel and source distribution and run `twine check --strict`. Smoke-test the README commands against the installed package on a synthetic project. Leave the external release to the maintainer.

## Release acceptance

- Run the four checks in `AGENTS.md` and record results. Report failures caused by existing untracked files without modifying those files. Verify a clean checkout in the supported Python CI matrix.
- Run the regression fixtures above and confirm repeatable JSON and SARIF ordering for identical inputs and enabled rules. Include a rule-exception fixture that produces a low-severity error finding while the other rules continue.
- Verify that the quickstart succeeds from a clean wheel installation, that baseline updates behave as documented, and that GitHub accepts one SARIF upload produced from the checkout.
- Before calling the release ready, record any unverified distribution or workflow steps and distinguish those from completed checks.

## After the alpha

1. **Targeted suppression and CI controls.** Add per-key and per-rule suppressions with optional reasons, then consider a severity threshold for CI. Keep `--fail-on` compatible, and test the interaction with path ignores, baselines, and every output format.
2. **Evidence-backed cleanup groups.** Link related findings when a supported reference actually connects them, such as a literal env read controlling a local branch. Treat matching names across unrelated modules or workflows as insufficient evidence. Include the connecting locations in machine-readable output so maintainers can review why each group exists.
3. **Support the settings patterns users actually use.** Pilot in report-only mode on several consenting Python service repos. Track accepted findings, recurring false positives, useful findings unique to BranchDust, and time to triage. Use that evidence to pick the next settings or deployment integration. Keep the analyzer static and prefer explicit, testable patterns.

Keep these follow-ups out of the first release unless pilot feedback shows one is needed to make the advisory workflow viable.

Use the [advisory pilot protocol](advisory-pilot.md) to collect the evidence for the next settings integration.
