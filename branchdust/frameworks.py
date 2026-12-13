"""Static recognizers for settings libraries and deployment consumers."""

from __future__ import annotations

import ast
import re
from pathlib import PurePosixPath

from .bindings import binding_counts


def dotted(node: ast.AST) -> str:
    """Return a literal dotted name, or an empty string for other expressions."""
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return ""
    return ".".join([node.id, *reversed(parts)])


def imports_of(body: list[ast.stmt]) -> dict[str, str]:
    """Map named imports in a direct statement list to their qualified names."""
    imports: dict[str, str] = {}
    for node in body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".", 1)[0]
                imports[alias.asname or root] = alias.name if alias.asname else root
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            for alias in node.names:
                imports[alias.asname or alias.name] = f"{node.module}.{alias.name}"
    return imports


def literal_string(node: ast.AST | None) -> str | None:
    """Extract a string literal."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _literal_keys(node: ast.AST | None, imports: dict[str, str]) -> set[str]:
    if alias := literal_string(node):
        return {alias}
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return {value for item in node.elts if (value := literal_string(item))}
    if isinstance(node, ast.Call):
        helper = _resolve(node.func, imports)
        if helper in {"pydantic.AliasChoices", "pydantic.aliases.AliasChoices"}:
            return {
                key
                for argument in node.args
                for key in _literal_keys(argument, imports)
            }
        if helper in {"pydantic.AliasPath", "pydantic.aliases.AliasPath"} and node.args:
            first = literal_string(node.args[0])
            return {first} if first else set()
    return set()


def _resolve(node: ast.AST, imports: dict[str, str]) -> str:
    name = dotted(node)
    root, _, suffix = name.partition(".")
    binding = imports.get(root, root)
    return f"{binding}.{suffix}" if suffix else binding


def _pydantic_fields(
    node: ast.ClassDef,
    imports: dict[str, str],
    settings: dict[str, ast.expr],
    fields: dict[str, set[str]],
) -> None:
    settings.update({kw.arg: kw.value for kw in node.keywords if kw.arg})
    for statement in node.body:
        if isinstance(statement, ast.ClassDef) and statement.name == "Config":
            for item in statement.body:
                if isinstance(item, ast.Assign) and isinstance(
                    item.targets[0], ast.Name
                ):
                    settings[item.targets[0].id] = item.value
        if (
            isinstance(statement, ast.Assign)
            and isinstance(statement.targets[0], ast.Name)
            and statement.targets[0].id == "model_config"
            and isinstance(statement.value, ast.Call)
            and _resolve(statement.value.func, imports)
            == "pydantic_settings.SettingsConfigDict"
        ):
            settings.update(
                {kw.arg: kw.value for kw in statement.value.keywords if kw.arg}
            )
    for statement in node.body:
        if not isinstance(statement, ast.AnnAssign) or not isinstance(
            statement.target, ast.Name
        ):
            continue
        name = statement.target.id
        annotation = statement.annotation
        if isinstance(annotation, ast.Subscript):
            annotation = annotation.value
        if (
            name.startswith("_")
            or name == "model_config"
            or _resolve(annotation, imports)
            in {"typing.ClassVar", "typing_extensions.ClassVar"}
        ):
            continue
        aliases: set[str] = set()
        if isinstance(statement.value, ast.Call) and _resolve(
            statement.value.func, imports
        ) in {"pydantic.Field", "pydantic.fields.Field"}:
            for kw in statement.value.keywords:
                if kw.arg in {"alias", "validation_alias", "env"}:
                    aliases.update(_literal_keys(kw.value, imports))
        fields[name] = aliases


def settings_reads(tree: ast.Module) -> tuple[set[str], set[str]]:
    """Recognize supported literal framework lookups and Pydantic field mappings."""
    imports = imports_of(tree.body)
    if not any(
        value.split(".")[0]
        in {
            "pydantic",
            "pydantic_settings",
            "environ",
            "decouple",
            "starlette",
            "dynaconf",
        }
        for value in imports.values()
    ):
        return set(), set()
    counts = binding_counts(tree)
    if counts is None:
        return set(), set()
    imports = {key: value for key, value in imports.items() if counts[key] == 1}
    exact: set[str] = set()
    folded: set[str] = set()
    prefixes: dict[str, str] = {}
    classes: dict[str, tuple[dict[str, ast.expr], dict[str, set[str]]]] = {}
    base_classes = {"pydantic.BaseSettings", "pydantic_settings.BaseSettings"}
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            base_names = [_resolve(base, imports) for base in node.bases]
            if any(base in base_classes or base in classes for base in base_names):
                settings: dict[str, ast.expr] = {}
                fields: dict[str, set[str]] = {}
                for base in reversed(base_names):
                    if base in classes:
                        inherited_settings, inherited_fields = classes[base]
                        settings.update(inherited_settings)
                        fields.update(inherited_fields)
                _pydantic_fields(node, imports, settings, fields)
                classes[node.name] = (settings, fields)
                case = settings.get("case_sensitive")
                keys = (
                    exact
                    if isinstance(case, ast.Constant) and case.value is True
                    else folded
                )
                prefix = literal_string(settings.get("env_prefix")) or ""
                for field, aliases in fields.items():
                    keys.update(aliases or {prefix + field})
        if not isinstance(node, ast.Assign) or not isinstance(node.value, ast.Call):
            continue
        target = node.targets[0]
        if not isinstance(target, ast.Name) or counts[target.id] != 1:
            continue
        constructor = _resolve(node.value.func, imports)
        if constructor in {
            "environ.Env",
            "environ.FileAwareEnv",
            "starlette.config.Config",
        }:
            imports[target.id] = constructor
        elif constructor == "dynaconf.Dynaconf":
            prefix_arg = next(
                (kw.value for kw in node.value.keywords if kw.arg == "envvar_prefix"),
                None,
            )
            dynaconf_prefix = literal_string(prefix_arg)
            prefixes[target.id] = (
                "DYNACONF_"
                if prefix_arg is None
                else (f"{dynaconf_prefix}_" if dynaconf_prefix else "")
            )
    for expression in ast.walk(tree):
        if isinstance(expression, ast.Call) and expression.args:
            name = _resolve(expression.func, imports)
            key = literal_string(expression.args[0])
            if not key:
                continue
            if name in {
                "environ.Env",
                "environ.FileAwareEnv",
                "starlette.config.Config",
                "decouple.config",
                "dynaconf.settings.get",
            } or name.startswith(("environ.Env.", "environ.FileAwareEnv.")):
                exact.add(key)
            owner, _, method = dotted(expression.func).partition(".")
            if owner in prefixes and method == "get":
                folded.add(prefixes[owner] + key)
        elif isinstance(expression, ast.Attribute) and isinstance(
            expression.ctx, ast.Load
        ):
            owner = dotted(expression.value)
            if owner in prefixes and expression.attr.isupper():
                folded.add(prefixes[owner] + expression.attr)
    return exact, {key.casefold() for key in folded}


_REFERENCES = re.compile(
    r"(?<!\$)\$\{?([A-Za-z_]\w*)\b|\$\{\{\s*env\.([A-Za-z_]\w*)\b"
    r"|\b(?:get_env|os\.getenv)\(\s*[\"']([A-Za-z_]\w*)[\"']"
)


def deployment_source(path: PurePosixPath) -> bool:
    """Return whether a file has supported deployment syntax."""
    name = path.name.lower()
    return (
        name.startswith(("dockerfile", "docker-compose", "compose."))
        or name in {"makefile", "gnumakefile"}
        or path.suffix.lower()
        in {".sh", ".bash", ".yaml", ".yml", ".tf", ".tfvars", ".hcl", ".tpl"}
    )


def deployment_reads(text: str, path: PurePosixPath) -> set[str]:
    """Extract references without running shell, Docker, YAML, or IaC code."""
    keys: set[str] = set()
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            continue
        keys.update(
            next(value for value in item if value) for item in _REFERENCES.findall(line)
        )
        if path.name.lower().startswith("dockerfile"):
            keys.update(re.findall(r"^\s*ARG\s+([A-Za-z_]\w*)", line, re.I))
            if re.match(r"^\s*ENV\s", line, re.I):
                assignments = re.findall(r"(?:^|\s)([A-Za-z_]\w*)=", line)
                keys.update(
                    assignments or re.findall(r"^\s*ENV\s+([A-Za-z_]\w*)", line, re.I)
                )
        if path.suffix in {".tf", ".tfvars", ".hcl"}:
            keys.update(
                "TF_VAR_" + key for key in re.findall(r"\bvar\.([A-Za-z_]\w*)", line)
            )
        if path.name.lower() in {"makefile", "gnumakefile"}:
            keys.update(re.findall(r"(?<!\$)\$\(([A-Za-z_]\w*)\)", line))
    return keys
