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

__all__ = ["CIJobNode", "FlagUsage", "ReferenceGraph", "build_graph"]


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
    span: tuple[int, int] | None = None
    removable: bool = False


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

    dead_steps: tuple[tuple[int, str, str, int, bool], ...]

    needs: tuple[str, ...]
    line: int
    needs_line: int | None
    uses_workflow: bool
    local_uses: tuple[str, ...] = ()

    def is_dead(self) -> bool:
        """Return whether the job has neither steps nor a reusable workflow."""

        return not self.has_steps and not self.uses_workflow


@dataclass
class ReferenceGraph:
    """The unified reference graph for one project.



    Built by :func:`build_graph`.  All fields are read-only once constructed.

    """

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


def _module_bool_constants(mod: ast.Module) -> dict[str, tuple[bool, int]]:
    """Find literal module assignments with no other visible binding."""
    assignments = [
        node
        for node in mod.body
        if isinstance(node, ast.Assign)
        and len(node.targets) == 1
        and isinstance(node.targets[0], ast.Name)
        and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, bool)
    ]
    if not assignments:
        return {}
    writes = binding_counts(mod)
    if writes is None:
        return {}

    constants: dict[str, tuple[bool, int]] = {}
    for node in assignments:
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
        if isinstance(test, ast.Constant) and isinstance(test.value, bool):
            name = str(test.value)
        if name is None or name not in constants:
            continue
        value, assignment_line = constants[name]
        if assignment_line >= test.lineno:
            continue

        kind = type(condition).__name__.lower()
        has_orelse = isinstance(condition, ast.IfExp) or (
            isinstance(condition, ast.If) and bool(condition.orelse)
        )
        effective = value != negated
        dead: list[ast.AST] = []
        if isinstance(condition, (ast.If, ast.While)):
            if not effective:
                dead = list(condition.body)
            elif isinstance(condition, ast.If):
                dead = list(condition.orelse)
        elif isinstance(condition, ast.IfExp):
            dead = [condition.orelse if effective else condition.body]
        span = None
        if dead and isinstance(dead[0], (ast.stmt, ast.expr)):
            last = dead[-1]
            if isinstance(last, (ast.stmt, ast.expr)) and last.end_lineno is not None:
                span = (dead[0].lineno, last.end_lineno)
        removable = (
            isinstance(condition, ast.If)
            and condition is statement
            and not effective
            and not condition.orelse
            and condition.end_lineno is not None
        )
        out.append(
            FlagUsage(
                name=name,
                line=test.lineno,
                kind=kind,
                negated=negated,
                has_orelse=has_orelse,
                assignment_line=assignment_line,
                span=span,
                removable=removable,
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

        dead_steps: list[tuple[int, str, str, int, bool]] = []
        local_uses = [uses] if uses and uses.startswith("./") else []
        if steps is not None:
            for index, step in enumerate(steps.value, 1):
                step_fields = _yaml_fields(step)
                name = _yaml_scalar(step_fields.get("name")) or f"step {index}"
                condition = _yaml_scalar(step_fields.get("if"))
                run = _yaml_scalar(step_fields.get("run"))
                line = step.start_mark.line + 1
                last = step.value[-1][1] if step.value else step
                end = max(line, last.end_mark.line + bool(last.end_mark.column))
                step_use = _yaml_scalar(step_fields.get("uses"))
                if step_use and step_use.startswith("./"):
                    local_uses.append(step_use)
                if condition is not None and condition.strip().lower() in {
                    "false",
                    "${{ false }}",
                }:
                    editable = (
                        not step.flow_style
                        and not steps.flow_style
                        and len(steps.value) > 1
                    )
                    dead_steps.append((line, name, "if_false", end, editable))
                elif run is not None and not run.strip() and "uses" not in step_fields:
                    dead_steps.append((line, name, "empty_run", end, False))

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
            local_uses=tuple(local_uses),
        )
    return out


def _literal_disabled(fields: dict[str, Any], platform: str) -> bool:
    if platform == "gitlab":
        if _yaml_scalar(fields.get("when")) == "never" and "rules" not in fields:
            return True
        rules = fields.get("rules")
        return bool(
            rules is not None
            and rules.id == "sequence"
            and len(rules.value) == 1
            and set(rule := _yaml_fields(rules.value[0])) == {"when"}
            and _yaml_scalar(rule["when"]) == "never"
        )
    if platform == "circleci":
        condition = fields.get("when")
        return bool(
            condition is not None
            and condition.id == "scalar"
            and condition.style is None
            and condition.value.lower() == "false"
        )
    checks = {
        "buildkite": (("if", "false"), ("skip", "true")),
        "azure": (("condition", "false"), ("enabled", "false")),
    }
    return any(
        (_yaml_scalar(fields.get(key)) or "").lower() == value
        for key, value in checks[platform]
    )


def _alternate_pipeline(workflow: Any, rel: str) -> dict[str, CIJobNode]:
    fields = _yaml_fields(workflow)
    if rel.startswith(".github/actions/") or rel in {"action.yml", "action.yaml"}:
        runs = _yaml_fields(fields.get("runs"))
        if _yaml_scalar(runs.get("using")) != "composite":
            return {}
        return _parse_ci_jobs(
            _Mapping("jobs", _Mapping("composite", fields["runs"])), rel
        )
    platform = (
        "gitlab"
        if rel.startswith(".gitlab")
        else "circleci"
        if rel.startswith(".circleci/")
        else "buildkite"
        if rel.startswith(".buildkite/")
        else "azure"
    )
    pending = list(fields.items())
    disabled: list[tuple[int, str, str, int, bool]] = []
    seen: set[int] = set()
    containers = {"jobs", "steps", "workflows", "stages"}
    while pending:
        name, node = pending.pop()
        if id(node) in seen:
            continue
        seen.add(id(node))
        if node.id == "sequence" and name in containers:
            pending.extend(
                (f"{name} #{index}", child) for index, child in enumerate(node.value, 1)
            )
        elif node.id == "mapping":
            child_fields = _yaml_fields(node)
            if name in containers:
                pending.extend(child_fields.items())
                continue
            if platform == "gitlab" and (
                name.startswith(".")
                or not ({"script", "trigger", "extends"} & child_fields.keys())
            ):
                continue
            if _literal_disabled(child_fields, platform):
                line = node.start_mark.line + 1
                label = _yaml_scalar(child_fields.get("name")) or name
                disabled.append((line, label, f"{platform} disabled", line, False))
            pending.extend(
                (key, child_fields[key]) for key in containers if key in child_fields
            )
    return {
        platform: CIJobNode(
            platform, rel, True, tuple(sorted(disabled)), (), 1, None, False
        )
    }


class _Mapping:
    """Provide one synthetic YAML mapping around an existing composite run."""

    id = "mapping"

    def __init__(self, key: str, node: Any) -> None:
        from types import SimpleNamespace

        leaf = node.value[0][0]
        self.value = [
            (SimpleNamespace(id="scalar", value=key, start_mark=leaf.start_mark), node)
        ]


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
                workflow = yaml.compose(source, Loader=yaml.BaseLoader)
                parser = (
                    _parse_ci_jobs
                    if rel.startswith(".github/workflows/")
                    else _alternate_pipeline
                )
                workflows[rel] = parser(workflow, rel)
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

    flag_constants: dict[str, dict[str, tuple[bool, int]]] = {}

    flag_usages: dict[str, list[FlagUsage]] = {}

    for rel, mod in project.modules.items():
        consts = _module_bool_constants(mod)
        consts["False"] = (False, 0)
        consts["True"] = (True, 0)

        if consts:
            flag_constants[rel] = consts

        usages = _collect_flag_usages(mod, consts)

        if usages:
            flag_usages[rel] = usages

    return ReferenceGraph(
        declared_env={
            name: list(files) for name, files in project.declared_env.items()
        },
        env_refs=frozenset(project.env_refs),
        flag_constants=flag_constants,
        flag_usages=flag_usages,
        workflows=_workflows(project),
    )
