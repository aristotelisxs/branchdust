"""Reproduce the 100k-line cold-scan measurement with synthetic Python."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from statistics import median


def main() -> None:
    """Measure CLI scans in fresh processes and print machine-readable timings."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--repo", type=Path, help="Override the synthetic checkout.")
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be positive")
    with tempfile.TemporaryDirectory() as temporary:
        root = args.repo or Path(temporary)
        if args.repo is None:
            for index in range(100):
                source = "".join(
                    f"def _helper_{part}():\n    return {part}\n" for part in range(500)
                )
                (root / f"module_{index}.py").write_text(source, encoding="utf-8")
        durations = []
        for _ in range(args.runs):
            start = time.perf_counter()
            subprocess.run(
                [sys.executable, "-m", "branchdust.cli", "--quiet", str(root)],
                check=True,
                stdout=subprocess.DEVNULL,
            )
            durations.append(round((time.perf_counter() - start) * 1000, 1))
    print(json.dumps({"runs_ms": durations, "median_ms": median(durations)}))


if __name__ == "__main__":
    main()
