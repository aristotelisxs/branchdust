"""Benchmark fresh CLI processes on pinned checkouts or synthetic fixtures."""

from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from statistics import median

from branchdust.cli import _build_parser, _scan
from branchdust.core import SKIP_DIRS


def _stress(root: Path) -> None:
    source = "".join(
        f"def _helper_{part}():\n    return {part}\n" for part in range(500)
    )
    for index in range(100):
        (root / f"module_{index}.py").write_text(source, encoding="utf-8")


def _smoke(root: Path) -> None:
    files = {
        ".env.example": "ACTIVE=\nRETIRED=\n",
        "app.py": (
            'import os\nos.getenv("ACTIVE")\n'
            "USE_OLD = False\ndef _old_helper():\n    return 0\n"
            "if USE_OLD:\n    _old_helper()\n"
        ),
        ".github/workflows/test.yml": (
            "jobs:\n  build:\n    steps:\n      - if: false\n"
            "        run: echo retired\n      - run: echo live\n"
        ),
    }
    for relative, content in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")


def _python_size(root: Path) -> tuple[int, int]:
    files = lines = 0
    for directory, dirs, filenames in os.walk(root):
        parent = Path(directory)
        dirs[:] = [
            name
            for name in dirs
            if name not in SKIP_DIRS and not (parent / name).is_symlink()
        ]
        for name in filenames:
            path = parent / name
            if path.suffix == ".py" and not path.is_symlink() and path.is_file():
                files += 1
                lines += len(path.read_bytes().splitlines())
    return files, lines


def main() -> None:
    """Measure CLI scans in fresh processes and print machine-readable results."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=3)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--repo", type=Path, help="Scan an existing checkout.")
    source.add_argument("--fixture", choices=("stress", "smoke"), default="stress")
    parser.add_argument("--mode", choices=("quiet", "json"), default="quiet")
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be positive")
    with tempfile.TemporaryDirectory() as temporary:
        root = args.repo.resolve() if args.repo else Path(temporary)
        if args.repo is None:
            (_stress if args.fixture == "stress" else _smoke)(root)
        durations = []
        for _ in range(args.runs):
            start = time.perf_counter()
            subprocess.run(
                [sys.executable, "-m", "branchdust.cli", f"--{args.mode}", str(root)],
                check=True,
                stdout=subprocess.DEVNULL,
            )
            durations.append(round((time.perf_counter() - start) * 1000, 1))

        # Gather coverage and findings outside the timed interval.
        report = _scan(_build_parser().parse_args([str(root)]))
        files, lines = _python_size(root)
        if args.repo is None and args.fixture == "smoke":
            expected = {"env_var": 1, "flag": 1, "code": 1, "ci_step": 1}
            if report.counts_by_kind != expected or report.incomplete:
                raise SystemExit(
                    "Four-rule smoke requires branchdust[ci] and full coverage"
                )
        print(
            json.dumps(
                {
                    "mode": args.mode,
                    "python": platform.python_version(),
                    "python_files": files,
                    "python_lines": lines,
                    "files_scanned": report.files_scanned,
                    "findings": report.counts_by_kind,
                    "skipped_inputs": len(report.skipped),
                    "runs_ms": durations,
                    "median_ms": median(durations),
                    "min_ms": min(durations),
                    "max_ms": max(durations),
                }
            )
        )


if __name__ == "__main__":
    main()
