"""Summarize manually adjudicated BranchDust findings from JSON Lines."""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path


def main() -> None:
    """Report adjudicated and pending false-positive metrics by rule."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("labels", type=Path)
    args = parser.parse_args()
    tallies: dict[str, Counter[str]] = defaultdict(Counter)
    repositories: set[str] = set()
    reviewed: set[tuple[str, str, str]] = set()
    with args.labels.open(encoding="utf-8-sig") as source:
        for line, text in enumerate(source, 1):
            if not text.strip():
                continue
            try:
                row = json.loads(text)
                repository, revision, rule, fingerprint = (
                    row[key]
                    for key in ("repository", "revision", "rule", "fingerprint")
                )
                if not all(
                    isinstance(field, str) and field
                    for field in (repository, revision, rule, fingerprint)
                ):
                    parser.error(
                        f"line {line}: finding identifiers must be nonempty strings"
                    )
            except (json.JSONDecodeError, KeyError, TypeError) as exc:
                parser.error(f"line {line}: invalid finding record ({exc})")
            verdict = row.get("verdict", "pending")
            if verdict not in {"accepted", "false_positive", "pending"}:
                parser.error(f"line {line}: unknown verdict {verdict!r}")
            identifier = (repository, revision, fingerprint)
            if identifier in reviewed:
                parser.error(
                    f"line {line}: duplicate finding in this repository revision"
                )
            reviewed.add(identifier)
            repositories.add(repository)
            tallies[rule][verdict] += 1
    results = {}
    for rule, counts in sorted(tallies.items()):
        total = counts["accepted"] + counts["false_positive"]
        results[rule] = {
            "adjudicated": total,
            "false_positives": counts["false_positive"],
            "unreviewed": counts["pending"],
            "false_positive_rate": counts["false_positive"] / total if total else None,
        }
    print(json.dumps({"repositories": len(repositories), "rules": results}, indent=2))


if __name__ == "__main__":
    main()
