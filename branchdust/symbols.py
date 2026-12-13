"""Module-level symbol reachability with lexical scopes and static imports."""

from __future__ import annotations

import ast
from collections import Counter, defaultdict
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import PurePosixPath

from .core import CleanupAnchor, Project
from .frameworks import dotted, literal_string

Definition = ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef
_DEFINITIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


@dataclass(frozen=True)
class Symbol:
    """A top-level definition and its source interval."""

    node: Definition
    path: str

    @property
    def anchor(self) -> CleanupAnchor:
        """Return the definition's stable source identity."""
        return CleanupAnchor("code", self.node.name, self.path, self.node.lineno)


def _module_names(path: str) -> list[str]:
    parts = PurePosixPath(path).with_suffix("").parts
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return [".".join(parts[index:]) for index in range(len(parts))]


def _imports(node: ast.stmt, module: str, package: bool) -> dict[str, str]:
    if isinstance(node, ast.Import):
        return {
            entry.asname or entry.name.split(".")[0]: entry.name
            if entry.asname
            else entry.name.split(".")[0]
            for entry in node.names
        }
    if not isinstance(node, ast.ImportFrom):
        return {}
    if node.level:
        parts = module.split(".") if package else module.split(".")[:-1]
        if node.level > len(parts):
            return {}
        parts = parts[: len(parts) - node.level + 1]
        prefix = ".".join([*parts, *([node.module] if node.module else [])])
    else:
        prefix = node.module or ""
    return {
        entry.asname or entry.name: f"{prefix}.{entry.name}" for entry in node.names
    }


class _Bindings(ast.NodeVisitor):
    """Collect statically local names without entering nested lexical scopes."""

    def __init__(self) -> None:
        self.names: Counter[str] = Counter()
        self.globals: set[str] = set()

    def visit_Name(self, node: ast.Name) -> None:
        if isinstance(node.ctx, (ast.Store, ast.Del)):
            self.names[node.id] += 1

    def visit_Global(self, node: ast.Global) -> None:
        self.globals.update(node.names)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self.names[node.name] += 1

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self.names[node.name] += 1

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self.names[node.name] += 1

    def visit_Import(self, node: ast.Import) -> None:
        self.names.update(_imports(node, "", False).keys())

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        self.names.update(entry.asname or entry.name for entry in node.names)

    def visit_Lambda(self, node: ast.Lambda) -> None:
        pass

    def visit_ListComp(self, node: ast.AST) -> None:
        pass

    visit_SetComp = visit_DictComp = visit_GeneratorExp = visit_ListComp  # noqa: N815

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
        if node.name:
            self.names[node.name] += 1
        self.generic_visit(node)

    def visit_MatchAs(self, node: ast.MatchAs) -> None:
        if node.name:
            self.names[node.name] += 1
        self.generic_visit(node)

    def visit_MatchStar(self, node: ast.MatchStar) -> None:
        if node.name:
            self.names[node.name] += 1

    def visit_MatchMapping(self, node: ast.MatchMapping) -> None:
        if node.rest:
            self.names[node.rest] += 1
        self.generic_visit(node)


def _parameters(args: ast.arguments) -> set[str]:
    parameters = {arg.arg for arg in [*args.posonlyargs, *args.args, *args.kwonlyargs]}
    parameters.update(arg.arg for arg in (args.vararg, args.kwarg) if arg)
    return parameters


