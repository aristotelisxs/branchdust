"""Dead env vars: declared in an env-template but never referenced in Python."""

from __future__ import annotations

from ..core import Finding, Project, Severity

__all__ = ["find_dead_env_vars"]


def find_dead_env_vars(project: Project) -> list[Finding]:
    """Report env vars declared in env-templates with no Python reference.



    A var is "used" when it appears in ``os.environ[...]``,

    ``os.environ.get(...)`` or ``os.getenv(...)``.  Anything else is a

    heuristic limit, noted in the evidence.

    """

    graph = project.graph

    if graph is None or project.skipped_python:
        return []

    findings: list[Finding] = []

    for name, declared in graph.dead_env_vars():
        first = declared[0] if declared else None
        locations = [
            f"{path}:{line}" if (line := project.env_lines.get((path, name))) else path
            for path in declared
        ]

        findings.append(
            Finding(
                kind="env_var",
                severity=Severity.MEDIUM,
                message=(
                    f"Env var `{name}` has no supported literal lookup "
                    "in scanned Python."
                ),
                path=first,
                line=project.env_lines.get((first, name))
                if first is not None
                else None,
                subject=name,
                previous_message=(
                    f"Env var `{name}` is declared but never referenced "
                    "in Python source."
                ),
                evidence=(
                    f"Declared in {', '.join(locations)}. Checked literal "
                    "os.environ and os.getenv lookups."
                ),
            )
        )

    return findings
