"""branchdust CLI."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from . import scan
from .config import load_baseline, write_baseline_file
from .core import CleanupUnit, Finding, Report, Severity
from .sarif import to_sarif_str
from .workspace import filter_findings, load_scopes, scan_options

__all__ = ["main", "run"]


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="branchdust",
        description=(
            "Find dead weight in Python projects: declared-but-unused env vars "
            "and always-true/always-false feature flags, dead code, and dead "
            "CI steps."
        ),
    )
    parser.add_argument(
        "path",
        nargs="?",
        default=".",
        help="Directory to scan (default: current directory).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print findings as JSON to stdout.",
    )
    parser.add_argument(
        "--sarif",
        metavar="FILE",
        action="append",
        default=[],
        help="Write SARIF 2.1.0 output to FILE (repeatable; for CI upload).",
    )
    parser.add_argument(
        "--fail-on",
        action="store_true",
        help="Exit with status 1 when any findings are present (for CI).",
    )
    parser.add_argument(
        "--fail-on-severity",
        type=str.upper,
        choices=[severity.name for severity in Severity],
        help="Exit with status 1 for unsuppressed findings at or above this severity.",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Print only the one-line summary (omit per-finding evidence).",
    )
    parser.add_argument(
        "--aggressive",
        action="store_true",
        help=(
            "Opt-in: enable more aggressive (second-order) detection in the "
            "code and ci_step rules."
        ),
    )
    parser.add_argument(
        "--ignore",
        action="append",
        default=[],
        metavar="PATTERN",
        help=(
            "Ignore a finding whose path matches PATTERN (repeatable). "
            "Also read from .branchdust.toml (ignore.paths)."
        ),
    )
    parser.add_argument(
        "--baseline",
        metavar="FILE",
        help=(
            "Suppress findings already known from a baseline file "
            "(one fingerprint per line).  Also read from .branchdust.toml "
            "(baseline.file)."
        ),
    )
    parser.add_argument(
        "--baseline-update",
        metavar="FILE",
        help="Write the current findings to a baseline file, then run.",
    )
    parser.add_argument(
        "--units",
        action="store_true",
        help="Print cleanup units (findings grouped by feature/flag/var/job).",
    )
    parser.add_argument(
        "--changed-since", metavar="REF", help="Limit results to a Git change set."
    )
    parser.add_argument(
        "--as-of", type=date.fromisoformat, help="Override the UTC expiry date."
    )
    parser.add_argument(
        "--agent-context", action="store_true", help="Include agent context in JSON."
    )
    parser.add_argument(
        "--lsp", action="store_true", help="Serve editor diagnostics over stdio."
    )
    remediation = parser.add_mutually_exclusive_group()
    remediation.add_argument(
        "--diff", action="store_true", help="Preview supported edits."
    )
    remediation.add_argument(
        "--fix", action="store_true", help="Apply supported edits."
    )
    remediation.add_argument(
        "--suppress-generate",
        action="store_true",
        help="Print TOML suppression scaffolds.",
    )
    return parser


def _impact(unit: CleanupUnit) -> dict[str, int]:
    return {
        "files": len({finding.path for finding in unit.findings if finding.path}),
        "lines": unit.removable_lines,
        "downstream_symbols": sum(finding.kind == "code" for finding in unit.findings),
    }


def _json(report: Report, agent_context: bool = False) -> str:
    units = report.cleanup_units()
    impacts: dict[int, dict[str, int]] = {}
    if agent_context:
        for unit in units:
            impact = _impact(unit)
            impacts.update((id(finding), impact) for finding in unit.findings)

    def item(finding: Finding) -> dict[str, Any]:
        data = _finding_json(finding)
        if agent_context:
            subject = finding.subject or ""
            data.update(
                {
                    "confidence": finding.confidence or "medium",
                    "candidate_search_terms": list(
                        dict.fromkeys(
                            term
                            for term in (
                                subject,
                                subject.lower(),
                                subject.upper(),
                                subject.removeprefix("_"),
                            )
                            if term
                        )
                    ),
                    "blast_radius": impacts.get(
                        id(finding),
                        {
                            "files": int(finding.path is not None),
                            "lines": 0,
                            "downstream_symbols": 0,
                        },
                    ),
                }
            )
        return data

    return json.dumps(
        {
            "count": report.count,
            "files_scanned": report.files_scanned,
            "rules": list(report.rules),
            "incomplete": report.incomplete,
            "skipped": [asdict(issue) for issue in report.skipped],
            "findings": [item(finding) for finding in report.sort()],
            "flag_references": [
                asdict(reference) for reference in report.flag_references
            ],
            "cleanup_units": [
                {
                    "subject": unit.subject,
                    "kind": unit.kind,
                    "removable_lines": unit.removable_lines,
                    "findings": [item(finding) for finding in unit.findings],
                }
                for unit in units
            ],
        },
        indent=2,
    )


def _finding_json(finding: Finding) -> dict[str, Any]:
    result: dict[str, Any] = {
        "kind": finding.kind,
        "severity": finding.severity.name,
        "message": finding.message,
        "path": finding.path,
        "line": finding.line,
        "evidence": finding.evidence,
        "subject": finding.subject,
    }
    if finding.anchor is not None:
        result["anchor"] = asdict(finding.anchor)
    if finding.related_anchor is not None:
        result["related_anchor"] = asdict(finding.related_anchor)
    if finding.span:
        result["span"] = asdict(finding.span)
    return result


def _render(report: Report, quiet: bool) -> str:
    lines: list[str] = [report.summary(), ""]
    for f in report.sort():
        loc = ""
        if f.path:
            loc = f.path
            if f.line is not None:
                loc = f"{loc}:{f.line}"
            loc = f"  [{f.severity.name:9s}] {f.message} ({loc})"
            lines.append(loc)
            if f.evidence and not quiet:
                lines.append(f"            evidence: {f.evidence}")
        else:
            lines.append(f"  [{f.severity.name:9s}] {f.message}")
    return "\n".join(lines).rstrip()


def _render_units(report: Report) -> str:
    units = report.cleanup_units()
    if not units:
        return "No cleanup units (no subject-tagged findings)."
    lines = ["Cleanup units:"]
    for u in units:
        lines.append(u.summary())
        for f in u.findings:
            loc = ""
            if f.path:
                loc = f" ({f.path}:{f.line})" if f.line is not None else f" ({f.path})"
            lines.append(f"    - [{f.severity.name}] {f.message}{loc}")
    return "\n".join(lines)


def suppression_entry(finding: Finding) -> str:
    """Render a TOML table scoped to the finding's current file and key."""
    location = f"{finding.path}:{finding.line or 1}" if finding.path else "scan"
    location = location.replace("\n", " ").replace("\r", " ")
    lines = [f"# {location}", "[[suppress]]", f"rule = {json.dumps(finding.kind)}"]
    for key, value in (("path", finding.path), ("key", finding.subject)):
        if value:
            lines.append(f"{key} = {json.dumps(value, ensure_ascii=False)}")
    lines.extend(['reason = "TODO: explain why this should be suppressed"', ""])
    return "\n".join(lines)


