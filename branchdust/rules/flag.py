"""Dead flags: always-true / always-false module-level constants in a guard.



A flag is "dead" when a module-level ``X = True`` (or ``X = False``) is used

as the condition of a branch: an always-False flag makes the then-branch

unreachable, an always-True flag makes the else-branch unreachable (or the

guard a no-op).



The *what-is-a-dead-branch* decision lives in the reference graph

(:class:`.graph.ReferenceGraph`); this rule only translates graph results into

findings so the human-readable messages stay stable.

"""

from __future__ import annotations

from ..core import CleanupAnchor, Finding, Project, Severity, SourceSpan

__all__ = ["find_dead_flags"]


def find_dead_flags(project: Project) -> list[Finding]:
    """Report flags whose branch is unreachable or whose guard is a no-op."""

    graph = project.graph

    if graph is None:
        return []

    findings: list[Finding] = []

    for rel, usage, value in graph.dead_flag_usages():
        actual = "True" if value else "False"

        effective = (not value) if usage.negated else value

        if effective:
            if usage.has_orelse:
                message = (
                    f"Flag `{usage.name}` is always {actual}; the else branch "
                    "is unreachable."
                )

                severity: Severity = Severity.MEDIUM

            else:
                message = (
                    f"Flag `{usage.name}` is always {actual}; this guard is a no-op."
                )

                severity = Severity.MEDIUM

        else:
            message = (
                f"Flag `{usage.name}` is always {actual}; the then branch never runs."
            )

            severity = Severity.HIGH

        span = SourceSpan(rel, *usage.span) if usage.span else None
        location = usage.assignment_line or usage.line
        evidence = (
            f"`{usage.name} = {actual}` "
            f"(module-level assignment on line {usage.assignment_line})"
            if usage.assignment_line
            else f"Literal `{actual}` condition on line {usage.line}."
        )
        findings.append(
            Finding(
                kind="flag",
                severity=severity,
                message=message,
                path=rel,
                line=usage.line,
                evidence=evidence,
                subject=usage.name,
                anchor=CleanupAnchor("flag", usage.name, rel, location),
                span=span,
                edit_span=SourceSpan(rel, usage.line, span.end)
                if usage.removable and span
                else None,
                removable=usage.removable,
                confidence="high",
            )
        )

    return findings
