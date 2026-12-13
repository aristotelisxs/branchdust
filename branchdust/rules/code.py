"""Find Python definitions outside the statically reachable module graph."""

from __future__ import annotations

from ..core import CleanupAnchor, Finding, Project, Severity, SourceSpan
from ..symbols import unreachable

__all__ = ["find_dead_code"]


def find_dead_code(project: Project) -> list[Finding]:
    """Report unreachable top-level definitions and group connected candidates."""
    graph = project.graph
    if graph is None:
        return []
    dead_lines: dict[str, dict[int, CleanupAnchor]] = {}
    for path, usage, _ in graph.dead_flag_usages():
        if usage.span and usage.kind == "if":
            anchor = CleanupAnchor(
                "flag", usage.name, path, usage.assignment_line or usage.line
            )
            for line in range(usage.span[0], usage.span[1] + 1):
                dead_lines.setdefault(path, {})[line] = anchor
    findings: list[Finding] = []
    for symbol, cluster in unreachable(project, dead_lines):
        node = symbol.node
        private = node.name.startswith("_")
        visibility = "Private" if private else "Public"
        suffix = "" if private else " (aggressive mode)"
        previous = (
            f"Private top-level `{node.name}` has no references in the project."
            if private
            else f"Public top-level `{node.name}` has no in-repo references "
            "(aggressive mode)."
        )
        findings.append(
            Finding(
                kind="code",
                severity=Severity.LOW if private else Severity.MEDIUM,
                message=f"{visibility} top-level `{node.name}` is unreachable{suffix}.",
                previous_message=previous,
                path=symbol.path,
                line=node.lineno,
                evidence=(
                    "No path from a recognized entry point. "
                    "Check dynamic and external callers."
                ),
                subject=node.name,
                anchor=symbol.anchor,
                cluster=cluster,
                span=SourceSpan(
                    symbol.path, node.lineno, node.end_lineno or node.lineno
                ),
                confidence="medium"
                if private
                and not project.skipped_python
                and symbol.path not in project.dynamic_modules
                else "low",
            )
        )
    return findings
