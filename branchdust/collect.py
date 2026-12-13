"""Collect Python syntax and declared environment keys without executing code."""

from __future__ import annotations

import ast
import os
import re
import stat
import tokenize
import tomllib
from collections import Counter
from datetime import date
from pathlib import Path, PurePosixPath

from .bindings import binding_counts
from .core import SKIP_DIRS, AnalysisOptions, Project, ScanIssue
from .frameworks import deployment_reads, deployment_source, settings_reads
from .lifecycle import FLAG_FILES, declared_flags

__all__ = ["collect"]

ENV_FILE_NAMES = {
    ".env.example",
    ".env.sample",
    ".env.local.example",
    ".env.dist",
    ".env.template",
}
_NAME = re.compile(r"[A-Za-z_]\w*")
_FLAG_EXPIRY = re.compile(r"#\s*branchdust:\s*expires=(\d{4}-\d{2}-\d{2})\s*$")
_DYNAMIC = re.compile(
    r"\b(?:getattr|setattr|eval|exec|globals|locals|import_module|__import__)\s*\("
    r"|\b(?:getenv|environ\.get)\(\s*[A-Za-z_]\w*"
)


def _env_keys(path: Path) -> dict[str, int]:
    """Return template keys and their line numbers without retaining values."""
    keys: dict[str, int] = {}
    quote = ""
    continued = False
    for line, raw in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        if quote:
            if re.search(r"(?<!\\)" + re.escape(quote), raw):
                quote = ""
            continue
        if continued:
            continued = raw.endswith("\\")
            continue
        declaration = raw.strip()
        if declaration.lower().startswith("export "):
            declaration = declaration[7:].strip()
        name, separator, value = declaration.partition("=")
        name = name.strip()
        if separator and _NAME.fullmatch(name):
            keys.setdefault(name, line)
            value = value.lstrip()
            if value.startswith(("'", '"')):
                delimiter = value[0]
                if not re.search(r"(?<!\\)" + re.escape(delimiter), value[1:]):
                    quote = delimiter
            else:
                continued = value.endswith("\\")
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
        if target in {"os.getenv", "os.environ.get", "os.environ.setdefault"}:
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
        mutations.update({"os.environ.get", "os.environ.setdefault"})
    return {key for target, key in reads if target not in mutations}


def _collect_python(project: Project, path: Path, rel: str) -> None:
    project.py_files.append(rel)
    try:
        with tokenize.open(path) as source:
            contents = source.read()
    except (SyntaxError, UnicodeError):
        project.skipped_python.append(ScanIssue(rel, "could not decode Python source"))
        project.unknown_references = True
        return
    except OSError:
        project.skipped_python.append(ScanIssue(rel, "could not read Python source"))
        project.unknown_references = True
        return
    try:
        tree = ast.parse(contents)
    except (SyntaxError, ValueError, RecursionError):
        project.skipped_python.append(ScanIssue(rel, "could not parse Python source"))
        project.uncertain_names.update(_NAME.findall(contents))
        return
    project.modules[rel] = tree
    if _DYNAMIC.search(contents):
        project.dynamic_modules.add(rel)
    if "branchdust:" in contents:
        from io import StringIO

        try:
            for token in tokenize.generate_tokens(StringIO(contents).readline):
                if token.type != tokenize.COMMENT or not (
                    match := _FLAG_EXPIRY.fullmatch(token.string)
                ):
                    continue
                try:
                    project.flag_expiries[rel, token.start[0]] = date.fromisoformat(
                        match[1]
                    )
                except ValueError:
                    project.skipped_inputs.append(
                        ScanIssue(rel, f"invalid flag expiry on line {token.start[0]}")
                    )
        except tokenize.TokenError:
            pass


def _collect_template(project: Project, path: Path, rel: str) -> None:
    try:
        if path.suffix == ".toml":
            raw = path.read_text(encoding="utf-8-sig")
            pending = [tomllib.loads(raw)]
            names: set[str] = set()
            while pending:
                for key, value in pending.pop().items():
                    if isinstance(value, dict):
                        pending.append(value)
                    else:
                        names.add(key)
            keys = {
                match[1]: line
                for line, text in enumerate(raw.splitlines(), 1)
                if (match := re.match(r"\s*([A-Za-z_]\w*)\s*=", text))
                and match[1] in names
            }
        else:
            keys = _env_keys(path)
    except (OSError, UnicodeError, tomllib.TOMLDecodeError):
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