def _scan(args: argparse.Namespace) -> Report:
    root = Path(args.path).expanduser().resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Not a directory: {root}")
    scopes = load_scopes(root)
    as_of = args.as_of or datetime.now(UTC).date()
    report = scan(
        root,
        aggressive=args.aggressive,
        ignore=args.ignore,
        options=scan_options(scopes, as_of),
    )
    report.findings = filter_findings(
        report.findings,
        scopes,
        as_of,
        use_baselines=not (args.baseline or args.baseline_update),
    )
    if args.changed_since:
        from .changes import changed_findings

        report.findings = changed_findings(root, args.changed_since, report.findings)
    if args.baseline_update:
        if args.changed_since or args.diff or args.fix or args.suppress_generate:
            raise ValueError(
                "--baseline-update cannot be combined with PR or remediation mode"
            )
        write_baseline_file(Path(args.baseline_update).expanduser(), report.findings)
        report.findings = []
        return report
    if args.baseline:
        baseline = load_baseline(Path(args.baseline).expanduser())
        report.findings = [f for f in report.findings if not f.is_baselined(baseline)]
    return report


def _output(args: argparse.Namespace, report: Report) -> None:
    if args.suppress_generate:
        print("\n".join(suppression_entry(f) for f in report.sort()), end="")
    elif args.sarif:
        out = to_sarif_str(report)
        for path in args.sarif:
            Path(path).expanduser().write_text(out, encoding="utf-8")
            if not args.quiet:
                print(f"SARIF written to {path}")
        if args.quiet:
            print(report.summary())
    elif args.units:
        print(_render_units(report))
    elif args.json or args.agent_context:
        print(_json(report, args.agent_context))
    elif args.quiet:
        print(report.summary())
    else:
        print(_render(report, quiet=args.quiet))
    if args.sarif or args.units or not (args.json or args.agent_context):
        for issue in report.skipped:
            print(f"Skipped {issue.path}: {issue.reason}", file=sys.stderr)


def run(args: argparse.Namespace) -> int:
    """Execute the scan for ``args`` and return the process exit code."""
    try:
        if args.lsp:
            from .lsp import serve

            return serve()
        report = _scan(args)
        if args.diff or args.fix:
            from .remediation import apply_edits, plan_edits, render_diff

            edits = plan_edits(report)
            if args.diff:
                print(render_diff(report.root, edits), end="")
            elif edits:
                apply_edits(edits)
                report = _scan(args)
        if not args.diff:
            _output(args, report)
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"branchdust: {exc}", file=sys.stderr)
        return 2
    threshold = Severity.LOW if args.fail_on else None
    if threshold is None and args.fail_on_severity:
        threshold = Severity[args.fail_on_severity]
    if threshold is not None:
        return int(any(finding.severity >= threshold for finding in report.findings))
    return 0


def main() -> int:
    """Console entry point."""
    return run(_build_parser().parse_args())


if __name__ == "__main__":
    raise SystemExit(main())
