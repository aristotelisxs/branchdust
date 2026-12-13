"""Dead env vars: declared in an env-template but never referenced in Python."""

from __future__ import annotations

from ..core import Finding, Project, Severity, SourceSpan

__all__ = ["find_dead_env_vars"]


def find_dead_env_vars(project: Project) -> list[Finding]:
    """Report env vars declared in env-templates with no Python reference.



    A var is "used" when it appears in ``os.environ[...]``,

    ``os.environ.get(...)`` or ``os.getenv(...)``.  Anything else is a

    heuristic limit, noted in the evidence.

    """

    graph = project.graph

    if graph is None or project.unknown_references or project.env_references_incomplete:
        return []

    findings: list[Finding] = []

    for name, declared in graph.dead_env_vars():
        if name in project.uncertain_names or name.casefold() in project.env_casefold:
            continue
        first = declared[0] if declared else None
        locations = [
            f"{path}:{line}" if (line := project.env_lines.get((path, name))) else path
            for path in declared
        ]
        line = project.env_lines.get((first, name)) if first is not None else None

        findings.append(
            Finding(
                kind="env_var",
                severity=Severity.MEDIUM,
                message=(
                    f"Env var `{name}` has no supported literal lookup "
                    "in scanned Python."
                ),
                path=first,
                line=line,
                subject=name,
                previous_message=(
                    f"Env var `{name}` is declared but never referenced "
                    "in Python source."
                ),
                evidence=(
                    f"Declared in {', '.join(locations)}. Checked literal "
                    "Python settings and supported deployment references."
                ),
                confidence="low"
                if (project.skipped_python or project.dynamic_modules)
                else "medium",
                span=SourceSpan(first, line, line) if first and line else None,
                removable=len(declared) == 1
                and not (project.skipped_python or project.dynamic_modules),
            )
        )

    return findings
