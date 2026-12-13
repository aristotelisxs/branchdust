"""Core types and the public ``scan`` entry point for branchdust."""

from __future__ import annotations

import ast
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date
from enum import IntEnum
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .graph import ReferenceGraph
    from .lifecycle import FlagReference

Rule = Callable[["Project"], list["Finding"]]

__all__ = [
    "AnalysisOptions",
    "CleanupAnchor",
    "Finding",
    "Project",
    "Report",
    "Rule",
    "ScanIssue",
    "Severity",
    "SourceSpan",
    "scan",
]

# Relative paths of dirs/files that ``collect`` always skips.
SKIP_DIRS = {
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".tox",
    "build",
    "dist",
    "node_modules",
    "site-packages",
}


class Severity(IntEnum):
    """Finding severity, ordered low to high."""

    LOW = 1
    MEDIUM = 2
    HIGH = 3
    CRITICAL = 4


@dataclass(frozen=True)
class ScanIssue:
    """An input that could not be analyzed, with a project-relative path."""

    path: str
    reason: str


@dataclass(frozen=True)
class CleanupAnchor:
    """The source location of a binding or workflow job shared by findings."""

    kind: str
    subject: str
    path: str
    line: int


@dataclass(frozen=True)
class SourceSpan:
    """Inclusive, one-based source line interval."""

    path: str
    start: int
    end: int


@dataclass(frozen=True)
class AnalysisOptions:
    """Explicit analysis inputs. Supply a date to evaluate lifecycle annotations."""

    public_modules: tuple[str, ...] = ()
    flag_patterns: tuple[str, ...] = ()
    as_of: date | None = None
    env_templates: tuple[str, ...] = ()
    flag_files: tuple[str, ...] = ()
    flag_scopes: tuple[tuple[str, tuple[str, ...]], ...] = ()


@dataclass
class Finding:
    """A single dead-weight finding.

    ``kind`` is one of the registered rule kinds (``env_var``, ``flag``,
    ``code``, ``ci_step``).  ``path`` is relative to the scanned root and may
    be ``None`` (e.g. a rule-level note).  ``line`` is the 1-indexed source
    line or ``None``.  ``evidence`` is a short snippet or explanation a human
    (or agent) can act on without re-deriving it.
    """

    kind: str
    severity: Severity
    message: str
    path: str | None = None
    line: int | None = None
    evidence: str | None = None
    subject: str | None = None
    anchor: CleanupAnchor | None = None
    related_anchor: CleanupAnchor | None = None
    previous_message: str | None = None
    span: SourceSpan | None = None
    edit_span: SourceSpan | None = None
    removable: bool = False
    confidence: str | None = None
    cluster: CleanupAnchor | None = None

    def sort_key(self) -> tuple[int, str, str, int]:
        """Deterministic ordering: severity desc, kind, path, line."""
        return (
            -int(self.severity),
            self.kind,
            (self.path or ""),
            (self.line or 0),
        )

    def fingerprint(self) -> str:
        """Return the baseline key for the finding, independent of line number."""
        path = self.path if self.path is not None else "none"
        return f"{self.kind}:{path}:{self.message}"

    def is_baselined(self, baseline: set[str]) -> bool:
        """Match the current fingerprint or the original wording of a finding."""
        if self.fingerprint() in baseline:
            return True
        path = self.path if self.path is not None else "none"
        return (
            self.previous_message is not None
            and f"{self.kind}:{path}:{self.previous_message}" in baseline
        )


