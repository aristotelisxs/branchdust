"""Reference graph over a scanned project.



Phase 1 of the cross-category reference graph: a single, queryable object that

unifies the four categories — code definitions, declared env vars,

module-level flags, and CI jobs/steps/needs — with references as edges.



It is built once per scan from a :class:`.core.Project` and never executes any

project code.  The rules no longer recompute their own dead-ness locally;

they *query* this object.  All containers are plain dicts/sets — no external

graph library.



The rules remain the authors of findings (so the exact human-readable

messages are preserved); the graph is the source of *what is dead*.

"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from typing import Any

from .bindings import binding_counts
from .core import Project, ScanIssue

__all__ = ["CIJobNode", "DefNode", "FlagUsage", "ReferenceGraph", "build_graph"]


# Module-level names that are never flagged as dead (protocol / entry points).

NEVER_FLAG = {"__init__", "__repr__", "__str__", "__getattr__", "__setattr__"}


@dataclass(frozen=True)
class DefNode:
    """A module-level (top-level) function or class definition.



    ``file`` is the path relative to the scanned root, ``line`` is the 1-indexed

    def line, ``is_private`` reflects whether the name starts with ``_``.

    """

    name: str

    file: str

    line: int

    is_private: bool


@dataclass(frozen=True)
class FlagUsage:
    """A place where a name is used as a (possibly ``not``) branch condition.



    ``kind`` is one of ``if`` / ``while`` / ``ifexp``.  ``has_orelse`` is

    meaningful only for ``if``.  ``line`` is the 1-indexed line of the

    conditional test.

    """

    name: str

    line: int

    kind: str

    negated: bool

    has_orelse: bool
    assignment_line: int


@dataclass(frozen=True)
class CIJobNode:
    """A parsed CI job with its dead-step and ``needs`` data.



    ``dead_steps`` is a tuple of ``(step_index, step_name, reason)`` where

    ``reason`` is ``"if_false"`` (a step whose ``if`` is provably false) or

    ``"empty_run"`` (a step whose ``run`` is empty).  ``needs`` is the

    tuple of job ids this job depends on.

    """

    id: str

    file: str

    has_steps: bool

    dead_steps: tuple[tuple[int, str, str], ...]

    needs: tuple[str, ...]
    line: int
    needs_line: int | None
    uses_workflow: bool

    def is_dead(self) -> bool:
        """Return whether the job has neither steps nor a reusable workflow."""

        return not self.has_steps and not self.uses_workflow


@dataclass
class ReferenceGraph:
    """The unified reference graph for one project.



    Built by :func:`build_graph`.  All fields are read-only once constructed.

    """

    # --- code -------------------------------------------------------------

    # Every top-level (module-level) def/class, in collection order.

    definitions: list[DefNode]

    # Every name referenced anywhere in the project (Name.id + Attribute.attr).

    references: frozenset[str]

    # --- env vars ---------------------------------------------------------

    # name -> relative paths of env-templates declaring it.

    declared_env: dict[str, list[str]]

    # names referenced via os.environ / os.getenv.

    env_refs: frozenset[str]

    # --- flags ------------------------------------------------------------

    # file -> (name -> (value, line)) for module-level bool constants.

    flag_constants: dict[str, dict[str, tuple[bool, int]]]

    # file -> usages (branch conditions) in that file.

    flag_usages: dict[str, list[FlagUsage]]

    # --- CI ---------------------------------------------------------------

    # workflow file (relative) -> job id -> node.

    workflows: dict[str, dict[str, CIJobNode]]

    # ----------------------------------------------------------------------

    # Queries (the "dead things")

    # ----------------------------------------------------------------------

    def dead_definitions(self, aggressive: bool) -> list[DefNode]:
        """Top-level defs with no incoming reference, filtered by NEVER_FLAG.



        Conservative: private symbols only.  Aggressive: also public symbols.

        A def is *dead* when no module in the project references it by name

        (in-repo references only; external consumers may still import it,

        which is why aggressive public findings ask you to verify).

        """

        out: list[DefNode] = []

        for node in self.definitions:
            name = node.name

            if name in NEVER_FLAG:
                continue

            if name in self.references:
                continue  # referenced somewhere -> not dead

            if not aggressive and not node.is_private:
                continue  # conservative: private symbols only by default

            out.append(node)

        return out

    def dead_env_vars(self) -> list[tuple[str, list[str]]]:
        """Declared env vars with no Python reference, in declaration order.



        Returns ``(name, declared_files)`` tuples; ``declared_files`` is the

        (possibly empty) list of relative paths of the env-templates declaring

        it.

        """

        out: list[tuple[str, list[str]]] = []

        for name, declared in self.declared_env.items():
            if name in self.env_refs:
                continue

            out.append((name, declared))

        return out

    def dead_flag_usages(self) -> list[tuple[str, FlagUsage, bool]]:
        """Branch conditions whose test is a module-level bool constant.



        Returns ``(file, usage, value)`` — one entry per conditional (across

        all files) where the test is a single (possibly ``not``) name that is a

        module-level ``NAME = True/False`` constant in the *same* file.  The

        caller owns the message; ``value`` is the constant's value.

        """

        out: list[tuple[str, FlagUsage, bool]] = []

        for rel, consts in self.flag_constants.items():
            for usage in self.flag_usages.get(rel, []):
                if usage.name in consts:
                    out.append((rel, usage, consts[usage.name][0]))

        return out

    def workflows_for_ci(self) -> dict[str, dict[str, CIJobNode]]:
        """The parsed workflows (file -> job id -> node), or empty if none."""

        return self.workflows

    def dangling_needs(self) -> list[tuple[str, str, str]]:
        """Cross-category: a ``needs`` entry referencing a job that does not

        exist in the same workflow.



        Returns ``(file, job_id, missing)`` triples.  This is a *cross-node*

        structural check only possible once jobs are in one graph — a per-job

        scan of the raw YAML cannot distinguish "needs a dead job" from "needs

        a job that was deleted but the reference survived".  It is a

        provably-broken finding (GitHub would fail the workflow), so it is

        reported unconditionally, not gated behind ``aggressive``.

        """

        out: list[tuple[str, str, str]] = []

        for rel, jobs in self.workflows.items():
            existing = {node.id for node in jobs.values()}

            for job_id, node in jobs.items():
                for need in node.needs:
                    if need not in existing:
                        out.append((rel, job_id, need))

        return out


def _top_level_symbols(mod: ast.Module) -> list[tuple[str, int]]:
    """Return ``(name, lineno)`` for module-level function/class defs.



    Only direct ``mod.body`` elements are considered, so defs inside an

    ``if __name__ == "__main__":`` guard (the usual entry point) are not

    treated as public API.

    """

    out: list[tuple[str, int]] = []

    for node in mod.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out.append((node.name, node.lineno))

    return out


def _referenced_names(mod: ast.Module) -> set[str]:
    """Return every name referenced in ``mod`` (Name.id + Attribute.attr).



    A def/class name is *not* emitted as a ``Name`` by the AST (it lives in the

    ``name`` field), so a symbol appears here **only when it is actually

    referenced** — exactly the distinction the code rule needs.

    """

    out: set[str] = set()

    for node in ast.walk(mod):
        if isinstance(node, ast.Name):
            out.add(node.id)

        if isinstance(node, ast.Attribute):
            out.add(node.attr)

    return out


def _module_bool_constants(mod: ast.Module) -> dict[str, tuple[bool, int]]:
    """Find literal module assignments with no other visible binding."""
    writes = binding_counts(mod)
    if writes is None:
        return {}

    constants: dict[str, tuple[bool, int]] = {}
    for node in mod.body:
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, bool)
            and writes[node.targets[0].id] == 1
        ):
            constants[node.targets[0].id] = (node.value.value, node.lineno)
    return constants


def _conditional_test(cond: ast.AST) -> ast.expr | None:
    """Return the test expression of a conditional, or None."""

    if isinstance(cond, ast.If):
        return cond.test

    if isinstance(cond, ast.While):
        return cond.test

    if isinstance(cond, ast.IfExp):
        return cond.test

    return None


def _test_flag(test: ast.expr) -> tuple[str | None, bool]:
    """Return (name, negated) if ``test`` is a (possibly ``not``) single flag."""

    node = test

    negated = False

    if isinstance(node, ast.UnaryOp) and type(node.op) is ast.Not:
        node = node.operand

        negated = True

    if isinstance(node, ast.Name):
        return node.id, negated

    return None, False


def _collect_flag_usages(
    mod: ast.Module, constants: dict[str, tuple[bool, int]]
) -> list[FlagUsage]:
    """Collect direct module-level conditions after their literal assignment."""
    out: list[FlagUsage] = []
    for statement in mod.body:
        condition: ast.AST = statement
        if isinstance(statement, (ast.Assign, ast.AnnAssign, ast.Expr)) and isinstance(
            statement.value, ast.IfExp
        ):
            condition = statement.value
        test = _conditional_test(condition)
        if test is None:
            continue
        name, negated = _test_flag(test)
        if name is None or name not in constants:
            continue
        _, assignment_line = constants[name]
        if assignment_line >= test.lineno:
            continue

        kind = type(condition).__name__.lower()
        has_orelse = isinstance(condition, ast.IfExp) or (
            isinstance(condition, ast.If) and bool(condition.orelse)
        )
        out.append(
            FlagUsage(
                name=name,
                line=test.lineno,
                kind=kind,
                negated=negated,
                has_orelse=has_orelse,
                assignment_line=assignment_line,
            )
        )
    return out


def _yaml_fields(node: Any) -> dict[str, Any]:
    """Read a YAML mapping without implicit YAML 1.1 scalar coercions."""
    if node is None or node.id != "mapping":
        raise ValueError("expected a mapping")
    fields: dict[str, Any] = {}
    for key, value in node.value:
        if key.id != "scalar" or key.value in fields or key.value == "<<":
            raise ValueError("expected unique scalar keys without merges")
        fields[key.value] = value
    return fields


def _yaml_scalar(node: Any) -> str | None:
    if node is not None and node.id == "scalar":
        return str(node.value)
    return None


def _parse_ci_jobs(workflow: Any, rel: str) -> dict[str, CIJobNode]:
    """Read the job and step forms the workflow rule understands."""
    jobs_node = _yaml_fields(workflow).get("jobs")
    jobs = _yaml_fields(jobs_node)
    if jobs_node is None or not jobs:
        raise ValueError("expected at least one job")
    job_lines = {key.value: key.start_mark.line + 1 for key, _ in jobs_node.value}
    out: dict[str, CIJobNode] = {}
    for job_id, job in jobs.items():
        fields = _yaml_fields(job)
        steps = fields.get("steps")
        if steps is not None and steps.id != "sequence":
            raise ValueError("expected a sequence of steps")
        uses = _yaml_scalar(fields.get("uses"))
        if "uses" in fields and (not uses or steps is not None):
            raise ValueError("expected a reusable workflow or a sequence of steps")

        dead_steps: list[tuple[int, str, str]] = []
        if steps is not None:
            for index, step in enumerate(steps.value, 1):
                step_fields = _yaml_fields(step)
                name = _yaml_scalar(step_fields.get("name")) or f"step {index}"
                condition = _yaml_scalar(step_fields.get("if"))
                run = _yaml_scalar(step_fields.get("run"))
                line = step.start_mark.line + 1
                if condition is not None and condition.strip().lower() == "false":
                    dead_steps.append((line, name, "if_false"))
                elif run is not None and not run.strip() and "uses" not in step_fields:
                    dead_steps.append((line, name, "empty_run"))

        needs = fields.get("needs")
        need_ids: list[str] = []
        if needs is not None:
            for target in needs.value if needs.id == "sequence" else [needs]:
                target_id = _yaml_scalar(target)
                if not target_id:
                    raise ValueError("expected a job ID in needs")
                need_ids.append(target_id)
        out[job_id] = CIJobNode(
            id=job_id,
            file=rel,
            has_steps=bool(steps is not None and steps.value),
            dead_steps=tuple(dead_steps),
            needs=tuple(need_ids),
            line=job_lines[job_id],
            needs_line=needs.start_mark.line + 1 if needs is not None else None,
            uses_workflow=bool(uses),
        )
    return out


def _workflows(project: Project) -> dict[str, dict[str, CIJobNode]]:
    if not project.workflow_files:
        return {}
    try:
        import yaml  # type: ignore[import-untyped]
    except ImportError:
        project.skipped_inputs.extend(
            ScanIssue(rel, "workflow checks require branchdust[ci]")
            for rel in project.workflow_files
        )
        return {}

    workflows: dict[str, dict[str, CIJobNode]] = {}
    for rel in project.workflow_files:
        try:
            with (project.root / rel).open(encoding="utf-8-sig") as source:
                workflows[rel] = _parse_ci_jobs(
                    yaml.compose(source, Loader=yaml.BaseLoader), rel
                )
        except (OSError, UnicodeError):
            project.skipped_inputs.append(ScanIssue(rel, "could not read workflow"))
        except (yaml.YAMLError, ValueError, RecursionError):
            project.skipped_inputs.append(
                ScanIssue(rel, "invalid or unsupported workflow structure")
            )
    return workflows


def build_graph(project: Project) -> ReferenceGraph:
    """Build the unified reference graph from a collected :class:`Project`.



    Pure stdlib; never imports, execs, or runs any target project code.  The

    CI category is parsed with PyYAML lazily — if PyYAML is absent the

    ``workflows`` attribute is simply empty (no crash, no false findings).

    """

    definitions: list[DefNode] = []

    references: set[str] = set()

    flag_constants: dict[str, dict[str, tuple[bool, int]]] = {}

    flag_usages: dict[str, list[FlagUsage]] = {}

    for rel, mod in project.modules.items():
        references.update(_referenced_names(mod))

        for name, line in _top_level_symbols(mod):
            definitions.append(
                DefNode(name=name, file=rel, line=line, is_private=name.startswith("_"))
            )

        consts = _module_bool_constants(mod)

        if consts:
            flag_constants[rel] = consts

        usages = _collect_flag_usages(mod, consts)

        if usages:
            flag_usages[rel] = usages

    return ReferenceGraph(
        definitions=definitions,
        references=frozenset(references),
        declared_env={
            name: list(files) for name, files in project.declared_env.items()
        },
        env_refs=frozenset(project.env_refs),
        flag_constants=flag_constants,
        flag_usages=flag_usages,
        workflows=_workflows(project),
    )