def _entry_points(project: Project, path: Path, rel: str) -> None:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, tomllib.TOMLDecodeError):
        project.skipped_inputs.append(
            ScanIssue(rel, "could not read project entry points")
        )
        project.unknown_references = True
        return
    stack = [
        data.get("project", {}).get(key, {})
        for key in ("entry-points", "scripts", "gui-scripts")
        if isinstance(data.get("project"), dict)
    ]
    tool = data.get("tool")
    if isinstance(tool, dict) and isinstance(poetry := tool.get("poetry"), dict):
        stack.extend([poetry.get("plugins", {}), poetry.get("scripts", {})])
    while stack:
        value = stack.pop()
        if isinstance(value, dict):
            stack.extend(value.values())
        elif isinstance(value, str) and ":" in value:
            project.entry_points.add(value.split(maxsplit=1)[0])


def collect(root: Path, options: AnalysisOptions | None = None) -> Project:
    """Gather project facts and record relevant inputs that could not be read."""
    project = Project(root=root, options=options or AnalysisOptions())

    def directory_error(error: OSError) -> None:
        rel = (
            Path(error.filename).relative_to(root).as_posix() if error.filename else "."
        )
        project.skipped_python.append(ScanIssue(rel, "could not read directory"))
        project.unknown_references = True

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
            template = (
                name.lower() in ENV_FILE_NAMES
                or name.lower() == "settings.example.toml"
                or rel in project.options.env_templates
            ) and name.lower() != ".env"
            workflow = parent == root / ".github" / "workflows" and path.suffix in {
                ".yml",
                ".yaml",
            }
            posix = PurePosixPath(rel)
            deployment = not template and deployment_source(posix)
            metadata = name == "pyproject.toml"
            flags = name.lower() in FLAG_FILES or rel in project.options.flag_files
            pipeline = (
                workflow
                or rel
                in {
                    ".gitlab-ci.yml",
                    ".gitlab-ci.yaml",
                    "azure-pipelines.yml",
                    "azure-pipelines.yaml",
                    ".circleci/config.yml",
                    ".circleci/config.yaml",
                    ".buildkite/pipeline.yml",
                    ".buildkite/pipeline.yaml",
                }
                or rel in {"action.yml", "action.yaml"}
                or (
                    rel.startswith(".github/actions/")
                    and name in {"action.yml", "action.yaml"}
                )
            )
            if not (python or template or deployment or metadata or pipeline or flags):
                continue
            reason = _file_skip_reason(path)
            if deployment and reason is None:
                project.deployment_files.append(posix)
            if reason:
                skipped = project.skipped_python if python else project.skipped_inputs
                skipped.append(ScanIssue(rel, reason))
                if python or metadata:
                    project.unknown_references = True
                if deployment:
                    project.env_references_incomplete = True
            elif python:
                _collect_python(project, path, rel)
            elif template:
                _collect_template(project, path, rel)
            elif metadata:
                _entry_points(project, path, rel)
            elif pipeline:
                project.workflow_files.append(rel)
            elif flags and not name.lower().startswith(".env"):
                try:
                    project.declared_flags.extend(declared_flags(path, rel))
                except (OSError, UnicodeError, ValueError, RecursionError):
                    project.skipped_inputs.append(
                        ScanIssue(rel, "could not read flag inventory")
                    )
                else:
                    if not deployment:
                        project.extra_files += 1
    if project.declared_env:
        for tree in project.modules.values():
            project.env_refs.update(_collect_refs(tree))
            exact, folded = settings_reads(tree)
            project.env_refs.update(exact)
            project.env_casefold.update(folded)
        _scan_deployment(project)
    for paths in project.declared_env.values():
        paths.sort()
    return project


def _scan_deployment(project: Project) -> None:
    """Scan selected text inputs for env references independently of PyYAML."""
    for path in project.deployment_files:
        rel = path.as_posix()
        try:
            project.env_refs.update(
                deployment_reads(
                    (project.root / rel).read_text(encoding="utf-8-sig"), path
                )
            )
            if rel not in project.workflow_files:
                project.extra_files += 1
        except (OSError, UnicodeError):
            project.skipped_inputs.append(
                ScanIssue(rel, "could not read deployment references")
            )
            project.env_references_incomplete = True
