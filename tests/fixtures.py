"""Test fixtures for dead code + dead CI steps rules."""

from __future__ import annotations

from pathlib import Path


def make_sample_repo(tmp_path: Path) -> Path:
    """Build a small repo exercising code + ci_step findings.

    Layout:
      - src/
          - main.py    : public + private top-level defs, some used some not
          - helpers.py : a private helper used in main, a private helper unused
      - .github/
          - workflows/
              - ci.yml : a job with if:false step, empty-run step, no-steps job,
                          needs on a dead job
    """
    repo = tmp_path / "sample_repo"
    (repo / "src").mkdir(parents=True)
    (repo / ".github" / "workflows").mkdir(parents=True)

    # main.py: _used is referenced in helpers usage; _unused, _helper are private.
    # `public_fn` is referenced below by helpers.py to keep it "alive".
    (repo / "src" / "main.py").write_text(
        """def _used_in_main():
    pass


def _unused_private():
    pass


def public_fn():
    pass


def _another_unused():
    pass


def run():
    _used_in_main()
    helpers.private_helper()
    public_fn()


if __name__ == "__main__":
    run()
"""
    )

    (repo / "src" / "helpers.py").write_text(
        """def private_helper():
    pass


def _orphan_private():
    pass


def helper2():
    private_helper()
"""
    )

    # ci.yml with several dead constructs.
    ci = """name: CI
on: [push]
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - name: Always runs
        run: echo hi
      - name: Never runs
        if: false
        run: echo never
      - name: Empty command
        run: ""
  no_steps_job:
    runs-on: ubuntu-latest
  dependents:
    needs: [no_steps_job]
    runs-on: ubuntu-latest
    steps:
      - name: real
        run: echo real
"""
    (repo / ".github" / "workflows" / "ci.yml").write_text(ci)
    return repo


# Re-export for the test files that build their own fixtures inline.
def empty_repo(tmp_path: Path) -> Path:
    """A repo with no dead constructs (baseline: zero findings)."""
    repo = tmp_path / "clean_repo"
    (repo / "src").mkdir(parents=True)
    (repo / ".github" / "workflows").mkdir(parents=True)

    (repo / "src" / "mod.py").write_text(
        """def helper_a():
    pass


def helper_b():
    helper_a()
"""
    )
    clean_ci = """name: CI
on: [push]
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - name: real
        run: echo real
"""
    (repo / ".github" / "workflows" / "ci.yml").write_text(clean_ci)
    return repo
