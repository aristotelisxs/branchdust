"""Static flag inventory and expiration checks."""

from __future__ import annotations

import ast
import json
import re
import tomllib
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any

from .core import Finding, Project, Severity
from .frameworks import dotted, imports_of, literal_string


@dataclass(frozen=True)
class FlagReference:
    """A provider reference whose runtime value is unknown."""

    key: str
    provider: str
    path: str
    line: int
    default: bool | None = None


FLAG_FILES = {"flags.json", "flags.toml", "flags.yml", "flags.yaml"}


def _read_flags(path: Path, text: str) -> Any:
    if path.suffix == ".json":
        return json.loads(text)
    if path.suffix == ".toml":
        return tomllib.loads(text)
    if path.suffix in {".yml", ".yaml"}:
        try:
            import yaml  # type: ignore[import-untyped]
        except ImportError as exc:
            raise ValueError("YAML flag inventory requires branchdust[ci]") from exc
        try:
            return yaml.safe_load(text)
        except (yaml.YAMLError, RecursionError) as exc:
            raise ValueError("invalid YAML flag inventory") from exc
    raise ValueError("expected JSON, TOML, or YAML flag declarations")


def declared_flags(path: Path, rel: str) -> list[FlagReference]:
    """Inventory literal boolean defaults without treating them as runtime truth."""
    text = path.read_text(encoding="utf-8-sig")
    data = _read_flags(path, text)
    if not isinstance(data, dict):
        raise ValueError("expected a mapping of flags")
    fields = data.get("flags", data)
    if not isinstance(fields, dict):
        raise ValueError("expected a mapping in flags")
    result = []
    for key, default in fields.items():
        if not isinstance(key, str) or not isinstance(default, bool):
            continue
        pattern = re.compile(r'^\s*["\']?' + re.escape(key) + r'["\']?\s*[:=]')
        line = next(
            (
                index
                for index, row in enumerate(text.splitlines(), 1)
                if pattern.match(row)
            ),
            1,
        )
        result.append(FlagReference(key, "config default", rel, line, default))
    return result


def flag_references(project: Project) -> list[FlagReference]:
    """Inventory configured provider calls and dotted settings attributes."""
    if not (project.options.flag_patterns or project.options.flag_scopes):
        return []
    out: set[FlagReference] = set()
    for path, tree in project.modules.items():
        patterns = next(
            (
                configured
                for prefix, configured in reversed(project.options.flag_scopes)
                if path.startswith(prefix)
            ),
            project.options.flag_patterns,
        )
        if not patterns:
            continue
        imports = imports_of(tree.body)
        nodes = list(ast.walk(tree))
        callable_nodes = {id(node.func) for node in nodes if isinstance(node, ast.Call)}
        for node in nodes:
            if isinstance(node, ast.Call):
                provider = dotted(node.func)
                key = (
                    literal_string(node.args[0])
                    if node.args
                    else next(
                        (
                            literal_string(arg.value)
                            for arg in node.keywords
                            if arg.arg in {"key", "flag", "flag_key"}
                        ),
                        None,
                    )
                )
            elif isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load):
                provider, key = dotted(node), node.attr
            else:
                continue
            root, sep, suffix = provider.partition(".")
            qualified = imports.get(root, root) + sep + suffix
            if not key or not provider:
                continue
            if isinstance(node, ast.Attribute) and id(node) in callable_nodes:
                continue
            if any(
                fnmatchcase(name, pat)
                for name in (provider, qualified)
                for pat in patterns
            ):
                out.add(FlagReference(key, provider, path, node.lineno))
    return sorted(out, key=lambda ref: (ref.path, ref.line, ref.provider, ref.key))


def expired_flags(project: Project) -> list[Finding]:
    """Report expired source annotations using the supplied analysis date."""
    as_of = project.options.as_of
    if as_of is None:
        return []
    references = {(ref.path, ref.line): ref.key for ref in project.flag_references}
    for path in {path for path, _ in project.flag_expiries}:
        for node in project.modules[path].body:
            if (
                isinstance(node, ast.Assign)
                and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name)
                and isinstance(node.value, ast.Constant)
                and isinstance(node.value.value, bool)
            ):
                references.setdefault((path, node.lineno), node.targets[0].id)
    return [
        Finding(
            "stale_flag",
            Severity.LOW,
            f"Flag review expired on {expires.isoformat()}.",
            path,
            line,
            "A branchdust expiry annotation requests review; runtime state is unknown.",
            subject=references.get((path, line)) or references.get((path, line + 1)),
            confidence="high",
        )
        for (path, line), expires in sorted(project.flag_expiries.items())
        if expires < as_of
    ]
