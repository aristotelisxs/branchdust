"""Validate representative reports against an externally provided SARIF schema."""

import json
import sys
from pathlib import Path

from jsonschema.validators import validator_for

from branchdust import Report
from branchdust.core import CleanupAnchor, ScanIssue, SourceSpan
from branchdust.sarif import to_sarif
from tests.test_sarif import _report

if __name__ == "__main__":
    schema = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8-sig"))
    validator = validator_for(schema)(schema)
    report = _report()
    report.skipped.append(ScanIssue("bad.py", "could not read Python source"))
    report.findings[0].anchor = CleanupAnchor("env_var", "A", ".env.example", 1)
    report.findings[0].span = SourceSpan(".env.example", 1, 2)
    for candidate in (Report(root=Path(".")), report):
        validator.validate(to_sarif(candidate))
    print("SARIF schema validation passed for empty and populated reports.")
