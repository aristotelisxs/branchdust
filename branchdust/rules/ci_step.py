"""Find inactive steps and questionable job dependencies in GitHub workflows."""

from __future__ import annotations

from ..core import CleanupAnchor, Finding, Project, Severity, SourceSpan

__all__ = ["find_dead_ci_steps"]


def find_dead_ci_steps(project: Project) -> list[Finding]:
    """Report dead steps and opt-in checks for jobs and their dependencies."""
    graph = project.graph
    if graph is None:
        return []

    findings: list[Finding] = []
    linked: dict[str, list[CleanupAnchor]] = {}
    for path, jobs in graph.workflows.items():
        for job in jobs.values():
            for called_path in job.local_uses:
                linked.setdefault(called_path[2:].rstrip("/"), []).append(
                    CleanupAnchor("ci_step", job.id, path, job.line)
                )
    for path, jobs in graph.workflows.items():
        anchors = {
            job_id: CleanupAnchor("ci_step", job_id, path, job.line)
            for job_id, job in jobs.items()
        }
        for job_id, job in jobs.items():
            anchor = anchors[job_id]
            for line, name, reason, end, editable in job.dead_steps:
                if reason == "if_false":
                    message = f"Step `{name}` in job `{job_id}` never runs (if: false)."
                    evidence = "Literal false condition. Verify intent before removal."
                elif reason == "empty_run":
                    message = (
                        f"Step `{name}` in job `{job_id}` runs an empty "
                        "command (no-op)."
                    )
                    evidence = "The run command is empty."
                else:
                    message = f"Pipeline item `{name}` is statically disabled."
                    evidence = f"Matched a literal {reason} condition."
                calling = linked.get(path) or linked.get(path.rpartition("/")[0])
                findings.append(
                    Finding(
                        kind="ci_step",
                        severity=Severity.MEDIUM,
                        message=message,
                        path=path,
                        line=line,
                        subject=job_id,
                        evidence=evidence,
                        anchor=anchor,
                        related_anchor=calling[0] if calling else None,
                        span=SourceSpan(path, line, end),
                        removable=editable and reason == "if_false",
                        confidence="high",
                    )
                )

            if not project.aggressive:
                continue
            if job.is_dead():
                findings.append(
                    Finding(
                        kind="ci_step",
                        severity=Severity.MEDIUM,
                        message=f"Job `{job_id}` has no steps (no-op).",
                        path=path,
                        line=job.line,
                        subject=job_id,
                        evidence="The job has no steps or reusable workflow call.",
                        anchor=anchor,
                    )
                )
            for need in job.needs:
                target = jobs.get(need)
                if target is None:
                    severity = Severity.HIGH
                    message = f"Job `{job_id}` needs nonexistent job `{need}`."
                    evidence = "The referenced job ID is absent from this workflow."
                elif target.is_dead():
                    severity = Severity.LOW
                    message = f"Job `{job_id}` needs dead job `{need}`."
                    evidence = (
                        f"The needs entry points to {path}:{target.line}, "
                        "which has no steps or reusable workflow call."
                    )
                else:
                    continue
                findings.append(
                    Finding(
                        kind="ci_step",
                        severity=severity,
                        message=message,
                        path=path,
                        line=job.needs_line,
                        subject=job_id,
                        evidence=evidence,
                        anchor=anchor,
                        related_anchor=anchors.get(need),
                    )
                )
    return findings