class _References(ast.NodeVisitor):
    def __init__(
        self,
        module: str,
        package: bool,
        names: dict[str, set[CleanupAnchor]],
        own: dict[str, CleanupAnchor],
        dead_lines: set[int],
    ) -> None:
        self.module, self.package = module, package
        self.names, self.own = names, own
        self.dead_lines = dead_lines
        self.scopes: list[dict[str, str]] = []
        self.references: set[CleanupAnchor] = set()

    def scope(self, body: list[ast.stmt], parameters: set[str]) -> dict[str, str]:
        bindings = _Bindings()
        for node in body:
            bindings.visit(node)
        bindings.names.update(parameters)
        local = {name: "" for name in bindings.names if name not in bindings.globals}
        for node in body:
            for name, qualified in _imports(node, self.module, self.package).items():
                if name in local and bindings.names[name] == 1:
                    local[name] = qualified
        return local

    def visit(self, node: ast.AST) -> None:
        if isinstance(node, ast.stmt) and id(node) in self.dead_lines:
            return
        super().visit(node)

    def _record(self, name: str) -> None:
        root, separator, suffix = name.partition(".")
        for scope in reversed(self.scopes[1:]):
            if root in scope:
                target = scope[root]
                if target:
                    self.references.update(
                        self.names.get(target + separator + suffix, ())
                    )
                return
        module_binding = self.scopes[0].get(root)
        if module_binding:
            qualified = module_binding + separator + suffix
            self.references.update(self.names.get(qualified, ()))
        elif root in self.own:
            self.references.add(self.own[root])

    def visit_Name(self, node: ast.Name) -> None:
        if isinstance(node.ctx, ast.Load):
            self._record(node.id)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if isinstance(node.ctx, ast.Load):
            self._record(dotted(node))
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        if dotted(node.func) in {"getattr", "hasattr"} and len(node.args) >= 2:
            name = literal_string(node.args[1])
            if name:
                self._record(f"{dotted(node.args[0])}.{name}")
        self.generic_visit(node)

    def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        for expression in [
            node.args,
            *node.decorator_list,
            *getattr(node, "type_params", []),
        ]:
            self.visit(expression)
        if node.returns:
            self.visit(node.returns)
        self.scopes.append(self.scope(node.body, _parameters(node.args)))
        for statement in node.body:
            self.visit(statement)
        self.scopes.pop()

    visit_AsyncFunctionDef = visit_FunctionDef  # noqa: N815

    def visit_Lambda(self, node: ast.Lambda) -> None:
        self.visit(node.args)
        self.scopes.append(dict.fromkeys(_parameters(node.args), ""))
        self.visit(node.body)
        self.scopes.pop()

    def _comprehension(
        self, node: ast.ListComp | ast.SetComp | ast.DictComp | ast.GeneratorExp
    ) -> None:
        scope: dict[str, str] = {}
        self.scopes.append(scope)
        for generator in node.generators:
            self.visit(generator.iter)
            scope.update(
                (child.id, "")
                for child in ast.walk(generator.target)
                if isinstance(child, ast.Name)
            )
            for condition in generator.ifs:
                self.visit(condition)
        for child in (
            (node.key, node.value) if isinstance(node, ast.DictComp) else (node.elt,)
        ):
            self.visit(child)
        self.scopes.pop()

    visit_ListComp = _comprehension  # noqa: N815
    visit_SetComp = _comprehension  # noqa: N815
    visit_DictComp = _comprehension  # noqa: N815
    visit_GeneratorExp = _comprehension  # noqa: N815


def _implicit(node: Definition, path: str) -> bool:
    name = node.name
    filename = PurePosixPath(path).name
    return bool(
        node.decorator_list
        or (name.startswith("__") and name.endswith("__"))
        or (isinstance(node, ast.ClassDef) and (node.bases or node.keywords))
        or (
            (filename.startswith("test_") or filename == "conftest.py")
            and name.startswith(("test_", "Test", "pytest_"))
        )
    )


def _exports(tree: ast.Module) -> set[str] | None:
    names: set[str] = set()
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and any(
                isinstance(target, ast.Name) and target.id == "__all__"
                for target in node.targets
            )
        ) or (isinstance(node, ast.AugAssign) and dotted(node.target) == "__all__"):
            if not isinstance(node.value, (ast.List, ast.Tuple, ast.Set)):
                return None
            names.update(
                name for item in node.value.elts if (name := literal_string(item))
            )
        elif isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
            helper = dotted(node.value.func)
            if helper.startswith("__all__."):
                return None
    return names


