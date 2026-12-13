# BranchDust scan benchmarks

The [README chart](../README.md#benchmarks) compares full release checkouts,
including the libraries, tests, and examples. BranchDust scans them without
installing their dependencies or running project code.

On December 13, 2026, each measurement used seven fresh CLI processes on Windows
build 26300 with CPython 3.12.10, the `[ci]` extra, and an Intel Core
i5-13400F. The runner executes cases serially with normal OS file caching.
Timings include interpreter startup, discovery, parsing, analysis, and
writing the summary to a discarded stream. Python line counts are physical
lines, including comments and blanks.

## Measured times

| Checkout | Python lines | Median | Range |
|---|---:|---:|---:|
| Starlette 0.46.2 | 17,229 | 0.696 s | 0.671–0.763 s |
| FastAPI 0.115.12 | 87,963 | 2.777 s | 2.741–2.817 s |
| SQLAlchemy 2.0.40 | 586,783 | 13.728 s | 13.478–17.837 s |
| Django 5.2 | 488,009 | 17.641 s | 17.333–29.757 s |

Django's checkout includes one intentionally invalid Python test fixture
that BranchDust reported as skipped. The other three scans reported no
skipped inputs. None reported a rule error.

## Pinned inputs

- Starlette 0.46.2 at [`4a811767bcba6e933bf7a8b48edef5993ce8948e`](https://github.com/encode/starlette/tree/4a811767bcba6e933bf7a8b48edef5993ce8948e)
- FastAPI 0.115.12 at [`628c34e0cae200564d191c95d7edea78c88c4b5e`](https://github.com/fastapi/fastapi/tree/628c34e0cae200564d191c95d7edea78c88c4b5e)
- Django 5.2 at [`9e7cc2b628fe8fd3895986af9b7fc9525034c1b0`](https://github.com/django/django/tree/9e7cc2b628fe8fd3895986af9b7fc9525034c1b0)
- SQLAlchemy 2.0.40 at [`b4d7376b4c074121917ac9ea509ac60346328acc`](https://github.com/sqlalchemy/sqlalchemy/tree/b4d7376b4c074121917ac9ea509ac60346328acc)

## Reproduce the runs

From the BranchDust checkout, install the project with
`python -m pip install -e ".[ci]"`. Check that each clone's HEAD matches the
pinned commit above before timing it.

```bash
mkdir -p build
git clone --depth 1 --branch 0.46.2 https://github.com/encode/starlette.git build/benchmark-starlette-0.46.2
git clone --depth 1 --branch 0.115.12 https://github.com/fastapi/fastapi.git build/benchmark-fastapi-0.115.12
git clone --depth 1 --branch 5.2 https://github.com/django/django.git build/benchmark-django-5.2
git clone --depth 1 --branch rel_2_0_40 https://github.com/sqlalchemy/sqlalchemy.git build/benchmark-sqlalchemy-2.0.40

python -m tests.benchmark_scan --repo build/benchmark-starlette-0.46.2 --runs 7
python -m tests.benchmark_scan --repo build/benchmark-fastapi-0.115.12 --runs 7
python -m tests.benchmark_scan --repo build/benchmark-django-5.2 --runs 7
python -m tests.benchmark_scan --repo build/benchmark-sqlalchemy-2.0.40 --runs 7
```

The [benchmark runner](../tests/benchmark_scan.py) records every sample,
the median and range, finding counts by rule, and skipped inputs.

The separate 100,000-line synthetic stress case took **1.674 s** median
on the same machine. Reproduce it with
`python -m tests.benchmark_scan --fixture stress --runs 7`.
