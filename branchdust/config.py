"""branchdust configuration: ignores, baseline, and config file (Phase 2b).

The config file is ``.branchdust.toml`` in the scanned root.  It holds:

    ignore.paths = ["tests/", "node_modules/", "**/*.generated.py"]
    baseline.file = "branchdust.baseline"

``ignore.paths`` suppresses findings whose ``path`` matches a pattern.
``baseline.file`` points to a baseline file of known finding fingerprints
that are silently suppressed (for "already known, not blocking CI").

The baseline file is a line-oriented format (one fingerprint per line;
``#`` comments and blank lines ignored).  This keeps it diff-friendly and
easy to commit to a repo.
"""

from __future__ import annotations

import tomllib
from datetime import date
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from .core import Finding

__all__ = [
    "find_config",
    "load_baseline",
    "load_config",
    "write_baseline_file",
]

CONFIG_FILENAME = ".branchdust.toml"


def find_config(root: Path) -> Path | None:
    """Find the current config or fall back to the original filename."""
    for filename in (CONFIG_FILENAME, ".deadweight.toml"):
        path = root / filename
        if path.exists():
            return path
    return None


def load_config(path: Path, *, strict: bool = False) -> dict[str, Any]:
    """Read a ``.branchdust.toml`` file and return a dict of its options.

    A missing file returns an empty dictionary. Strict loading reports
    syntax and option type errors to the caller.
    """
    try:
        with path.open("rb") as source:
            data: dict[str, Any] = tomllib.load(source)
    except FileNotFoundError:
        return {}
    except (ValueError, OSError) as exc:
        if strict:
            raise ValueError(f"{path.name}: {exc}") from exc
        return {}
    if strict:
        _validate_config(data, path.name)
    return data


def _validate_config(data: dict[str, Any], filename: str) -> None:
    for section in ("ignore", "baseline", "api", "flags", "env"):
        if section in data and not isinstance(data[section], dict):
            raise ValueError(f"{filename}: {section} must be a table")
    for section, key in (
        ("ignore", "paths"),
        ("api", "public_modules"),
        ("flags", "call_patterns"),
        ("flags", "files"),
        ("env", "templates"),
    ):
        values = data.get(section, {}).get(key, [])
        if not isinstance(values, list) or not all(
            isinstance(value, str) for value in values
        ):
            raise ValueError(f"{filename}: {section}.{key} must be an array of strings")
    baseline = data.get("baseline", {}).get("file")
    if baseline is not None and (not isinstance(baseline, str) or not baseline.strip()):
        raise ValueError(f"{filename}: baseline.file must be a nonempty string")
    suppressions = data.get("suppress", [])
    if not isinstance(suppressions, list):
        raise ValueError(f"{filename}: suppress must be an array of tables")
    for index, entry in enumerate(suppressions, 1):
        prefix = f"{filename}: suppress entry {index}"
        if not isinstance(entry, dict):
            raise ValueError(f"{prefix} must be a table")
        for key in ("rule", "key", "reason", "path"):
            if key == "rule" or key in entry:
                value = entry.get(key)
                if not isinstance(value, str) or not value.strip():
                    raise ValueError(f"{prefix}.{key} must be a nonempty string")
        if "expires" in entry:
            raw = str(entry["expires"])
            try:
                if date.fromisoformat(raw).isoformat() != raw:
                    raise ValueError
            except ValueError:
                raise ValueError(f"{prefix}.expires must use YYYY-MM-DD") from None


def load_baseline(path: Path) -> set[str]:
    """Read baseline fingerprints from a file.

    The baseline file is line-oriented: one fingerprint per line,
    ``#`` starts a comment, blank lines are ignored.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return set()
    except UnicodeError as exc:
        raise ValueError(f"Could not decode baseline {path} as UTF-8") from exc
    return {
        line
        for raw in text.splitlines()
        if (line := raw.strip()) and not line.startswith("#")
    }


def write_baseline_file(path: Path, findings: list[Finding]) -> None:
    """Write a baseline file for the given findings.

    Each line is a finding fingerprint.  Sorted for determinism.
    """
    fps = sorted({f.fingerprint() for f in findings})
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=path.parent, delete=False
        ) as stream:
            temporary = Path(stream.name)
            stream.write("\n".join(fps) + ("\n" if fps else ""))
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
