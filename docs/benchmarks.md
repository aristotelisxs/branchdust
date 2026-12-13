# BranchDust benchmarks

These are end-to-end CLI timings from December 13, 2026. Each case ran nine
times on Windows build 26300 with CPython 3.12.10, the `[ci]` extra, and an
Intel Core i5-13400F. The runner timed fresh processes serially with normal
OS file caching. Timings include interpreter startup, discovery, parsing,
analysis, and the selected output mode. Stdout was discarded by the parent
process. Python line counts are physical lines, including comments and blanks.

The initial runs surfaced a rule error in both public repos. The code graph
was passing import aliases to a counter as string values instead of counts.
The benchmark was rerun after fixing the counter and adding a regression
for an aliased import followed by a rebinding.

## Real-project inputs

- FastAPI 0.115.12, pinned to [`628c34e0cae200564d191c95d7edea78c88c4b5e`](https://github.com/fastapi/fastapi/tree/628c34e0cae200564d191c95d7edea78c88c4b5e)
- Starlette 0.46.2, pinned to [`4a811767bcba6e933bf7a8b48edef5993ce8948e`](https://github.com/encode/starlette/tree/4a811767bcba6e933bf7a8b48edef5993ce8948e)

BranchDust scanned both full source trees without installing their dependencies
or running their code. Their default scans reported zero skipped inputs and
zero candidates. The unmodified scans measure throughput. The controlled
fixtures measure detection against expected findings.

## Reproduce the runs

From this checkout, install the optional workflow parser with
`python -m pip install -e ".[ci]"`. Run all cases serially under the same
interpreter. The public repos are only needed for the real-project cases.

```bash
git clone --depth 1 --branch 0.115.12 https://github.com/fastapi/fastapi.git build/benchmark-fastapi-0.115.12
git clone --depth 1 --branch 0.46.2 https://github.com/encode/starlette.git build/benchmark-starlette-0.46.2
git -C build/benchmark-fastapi-0.115.12 rev-parse HEAD
git -C build/benchmark-starlette-0.46.2 rev-parse HEAD

python -m tests.benchmark_scan --fixture smoke --mode json --runs 9
python -m tests.benchmark_scan --repo build/benchmark-starlette-0.46.2 --runs 9
python -m tests.benchmark_scan --repo build/benchmark-fastapi-0.115.12 --runs 9
python -m tests.benchmark_scan --repo build/benchmark-fastapi-0.115.12 --mode json --runs 9
python -m tests.benchmark_scan --fixture stress --runs 9
```

The [benchmark runner](../tests/benchmark_scan.py) reports every sample,
the median and range, candidate counts by rule, and skipped inputs.
The smoke fixture verifies one stale environment key, one unreachable flag
branch, one orphaned helper, and one disabled GitHub Actions step. The stress
fixture consists of 50,000 private functions across 100,000 lines.

For the seeded FastAPI case, extract a fresh copy from the pinned commit.
Place the four-rule fixture in that copy, using a distinct workflow name.

```bash
git -C build/benchmark-fastapi-0.115.12 archive --format=zip --output=../benchmark-fastapi-seeded.zip HEAD
python -m zipfile -e build/benchmark-fastapi-seeded.zip build/benchmark-fastapi-seeded
python - <<'PY'
from pathlib import Path
from tests.benchmark_scan import _smoke

root = Path("build/benchmark-fastapi-seeded")
fixture = root / "branchdust_benchmark_fixture"
workflow = root / ".github/workflows/branchdust-benchmark-fixture.yml"
assert not fixture.exists() and not workflow.exists()
_smoke(fixture)
(fixture / ".github/workflows/test.yml").rename(workflow)
PY
python -m tests.benchmark_scan --repo build/benchmark-fastapi-seeded --mode json --runs 9
```

The seeded scan returned exactly one finding per rule. The added env template
also activated deployment reference scanning across the checkout.

## Measured times

| Workload | Output | Median | Range |
|---|---|---:|---:|
| Four-rule fixture | JSON | 141.6 ms | 137.6–165.5 ms |
| Starlette 0.46.2 | Quiet | 394.3 ms | 389.2–409.9 ms |
| FastAPI 0.115.12 | Quiet | 1,509.0 ms | 1,487.1–2,020.8 ms |
| FastAPI 0.115.12 | JSON | 1,440.4 ms | 1,408.4–1,469.3 ms |
| FastAPI with four seeded cleanup cases | JSON | 2,263.9 ms | 2,108.6–2,333.2 ms |
| Synthetic stress fixture | Quiet | 1,626.3 ms | 1,608.7–2,375.7 ms |
