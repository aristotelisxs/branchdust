"""Dead code: private module-level functions/classes with no references.



Conservative by default: only *private* symbols (names starting with ``_``)

that are never referenced anywhere in the project are reported — these are

almost never part of the public API and are safe to remove.



When ``project.aggressive`` is ``True`` (opt-in via ``--aggressive``) the rule

also flags *public* top-level symbols with no in-repo references, but marks

them as "verify before removing" because external consumers may still import

them.



Only top-level (module-level) definitions are considered.  Nested helpers are

out of scope (their "dead-ness" is harder to define and less valuable).



The *what-is-dead* decision now lives in the reference graph

(:class:`.graph.ReferenceGraph`); this rule only translates graph results into

findings so the human-readable messages stay stable.

"""

from __future__ import annotations

from ..core import Finding, Project, Severity

__all__ = ["find_dead_code"]


def find_dead_code(project: Project) -> list[Finding]:
    """Report module-level functions/classes that are never referenced."""

    graph = project.graph

    if graph is None or project.skipped_python:
        return []

    findings: list[Finding] = []

    for node in graph.dead_definitions(project.aggressive):
        if node.is_private:
            message = (
                f"Private top-level `{node.name}` has no references in the project."
            )

            severity: Severity = Severity.LOW

            evidence = (
                "No matching reference in the scanned Python files. "
                "Verify dynamic registration and external consumers before removing."
            )

        else:
            message = (
                f"Public top-level `{node.name}` has no in-repo references "
                "(aggressive mode)."
            )

            severity = Severity.MEDIUM

            evidence = (
                "No in-repo references, but external consumers may import it "
                "-- verify before removing."
            )

        findings.append(
            Finding(
                kind="code",
                severity=severity,
                message=message,
                path=node.file,
                line=node.line,
                evidence=evidence,
                subject=node.name,
            )
        )

    return findings
