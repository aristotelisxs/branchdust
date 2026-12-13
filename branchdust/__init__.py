"""branchdust — find dead weight in Python projects.

Dead weight = config/code that no longer does any work: declared-but-unused
env vars, always-true/always-false feature flags (dead branches), and the
rules that detect them. Static, offline, zero runtime dependencies.
"""

from __future__ import annotations

from .core import (
    AnalysisOptions,
    CleanupAnchor,
    CleanupUnit,
    Finding,
    Project,
    Report,
    Rule,
    ScanIssue,
    Severity,
    SourceSpan,
    scan,
)

__version__ = "0.1.0"

__all__ = [
    "AnalysisOptions",
    "CleanupAnchor",
    "CleanupUnit",
    "Finding",
    "Project",
    "Report",
    "Rule",
    "ScanIssue",
    "Severity",
    "SourceSpan",
    "__version__",
    "scan",
]
