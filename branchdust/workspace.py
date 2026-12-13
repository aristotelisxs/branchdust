"""Load per-directory configuration while keeping one cross-package scan."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from .config import CONFIG_FILENAME, find_config, load_baseline, load_config
from .core import SKIP_DIRS, AnalysisOptions, Finding, Severity, _should_keep


@dataclass(frozen=True)
class Scope:
    """A config file and the subtree where its filters apply."""

    path: Path
    prefix: str
    config: dict[str, Any]

    def relative(self, path: str) -> str | None:
        """Return a path relative to the scope, or None outside it."""
        return path.removeprefix(self.prefix) if path.startswith(self.prefix) else None


def load_scopes(root: Path) -> list[Scope]:
    """Discover root and package overrides without following directory symlinks."""
    scopes = []
    for path, dirs, files in os.walk(root):
        parent = Path(path)
        dirs[:] = sorted(
            d for d in dirs if d not in SKIP_DIRS and not (parent / d).is_symlink()
        )
        if CONFIG_FILENAME not in files and ".deadweight.toml" not in files:
            continue
        config = find_config(parent)
        if config is not None:
            if config.is_symlink():
                raise ValueError(f"Configuration symlinks are unsupported: {config}")
            prefix = "" if parent == root else parent.relative_to(root).as_posix() + "/"
            scopes.append(Scope(config, prefix, load_config(config, strict=True)))
    return scopes


def scan_options(scopes: list[Scope], as_of: date) -> AnalysisOptions:
    """Collect configured public surfaces, provider signatures, and templates."""
    return AnalysisOptions(
        public_modules=tuple(
            scope.prefix + module
            for scope in scopes
            for module in scope.config.get("api", {}).get("public_modules", [])
        ),
        flag_scopes=tuple(
            (scope.prefix, tuple(configured))
            for scope in scopes
            if (configured := scope.config.get("flags", {}).get("call_patterns"))
            is not None
        ),
        env_templates=tuple(
            scope.prefix + template
            for scope in scopes
            for template in scope.config.get("env", {}).get("templates", [])
        ),
        as_of=as_of,
        flag_files=tuple(
            scope.prefix + file
            for scope in scopes
            for file in scope.config.get("flags", {}).get("files", [])
        ),
    )


def _expired(entry: dict[str, Any], as_of: date) -> bool:
    expiry = entry.get("expires")
    return expiry is not None and date.fromisoformat(str(expiry)) < as_of


def filter_findings(
    findings: list[Finding], scopes: list[Scope], as_of: date, *, use_baselines: bool
) -> list[Finding]:
    """Apply local ignores/suppressions and the closest configured baseline."""
    diagnostics = []
    baselines: dict[Path, set[str]] = {}
    for scope in scopes:
        entries = scope.config.get("suppress", [])
        if any(_expired(entry, as_of) for entry in entries):
            lines = [
                line
                for line, text in enumerate(
                    scope.path.read_text(encoding="utf-8").splitlines(), 1
                )
                if re.match(r"^\s*\[\[\s*suppress\s*\]\]", text)
            ]
            for index, entry in enumerate(entries):
                if _expired(entry, as_of):
                    key = entry.get("key")
                    label = entry["rule"] + (f"/{key}" if key else "")
                    diagnostics.append(
                        Finding(
                            "stale_suppression",
                            Severity.LOW,
                            f"Suppression for {label} expired on {entry['expires']}.",
                            scope.prefix + scope.path.name,
                            lines[index] if index < len(lines) else 1,
                            "Expired suppressions no longer hide findings.",
                            subject=key or entry["rule"],
                            confidence="high",
                        )
                    )
        if use_baselines and (name := scope.config.get("baseline", {}).get("file")):
            baselines[scope.path] = load_baseline(
                scope.path.parent / Path(name).expanduser()
            )
    return [
        finding
        for finding in [*findings, *diagnostics]
        if _keep(finding, scopes, as_of, baselines)
    ]


def _keep(
    finding: Finding, scopes: list[Scope], as_of: date, baselines: dict[Path, set[str]]
) -> bool:
    from dataclasses import replace

    for scope in reversed(scopes):
        relative = scope.relative(finding.path or "")
        if relative is None:
            continue
        local = replace(finding, path=relative) if finding.path is not None else finding
        if not _should_keep(local, scope.config.get("ignore", {}).get("paths", [])):
            return False
        if any(
            entry["rule"] == finding.kind
            and entry.get("key") in (None, finding.subject)
            and entry.get("path", relative) == relative
            and not _expired(entry, as_of)
            for entry in scope.config.get("suppress", [])
        ):
            return False
    for scope in reversed(scopes):
        relative = scope.relative(finding.path or "")
        if relative is not None and scope.path in baselines:
            baseline = baselines[scope.path]
            local = (
                replace(finding, path=relative) if finding.path is not None else finding
            )
            return not (finding.is_baselined(baseline) or local.is_baselined(baseline))
    return True
