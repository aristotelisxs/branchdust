"""Collect Python syntax and declared environment keys without executing code."""

from __future__ import annotations

import ast
import os
import re
import stat
import tokenize
from collections import Counter
from pathlib import Path

from .bindings import binding_counts
from .core import SKIP_DIRS, Project, ScanIssue

__all__ = ["collect"]

ENV_FILE_NAMES = {".env.example", ".env.sample", ".env.local.example"}
_NAME = re.compile(r"[A-Za-z_]\w*")


def _env_keys(path: Path) -> dict[str, int]:
    """Return template keys and their line numbers without retaining values."""
    keys: dict[str, int] = {}
    for line, raw in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        declaration = raw.strip()
        if declaration.lower().startswith("export "):
            declaration = declaration[7:].strip()
        name, separator, _ = declaration.partition("=")
        name = name.strip()
        if separator and _NAME.fullmatch(name):
            keys.setdefault(name, line)
    return keys


_Imports = dict[str, tuple[str, tuple[int, int]]]


def _os_imports(body: list[ast.stmt], counts: Counter[str]) -> _Imports:
    imports: _Imports = {}
    for statement in body:
        if isinstance(statement, ast.Import):
            candidates = [
                (alias.asname or "os", "os")
                for alias in statement.names
                if alias.name == "os"
            ]
        elif (
            isinstance(statement, ast.ImportFrom)
            and statement.level == 0
            and statement.module == "os"
        ):
            candidates = [
                (alias.asname or alias.name, f"os.{alias.name}")
                for alias in statement.names
                if alias.name in {"environ", "getenv"}
            ]
        else:
            continue
        for name, target in candidates:
            if counts[name] == 1:
                imports[name] = (target, (statement.lineno, statement.col_offset))
    return imports


def _os_target(expression: ast.expr, imports: _Imports) -> str:
    attributes: list[str] = []
    while isinstance(expression, ast.Attribute):
        attributes.append(expression.attr)
        if len(attributes) > 2:
            return ""
        expression = expression.value
    if isinstance(expression, ast.Name):
        binding = imports.get(expression.id)
        if binding and binding[1] < (expression.lineno, expression.col_offset):
            return ".".join([binding[0], *reversed(attributes)])
    return ""


def _lookup(node: ast.AST, imports: _Imports) -> tuple[str, str] | None:
    key: ast.expr | None = None
    target = ""
    if isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Load):
        if _os_target(node.value, imports) == "os.environ":
            target = "os.environ"
            key = node.slice
    elif isinstance(node, ast.Call):
        target = _os_target(node.func, imports)
        if target in {"os.getenv", "os.environ.get"}:
            if node.args:
                key = node.args[0]
            else:
                key = next((kw.value for kw in node.keywords if kw.arg == "key"), None)
    if isinstance(key, ast.Constant) and isinstance(key.value, str):
        return (target, key.value)
    return None


def _collect_refs(tree: ast.Module) -> set[str]:
    """Find literal env reads through unambiguous, directly imported bindings."""
    counts = binding_counts(tree)
    if counts is None:
        return set()
    reads: list[tuple[str, str]] = []
    mutations: set[str] = set()
    stack: list[tuple[ast.AST, _Imports]] = [(tree, _os_imports(tree.body, counts))]
    while stack:
        node, imports = stack.pop()
        if lookup := _lookup(node, imports):
            reads.append(lookup)
        if isinstance(node, ast.Attribute) and isinstance(
            node.ctx, (ast.Store, ast.Del)
        ):
            mutations.add(_os_target(node, imports))
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            body_ids = {id(stmt) for stmt in node.body}
            local = imports | _os_imports(node.body, counts)
            stack.extend(
                (child, local if id(child) in body_ids else imports)
                for child in ast.iter_child_nodes(node)
            )
        else:
            stack.extend((child, imports) for child in ast.iter_child_nodes(node))
    if "os.environ" in mutations:
        mutations.add("os.environ.get")
    return {key for target, key in reads if target not in mutations}


def _collect_python(project: Project, path: Path, rel: str) -> None:
    project.py_files.append(rel)
    try:
        with tokenize.open(path) as source:
            contents = source.read()
    except (SyntaxError, UnicodeError):
        project.skipped_python.append(ScanIssue(rel, "could not decode Python source"))
        return
    except OSError:
        project.skipped_python.append(ScanIssue(rel, "could not read Python source"))
        return
    try:
        tree = ast.parse(contents)
    except (SyntaxError, ValueError, RecursionError):
        project.skipped_python.append(ScanIssue(rel, "could not parse Python source"))
        return
    project.modules[rel] = tree
    project.env_refs.update(_collect_refs(tree))


def _collect_template(project: Project, path: Path, rel: str) -> None:
    try:
        keys = _env_keys(path)
    except (OSError, UnicodeError):
        project.skipped_inputs.append(ScanIssue(rel, "could not read env template"))
        return
    project.env_files.append(rel)
    for name, line in keys.items():
        project.declared_env.setdefault(name, []).append(rel)
        project.env_lines[rel, name] = line


def _file_skip_reason(path: Path) -> str | None:
    try:
        mode = path.lstat().st_mode
    except OSError:
        return "could not inspect file"
    if stat.S_ISLNK(mode):
        return "symbolic link skipped"
    if not stat.S_ISREG(mode):
        return "not a regular file"
    return None


def collect(root: Path) -> Project:
    """Gather project facts and record relevant inputs that could not be read."""
    project = Project(root=root)

    def directory_error(error: OSError) -> None:
        rel = (
            Path(error.filename).relative_to(root).as_posix() if error.filename else "."
        )
        project.skipped_python.append(ScanIssue(rel, "could not read directory"))

    for directory, dirs, filenames in os.walk(root, onerror=directory_error):
        parent = Path(directory)
        dirs[:] = sorted(
            name
            for name in dirs
            if name not in SKIP_DIRS and not (parent / name).is_symlink()
        )
        for name in sorted(filenames):
            path = parent / name
            rel = path.relative_to(root).as_posix()
            python = path.suffix == ".py"
            template = name.lower() in ENV_FILE_NAMES
            workflow = parent == root / ".github" / "workflows" and path.suffix in {
                ".yml",
                ".yaml",
            }
            if not (python or template or workflow):
                continue
            if reason := _file_skip_reason(path):
                skipped = project.skipped_python if python else project.skipped_inputs
                skipped.append(ScanIssue(rel, reason))
            elif python:
                _collect_python(project, path, rel)
            elif template:
                _collect_template(project, path, rel)
            else:
                project.workflow_files.append(rel)
    for paths in project.declared_env.values():
        paths.sort()
    return project
