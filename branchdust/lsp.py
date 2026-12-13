"""A dependency-free Language Server Protocol bridge for saved files."""

from __future__ import annotations

import json
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any, BinaryIO
from urllib.parse import urlsplit
from urllib.request import url2pathname

from .cli import _build_parser, _scan, suppression_entry
from .config import CONFIG_FILENAME, find_config
from .core import Finding, Report, Severity
from .remediation import plan_edits


def _path(uri: str) -> Path:
    parts = urlsplit(uri)
    if parts.scheme != "file" or parts.netloc not in ("", "localhost"):
        raise ValueError("expected a local file URI")
    return Path(url2pathname(parts.path)).resolve()


def _point(line: int, character: int = 0) -> dict[str, int]:
    return {"line": line, "character": character}


def _end(text: str) -> dict[str, int]:
    tail = text.rsplit("\n", 1)[-1]
    return _point(text.count("\n"), len(tail.encode("utf-16-le")) // 2)


def _edit(text: str, replacement: str) -> dict[str, Any]:
    return {"range": {"start": _point(0), "end": _end(text)}, "newText": replacement}


def _read(stream: BinaryIO) -> dict[str, Any] | None:
    size = 0
    while True:
        line = stream.readline()
        if not line:
            return None
        if line in {b"\r\n", b"\n"}:
            break
        if line.lower().startswith(b"content-length:"):
            size = int(line.partition(b":")[2])
    if not 0 < size <= 16 * 1024 * 1024:
        raise ValueError("invalid LSP message size")
    message = json.loads(stream.read(size))
    if not isinstance(message, dict):
        raise ValueError("invalid LSP message")
    return message


class _Server:
    def __init__(self, sink: BinaryIO) -> None:
        self.sink = sink
        self.root: Path | None = None
        self.open: dict[str, bool] = {}
        self.findings: dict[str, list[Finding]] = {}
        self.report: Report | None = None
        self.shutdown = False

    def send(self, **payload: Any) -> None:
        message = json.dumps({"jsonrpc": "2.0", **payload}, ensure_ascii=True).encode()
        self.sink.write(f"Content-Length: {len(message)}\r\n\r\n".encode() + message)
        self.sink.flush()

    def publish(self, uri: str, diagnostics: list[dict[str, Any]]) -> None:
        self.send(
            method="textDocument/publishDiagnostics",
            params={"uri": uri, "diagnostics": diagnostics},
        )

    def refresh(self) -> None:
        if self.root is None:
            return
        self.report = _scan(_build_parser().parse_args([str(self.root)]))
        self.findings = {uri: [] for uri in self.open}
        by_path = {_path(uri): uri for uri, saved in self.open.items() if saved}
        for finding in self.report.sort():
            path = self.root / finding.path if finding.path else None
            if path in by_path:
                self.findings[by_path[path]].append(finding)
        for uri, findings in self.findings.items():
            lines = (
                _path(uri).read_text(encoding="utf-8", errors="replace").splitlines()
                if findings
                else []
            )
            diagnostics = []
            for index, finding in enumerate(findings):
                start = max(
                    0, (finding.span.start if finding.span else finding.line or 1) - 1
                )
                end = max(start, (finding.span.end if finding.span else start + 1) - 1)
                end_text = lines[end] if end < len(lines) else ""
                item: dict[str, Any] = {
                    "range": {
                        "start": _point(start),
                        "end": _point(end, _end(end_text)["character"]),
                    },
                    "severity": 1
                    if finding.severity >= Severity.HIGH
                    else 2
                    if finding.severity == Severity.MEDIUM
                    else 3,
                    "source": "branchdust",
                    "code": finding.kind,
                    "message": f"{finding.message}\n{finding.evidence or ''}".rstrip(),
                    "data": index,
                }
                if finding.kind in {"code", "env_var"} or finding.span:
                    item["tags"] = [1]
                diagnostics.append(item)
            self.publish(uri, diagnostics)

    def actions(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        uri = params["textDocument"]["uri"]
        report, findings = self.report, self.findings.get(uri, [])
        if report is None or not self.open.get(uri):
            return []
        actions = []
        for diagnostic in params.get("context", {}).get("diagnostics", []):
            index = diagnostic.get("data")
            if (
                diagnostic.get("source") != "branchdust"
                or not isinstance(index, int)
                or not 0 <= index < len(findings)
            ):
                continue
            finding = findings[index]
            for edit in plan_edits(replace(report, findings=[finding])):
                actions.append(
                    {
                        "title": "Remove BranchDust finding",
                        "kind": "quickfix",
                        "diagnostics": [diagnostic],
                        "edit": {
                            "changes": {
                                uri: [
                                    _edit(
                                        edit.before.decode("utf-8-sig"),
                                        edit.after.decode("utf-8-sig"),
                                    )
                                ]
                            }
                        },
                    }
                )
            config = find_config(report.root) or report.root / CONFIG_FILENAME
            if config.is_symlink() or self.open.get(config.as_uri()) is False:
                continue
            create = not config.exists()
            old = "" if create else config.read_text(encoding="utf-8")
            new = (
                old.rstrip("\n") + ("\n\n" if old else "") + suppression_entry(finding)
            )
            changes: list[dict[str, Any]] = (
                [{"kind": "create", "uri": config.as_uri()}] if create else []
            )
            changes.append(
                {
                    "textDocument": {"uri": config.as_uri(), "version": None},
                    "edits": [_edit(old, new)],
                }
            )
            actions.append(
                {
                    "title": "Add BranchDust suppression",
                    "kind": "quickfix",
                    "diagnostics": [diagnostic],
                    "edit": {"documentChanges": changes},
                }
            )
        return actions

    def dispatch(self, message: dict[str, Any]) -> None:
        method, params = message.get("method"), message.get("params") or {}
        if method == "initialize":
            uri = params.get("rootUri") or next(
                (folder["uri"] for folder in params.get("workspaceFolders") or []), None
            )
            self.root = _path(uri) if uri else Path.cwd().resolve()
            if not self.root.is_dir():
                raise ValueError("workspace root is not a directory")
            self.send(
                id=message["id"],
                result={
                    "capabilities": {
                        "textDocumentSync": {
                            "openClose": True,
                            "change": 1,
                            "save": True,
                        },
                        "codeActionProvider": True,
                    }
                },
            )
        elif method == "shutdown":
            self.shutdown = True
            self.send(id=message["id"], result=None)
        elif method == "textDocument/codeAction":
            self.send(id=message["id"], result=self.actions(params))
        elif method in {
            "textDocument/didOpen",
            "textDocument/didChange",
            "textDocument/didSave",
            "textDocument/didClose",
        }:
            uri = params["textDocument"]["uri"]
            if self.root is None or not _path(uri).is_relative_to(self.root):
                return
            if method == "textDocument/didClose":
                self.open.pop(uri, None)
                self.findings.pop(uri, None)
                self.publish(uri, [])
            elif method == "textDocument/didChange":
                self.open[uri] = False
                self.publish(uri, [])
            else:
                text = params["textDocument"].get("text")
                self.open[uri] = method == "textDocument/didSave" or (
                    isinstance(text, str)
                    and _path(uri).read_text(encoding="utf-8-sig", errors="replace")
                    == text.replace("\r\n", "\n")
                )
                self.refresh()
        elif "id" in message:
            self.send(
                id=message["id"], error={"code": -32601, "message": "Method not found"}
            )


def serve(source: BinaryIO | None = None, sink: BinaryIO | None = None) -> int:
    """Run the saved-file LSP server without writing workspace files itself."""
    source = sys.stdin.buffer if source is None else source
    server = _Server(sys.stdout.buffer if sink is None else sink)
    while True:
        try:
            message = _read(source)
        except (ValueError, OSError):
            return 1
        if message is None or message.get("method") == "exit":
            return int(not server.shutdown and message is not None)
        try:
            server.dispatch(message)
        except (ValueError, OSError, TypeError, KeyError) as exc:
            if "id" in message:
                server.send(
                    id=message["id"], error={"code": -32602, "message": str(exc)}
                )
            else:
                server.send(
                    method="window/logMessage", params={"type": 2, "message": str(exc)}
                )
