"""Conservative accounting for bindings visible in a Python syntax tree."""

from __future__ import annotations

import ast
from collections import Counter


def binding_counts(tree: ast.Module) -> Counter[str] | None:
    """Count possible writes across scopes, or return None for star imports."""
    counts: Counter[str] = Counter()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            counts[node.id] += 1
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            counts[node.name] += 1
        elif isinstance(node, ast.arg):
            counts[node.arg] += 1
        elif isinstance(node, ast.Import):
            for alias in node.names:
                counts[alias.asname or alias.name.split(".", 1)[0]] += 1
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name == "*":
                    return None
                counts[alias.asname or alias.name] += 1
        elif isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)):
            if node.name is not None:
                counts[node.name] += 1
        elif isinstance(node, ast.MatchMapping) and node.rest is not None:
            counts[node.rest] += 1
    return counts