def unreachable(
    project: Project, dead_lines: dict[str, dict[int, CleanupAnchor]]
) -> list[tuple[Symbol, CleanupAnchor]]:
    """Find disconnected symbols and give each component a shared source anchor."""
    if project.unknown_references:
        return []
    aliases: dict[str, set[CleanupAnchor]] = defaultdict(set)
    symbols: dict[CleanupAnchor, Symbol] = {}
    local_symbols: dict[str, dict[str, CleanupAnchor]] = {}
    edges: dict[CleanupAnchor, set[CleanupAnchor]] = {}
    roots: set[CleanupAnchor] = set()
    gated: dict[CleanupAnchor, CleanupAnchor] = {}
    for path, tree in project.modules.items():
        own = local_symbols[path] = {}
        names = _module_names(path)
        exports = _exports(tree)
        protected = any(
            fnmatchcase(path, pattern) for pattern in project.options.public_modules
        )
        bindings = _Bindings()
        for statement in tree.body:
            bindings.visit(statement)
        for node in tree.body:
            if not isinstance(node, _DEFINITIONS):
                continue
            symbol = Symbol(node, path)
            anchor = symbol.anchor
            own[node.name] = anchor
            symbols[anchor] = symbol
            for module in names:
                aliases[f"{module}.{node.name}"].add(anchor)
            if (
                _implicit(node, path)
                or protected
                or bindings.names[node.name] != 1
                or node.name in project.uncertain_names
                or exports is None
                or node.name in exports
                or (not project.aggressive and not node.name.startswith("_"))
            ):
                roots.add(anchor)
    for entry in project.entry_points:
        module, _, name = entry.partition(":")
        roots.update(aliases.get(f"{module}.{name.split('.')[0]}", ()))
    for path, tree in project.modules.items():
        modules = _module_names(path)
        package = path.endswith("__init__.py")
        inactive_lines = dead_lines.get(path, {})
        inactive_nodes = {
            id(branch)
            for statement in tree.body
            if isinstance(statement, ast.If)
            for branch in (*statement.body, *statement.orelse)
            if branch.lineno in inactive_lines
        }
        refs = _References(
            modules[0] if modules else "",
            package,
            aliases,
            local_symbols[path],
            inactive_nodes,
        )
        refs.scopes.append(refs.scope(tree.body, set()))
        for statement in tree.body:
            refs.references = set()
            refs.visit(statement)
            if inactive_lines and isinstance(statement, ast.If):
                for branch in (*statement.body, *statement.orelse):
                    if id(branch) not in inactive_nodes:
                        continue
                    inactive = refs.dead_lines
                    active_refs = refs.references
                    refs.dead_lines, refs.references = set(), set()
                    refs.visit(branch)
                    for target in refs.references:
                        gated.setdefault(target, inactive_lines[branch.lineno])
                    refs.dead_lines, refs.references = inactive, active_refs
            if isinstance(statement, _DEFINITIONS):
                anchor = local_symbols[path][statement.name]
                edges.setdefault(anchor, set()).update(refs.references)
            else:
                roots.update(refs.references)
            if isinstance(statement, ast.ImportFrom):
                for name, imported in _imports(statement, refs.module, package).items():
                    if name == "*":
                        prefix = imported[:-1]
                        for key, candidates in aliases.items():
                            if key.startswith(prefix):
                                roots.update(candidates)
                    elif package:
                        roots.update(aliases.get(imported, ()))
    live: set[CleanupAnchor] = set()
    pending = list(roots)
    while pending:
        anchor = pending.pop()
        if anchor not in live:
            live.add(anchor)
            pending.extend(edges.get(anchor, ()))
    dead = symbols.keys() - live
    neighbors: dict[CleanupAnchor, set[CleanupAnchor]] = {
        anchor: set() for anchor in dead
    }
    for source in dead:
        for target in edges.get(source, set()) & dead:
            neighbors[source].add(target)
            neighbors[target].add(source)
    clusters: dict[CleanupAnchor, CleanupAnchor] = {}
    for anchor in symbols:
        if anchor not in dead or anchor in clusters:
            continue
        pending = [anchor]
        while pending:
            member = pending.pop()
            if member not in clusters:
                clusters[member] = anchor
                pending.extend(neighbors[member])
    gated_groups: dict[CleanupAnchor, CleanupAnchor] = {}
    for anchor, group in clusters.items():
        if anchor in gated:
            gated_groups.setdefault(group, gated[anchor])
    return [
        (symbols[anchor], gated_groups.get(group, group))
        for anchor, group in clusters.items()
    ]
