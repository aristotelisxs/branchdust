"""Plan reversible, validated source edits for supported findings."""

from __future__ import annotations

import ast
import re
import stat
from collections import defaultdict
from dataclasses import dataclass
from difflib import unified_diff
from pathlib import Path
from tempfile import NamedTemporaryFile

from .collect import ENV_FILE_NAMES
from .core import Finding, Report, SourceSpan
from .graph import _collect_flag_usages, _module_bool_constants

_DECLARATION = re.compile(r"\s*(?:export\s+)?([A-Za-z_]\w*)\s*=\s*(.*?)\s*$")


@dataclass(frozen=True)
class Edit:
    """A checked source replacement, preserving UTF-8 bytes and line endings."""

    path: Path
    before: bytes
    after: bytes
    spans: tuple[SourceSpan, ...]


def _simple_env(lines: list[str], findings: list[tuple[Finding, SourceSpan]]) -> bool:
    declarations = [_DECLARATION.fullmatch(line.rstrip("\r\n")) for line in lines]
    for finding, span in findings:
        match = declarations[span.start - 1]
        if match is None or match[1] != finding.subject:
            return False
        if sum(item is not None and item[1] == match[1] for item in declarations) != 1:
            return False
        value = match[2]
        if value.endswith("\\") or "'" in value or '"' in value:
            return False
    return True


def _safe_python(before: str, after: str, spans: tuple[SourceSpan, ...]) -> bool:
    try:
        old, new = ast.parse(before), ast.parse(after)
    except (SyntaxError, ValueError, RecursionError):
        return False
    constants = _module_bool_constants(old)
    constants.update({"False": (False, 0), "True": (True, 0)})
    proofs = {
        (usage.line, usage.span[1])
        for usage in _collect_flag_usages(old, constants)
        if usage.removable and usage.span
    }
    remove = {(span.start, span.end) for span in spans}
    if not remove <= proofs:
        return False
    old.body = [
        node for node in old.body if (node.lineno, node.end_lineno) not in remove
    ]
    return ast.dump(old) == ast.dump(new)


def _safe_workflow(before: str, after: str, spans: tuple[SourceSpan, ...]) -> bool:
    try:
        import yaml  # type: ignore[import-untyped]
    except ImportError:
        return False
    try:
        old = yaml.compose(before)
        new = yaml.compose(after)
        pending = [old]
        seen: set[int] = set()
        remove = {span.start for span in spans}
        matched: set[int] = set()
        while pending:
            node = pending.pop()
            if node is None or id(node) in seen:
                continue
            seen.add(id(node))
            if node.id == "mapping":
                for key, value in node.value:
                    if key.value == "steps" and value.id == "sequence":
                        for item in value.value[:]:
                            line = item.start_mark.line + 1
                            if line not in remove or item.id != "mapping":
                                continue
                            condition = next(
                                (
                                    v.value
                                    for k, v in item.value
                                    if k.value == "if" and v.id == "scalar"
                                ),
                                "",
                            )
                            if condition.strip().lower() not in {
                                "false",
                                "${{ false }}",
                            }:
                                return False
                            matched.add(line)
                            value.value.remove(item)
                        if not value.value:
                            return False
                    pending.append(value)
            elif node.id == "sequence":
                pending.extend(node.value)
        return matched == remove and yaml.serialize(old) == yaml.serialize(new)
    except (yaml.YAMLError, ValueError, RecursionError):
        return False


def plan_edits(report: Report) -> list[Edit]:
    """Return safe complete-line deletions for the current report."""
    grouped: dict[str, list[tuple[Finding, SourceSpan]]] = defaultdict(list)
    for finding in report.findings:
        if (
            finding.removable
            and (span := finding.edit_span or finding.span)
            and (finding.kind != "env_var" or not report.incomplete)
        ):
            grouped[span.path].append((finding, span))
    edits = []
    for rel, items in sorted(grouped.items()):
        path = report.root / rel
        if path.resolve() != path or not path.is_relative_to(report.root):
            continue
        try:
            before = path.read_bytes()
            original = before.decode("utf-8-sig")
        except (OSError, UnicodeError):
            continue
        lines = original.splitlines(keepends=True)
        if path.name.lower() in ENV_FILE_NAMES:
            items = [
                (finding, span)
                for finding, span in items
                if 1 <= span.start <= len(lines)
                and _simple_env(lines, [(finding, span)])
            ]
            if not items:
                continue
        spans = tuple(
            sorted({span for _, span in items}, key=lambda s: (s.start, s.end))
        )
        if any(span.start < 1 or span.end > len(lines) for span in spans):
            continue
        removed = {line for span in spans for line in range(span.start, span.end + 1)}
        updated = "".join(
            line for index, line in enumerate(lines, 1) if index not in removed
        )
        if path.name.lower() in ENV_FILE_NAMES:
            valid = True
        elif path.suffix == ".py":
            valid = _safe_python(original, updated, spans)
        elif path.suffix in {".yaml", ".yml"}:
            valid = _safe_workflow(original, updated, spans)
        else:
            valid = False
        if valid and updated != original:
            encoding = "utf-8-sig" if before.startswith(b"\xef\xbb\xbf") else "utf-8"
            edits.append(Edit(path, before, updated.encode(encoding), spans))
    return edits


def render_diff(root: Path, edits: list[Edit]) -> str:
    """Render a reviewable patch without echoing unchanged context."""
    chunks = []
    for edit in edits:
        rel = edit.path.relative_to(root).as_posix()
        changes = unified_diff(
            edit.before.decode("utf-8-sig").splitlines(keepends=True),
            edit.after.decode("utf-8-sig").splitlines(keepends=True),
            f"a/{rel}",
            f"b/{rel}",
            n=0,
        )
        for line in changes:
            if line.endswith(("\r\n", "\n")):
                chunks.append(line.rstrip("\r\n") + "\n")
            else:
                chunks.extend((line + "\n", "\\ No newline at end of file\n"))
    return "".join(chunks)


def apply_edits(edits: list[Edit]) -> None:
    """Replace files atomically after checking every original for concurrent edits."""
    prepared = []
    try:
        for edit in edits:
            mode = edit.path.lstat().st_mode
            if not stat.S_ISREG(mode) or edit.path.read_bytes() != edit.before:
                raise ValueError(
                    f"{edit.path.name} changed since scanning; rerun BranchDust"
                )
            with NamedTemporaryFile(dir=edit.path.parent, delete=False) as stream:
                temporary = Path(stream.name)
                prepared.append((temporary, edit))
                stream.write(edit.after)
            temporary.chmod(stat.S_IMODE(mode))
        for temporary, edit in prepared:
            if edit.path.is_symlink() or edit.path.read_bytes() != edit.before:
                raise ValueError(
                    f"{edit.path.name} changed before writing; rerun BranchDust"
                )
            temporary.replace(edit.path)
    finally:
        for temporary, _ in prepared:
            temporary.unlink(missing_ok=True)