@dataclass
class Project:
    """Everything ``scan`` gathers before any rule runs.

    Rules are pure functions of this object, which is what makes them easy to
    test and extend: add a new ``rules/<kind>.py`` with a ``Rule`` and it is
    picked up automatically.
    """

    root: Path
    py_files: list[str] = field(default_factory=list)  # relative paths
    env_files: list[str] = field(default_factory=list)  # relative paths
    modules: dict[str, ast.Module] = field(default_factory=dict)
    # declared env var name -> relative path of the env file declaring it
    declared_env: dict[str, list[str]] = field(default_factory=dict)
    # env var names referenced in Python source (os.environ / os.getenv / .get)
    env_refs: set[str] = field(default_factory=set)
    # Opt-in flag for aggressive detection (rules/code, rules/ci_step).
    aggressive: bool = False
    # Relative paths of workflow files (.github/workflows/*.yml|*.yaml).
    workflow_files: list[str] = field(default_factory=list)
    # The unified reference graph (Phase 1), built by ``scan()`` after
    # collection and queried by the rules for "what is dead".  Kept optional
    # here so a ``Project`` can be constructed without a scan; it is always
    # set before any rule runs.
    graph: ReferenceGraph | None = field(default=None)
    skipped_python: list[ScanIssue] = field(default_factory=list)
    skipped_inputs: list[ScanIssue] = field(default_factory=list)
    env_lines: dict[tuple[str, str], int] = field(default_factory=dict)
    options: AnalysisOptions = field(default_factory=AnalysisOptions)
    uncertain_names: set[str] = field(default_factory=set)
    unknown_references: bool = False
    env_casefold: set[str] = field(default_factory=set)
    entry_points: set[str] = field(default_factory=set)
    extra_files: int = 0
    flag_expiries: dict[tuple[str, int], date] = field(default_factory=dict)
    deployment_files: list[PurePosixPath] = field(default_factory=list)
    env_references_incomplete: bool = False
    dynamic_modules: set[str] = field(default_factory=set)
    flag_references: list[FlagReference] = field(default_factory=list)
    declared_flags: list[FlagReference] = field(default_factory=list)


