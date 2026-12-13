# BranchDust 0.1.0 release checklist

Release target is an advisory alpha on PyPI. Complete the unchecked items before publishing. The [release specification](release-spec.md) contains the implementation and acceptance details.

## Already verified

- [x] Renamed the distribution, CLI, Python import, and GitHub Action to `branchdust`. Existing `.deadweight.toml` files still work as a fallback.
- [x] Added the BranchDust logo to the README and source distribution.
- [x] Ran 105 tests, strict mypy, and Ruff lint and formatting for the package and tests after the rename.
- [x] Built the renamed wheel and source distribution, ran `twine check --strict`, and smoke-tested the CLI from an isolated wheel install.
- [x] Validated empty and populated SARIF reports against the SARIF 2.1.0 schema during release implementation. Repeat against the final release candidate.

## Maintainer decisions and access

- [ ] Confirm the exact MIT copyright line and add the full license text in `LICENSE`.
- [ ] Confirm the canonical GitHub repository and that the maintainer can configure Code Scanning and run Actions there. The current checkout has no Git remote.
- [ ] Confirm publishing access for the `branchdust` PyPI project name. The public endpoint returned 404 during the rename. Verify that the intended publishing account can use the name.
- [ ] Prepare release notes covering the four rules, scan coverage limits, the optional `[ci]` extra, and how to start with advisory output. Confirm that the release version, notes, and planned `v0.1.0` tag agree.

## Final candidate checks

- [ ] Run pytest, Ruff lint and formatting, and strict mypy from a clean checkout of the exact candidate. Confirm hosted CI succeeds on Python 3.11–3.14 with `.[dev,ci]`. The local untracked repro scripts can be excluded by using a clean checkout.
- [ ] Build fresh artifacts with `python -m build` and run `twine check --strict` on both files. Verify the MIT license is in both archives, the wheel includes `branchdust/py.typed` and the CLI entry point, and the source archive includes the README logo.
- [ ] Install the candidate wheel outside the checkout. Verify `branchdust .`, JSON, and a baseline write and reload. Test both a base install without PyYAML and an install with the `[ci]` extra on a synthetic fixture.
- [ ] Validate the candidate's SARIF and confirm GitHub accepts one upload from the checkout. Confirm the workflow still preserves the SARIF artifact with Code Scanning uploads disabled.
- [ ] Verify the README commands and logo in GitHub and in a package-page preview. Use a reachable absolute image URL for the package page. If the README or its asset link changes, rebuild and recheck the final artifacts.
- [ ] Record the candidate commit, CI run, SARIF upload result, and exact artifacts the maintainer will publish.

## After publication

- [ ] Install `branchdust==0.1.0` from PyPI into a fresh environment and rerun the quickstart. Check the public package page and release links.
- [ ] Run the [advisory pilot](advisory-pilot.md) when consenting repositories are available. Use the results to prioritize future settings integrations.
