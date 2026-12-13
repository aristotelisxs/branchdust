"""Read Git diffs without running project hooks, filters, or diff drivers."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

from .core import Finding


def _git(root: Path, *args: str) -> str:
    env = dict(os.environ)
    env["GIT_OPTIONAL_LOCKS"] = "0"
    env["GIT_TERMINAL_PROMPT"] = "0"
    proc = subprocess.run(
        ["git", "-c", "core.fsmonitor=false", "-c", "core.quotePath=false", *args],
        cwd=root,
        env=env,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
    )
    if proc.returncode:
        raise ValueError(
            f"--changed-since: {proc.stderr.strip() or 'Git command failed'}"
        )
    return proc.stdout


def changed_findings(root: Path, ref: str, findings: list[Finding]) -> list[Finding]:
    """Keep findings in changed files and candidates named in removed lines."""
    commit = _git(
        root, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}"
    ).strip()
    base = _git(root, "merge-base", commit, "HEAD").strip()
    flags = ("--no-ext-diff", "--no-textconv", "--no-renames", "--relative")
    changed = set(
        _git(root, "diff", *flags, "--name-only", "-z", base, "HEAD", "--", ".").split(
            "\0"
        )
    )
    patch = _git(root, "diff", *flags, "--unified=0", base, "HEAD", "--", ".")
    removed = {
        name
        for line in patch.splitlines()
        if line.startswith("-") and not line.startswith("---")
        for name in re.findall(r"[A-Za-z_]\w*", line[1:])
    }
    return [
        finding
        for finding in findings
        if finding.path in changed
        or finding.subject in removed
        or (finding.anchor is not None and finding.anchor.path in changed)
        or (
            finding.related_anchor is not None
            and finding.related_anchor.path in changed
        )
    ]