@dataclass
class Report:
    """The result of a ``scan``: findings plus cheap aggregate views."""

    root: Path
    findings: list[Finding] = field(default_factory=list)
    rules: Sequence[str] = field(default_factory=list)
    files_scanned: int = 0
    skipped: list[ScanIssue] = field(default_factory=list)
    flag_references: list[FlagReference] = field(default_factory=list)

    @property
    def incomplete(self) -> bool:
        """Return whether an input could not be analyzed."""
        return bool(self.skipped)

    def sort(self) -> list[Finding]:
        return sorted(self.findings, key=Finding.sort_key)

    @property
    def counts_by_kind(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for f in self.findings:
            out[f.kind] = out.get(f.kind, 0) + 1
        return out

    @property
    def counts_by_severity(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for f in self.findings:
            out[f.severity.name] = out.get(f.severity.name, 0) + 1
        return out

    @property
    def count(self) -> int:
        return len(self.findings)

    def cleanup_units(self) -> list[CleanupUnit]:
        """Group findings that share a source binding or a workflow dependency."""
        findings = [finding for finding in self.sort() if finding.subject is not None]
        anchors = {finding.anchor for finding in findings if finding.anchor is not None}
        parents = {anchor: anchor for anchor in anchors}

        def representative(anchor: CleanupAnchor) -> CleanupAnchor:
            while parents[anchor] != anchor:
                parents[anchor] = parents[parents[anchor]]
                anchor = parents[anchor]
            return anchor

        for finding in findings:
            source, target = finding.anchor, finding.related_anchor or finding.cluster
            if source is not None and target is not None and target in parents:
                parents[representative(source)] = representative(target)

        groups: dict[CleanupAnchor | int, list[Finding]] = {}
        for index, finding in enumerate(findings):
            key = (
                representative(finding.anchor) if finding.anchor is not None else index
            )
            groups.setdefault(key, []).append(finding)
        return sorted(
            [
                CleanupUnit(
                    subject=key.subject
                    if isinstance(key, CleanupAnchor)
                    else fs[0].subject or "",
                    kind=_dominant_kind(fs),
                    findings=fs,
                )
                for key, fs in groups.items()
            ],
            key=lambda u: (-len(u.findings), (u.kind or ""), u.subject),
        )

    def summary(self) -> str:
        """One-line, human-readable summary (used by the CLI default output)."""
        coverage = (
            f" Scan incomplete ({len(self.skipped)} skipped)." if self.skipped else ""
        )
        if self.count == 0:
            return (
                f"No dead weight found (scanned {self.files_scanned} files).{coverage}"
            )
        parts = ", ".join(f"{k}={v}" for k, v in self.counts_by_kind.items())
        return (
            f"BranchDust found {self.count} issue(s) "
            f"across {self.files_scanned} scanned file(s): {parts}.{coverage}"
        )


def _resolve_rule_modules() -> list[Rule]:
    """Load every registered rule from the ``rules`` package.

    Rules are discovered by importing the ``rules`` package and reading its
    ``RULES`` list (built in ``rules/__init__.py``).  This keeps the public
    API stable while letting a new rule be added with zero changes here.
    """
    from . import rules

    return list(rules.RULES)


def scan(
    root: str | Path,
    aggressive: bool = False,
    ignore: Sequence[str] | None = None,
    baseline: set[str] | None = None,
    *,
    options: AnalysisOptions | None = None,
) -> Report:
    """Scan a project directory for dead weight.

    Walks the tree, collects Python AST + declared env vars, then runs every
    registered rule against the result and returns a :class:`Report`.

    Args:
        root: Directory to scan.
        aggressive: Opt-in; enables more aggressive (second-order) detection
            in the ``code`` and ``ci_step`` rules.

    Returns:
        A :class:`Report` (findings are unsorted; use ``report.sort()``).
    """
    root = Path(root).expanduser().resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Not a directory: {root}")

    from .collect import collect

    project = collect(root, options or AnalysisOptions())
    project.aggressive = aggressive
    from .graph import build_graph  # lazy: .graph imports Project from core
    from .lifecycle import expired_flags, flag_references

    project.graph = build_graph(project)
    project.flag_references = sorted(
        [*flag_references(project), *project.declared_flags],
        key=lambda ref: (ref.path, ref.line, ref.provider, ref.key),
    )
    findings: list[Finding] = []
    rules = _resolve_rule_modules()
    for rule in rules:
        try:
            findings.extend(rule(project))
        except Exception as exc:
            # A bug in a single rule must never take down the whole scan.
            # Emit it as a low-severity `error` finding so the user sees it.
            findings.append(
                Finding(
                    kind="error",
                    severity=Severity.LOW,
                    message=f"Rule {rule.__name__} raised: {exc!r}",
                    evidence=f"Rule {rule.__name__} failed before returning findings.",
                )
            )
    findings.extend(expired_flags(project))
    if ignore:
        findings = [f for f in findings if _should_keep(f, ignore)]
    if baseline:
        findings = [f for f in findings if not f.is_baselined(baseline)]
    return Report(
        root=root,
        findings=findings,
        rules=[r.__name__ for r in rules],
        files_scanned=(
            len(project.modules)
            + len(project.env_files)
            + len(project.graph.workflows)
            + project.extra_files
        ),
        skipped=sorted(
            project.skipped_python + project.skipped_inputs,
            key=lambda issue: (issue.path, issue.reason),
        ),
        flag_references=project.flag_references,
    )


# ----------------------------------------------------------------------
# Phase 3: cleanup units (grouping) and config filtering helpers


@dataclass(frozen=True)
class CleanupUnit:
    """Findings grouped by a source binding or an explicit dependency."""

    subject: str
    kind: str | None = None
    findings: list[Finding] = field(default_factory=list)

    @property
    def removable_lines(self) -> int:
        """Count unique source lines in identified cleanup spans."""
        spans = sorted(
            (f.span.path, f.span.start, f.span.end)
            for f in self.findings
            if f.span is not None
        )
        total, previous_path, previous_end = 0, "", 0
        for path, start, end in spans:
            if path != previous_path:
                previous_path, previous_end = path, 0
            total += max(0, end - max(previous_end, start - 1))
            previous_end = max(previous_end, end)
        return total

    def summary(self) -> str:
        tail = f" (mostly {self.kind})" if self.kind else ""
        lines = (
            f", {self.removable_lines} candidate lines" if self.removable_lines else ""
        )
        label = f"{len(self.findings)} dead weight item(s) related to {self.subject}"
        return label + tail + lines


def _dominant_kind(findings: list[Finding]) -> str | None:
    """The most common rule kind across a unit's findings."""
    counts: dict[str, int] = {}
    for f in findings:
        counts[f.kind] = counts.get(f.kind, 0) + 1
    if not counts:
        return None
    return max(counts.items(), key=lambda kv: (kv[1], kv[0]))[0]


def _should_keep(f: Finding, ignore: Sequence[str]) -> bool:
    """Return False when a finding should be suppressed by an ignore pattern."""
    import fnmatch

    path = f.path or ""
    for pat in ignore:
        # Directory pattern: trailing "/" means "everything under this dir".
        if pat.endswith("/"):
            base = pat[:-1]
            if path == base or path.startswith(base + "/"):
                return False
        # Exact filename or fnmatch pattern (e.g. "**/*.generated.py").
        elif fnmatch.fnmatch(path, pat) or pat in path:
            return False
    return True
