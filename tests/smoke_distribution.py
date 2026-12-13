"""Verify the release archives and run the installed CLI outside the checkout."""

import json
import subprocess
import sys
import tarfile
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile


def _one(directory: Path, pattern: str) -> Path:
    (artifact,) = sorted(directory.glob(pattern))
    return artifact.resolve()


def _verify_archives(wheel: Path, sdist: Path) -> None:
    with ZipFile(wheel) as archive:
        names = archive.namelist()
        assert "branchdust/py.typed" in names
        (entry_points,) = [name for name in names if name.endswith("/entry_points.txt")]
        assert b"branchdust = branchdust.cli:main" in archive.read(entry_points)
        if Path("LICENSE").is_file():
            assert any(name.endswith("/licenses/LICENSE") for name in names), names
    with tarfile.open(sdist) as archive:
        names = archive.getnames()
        assert any(name.endswith("/docs/logo.svg") for name in names), names
        assert any(name.endswith("/tests/conftest.py") for name in names), names
        assert any(name.endswith("/tests/fixtures.py") for name in names), names
        if Path("LICENSE").is_file():
            assert any(name.endswith("/LICENSE") for name in names), names


def _smoke(wheel: Path, root: Path) -> None:
    environment = root / "install"
    fixture = root / "fixture"
    fixture.mkdir()
    (fixture / ".env.example").write_text("RETIRED_API_KEY=\n", encoding="utf-8")
    (fixture / "app.py").write_text("import os\n", encoding="utf-8")
    workflow = fixture / ".github" / "workflows" / "build.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text("jobs: {build: {steps: [{run: echo hi}]}}", encoding="utf-8")
    subprocess.run([sys.executable, "-m", "venv", str(environment)], check=True)
    scripts = environment / ("Scripts" if sys.platform == "win32" else "bin")
    suffix = ".exe" if sys.platform == "win32" else ""
    python = str(scripts / f"python{suffix}")
    cli = str(scripts / f"branchdust{suffix}")
    subprocess.run(
        [python, "-m", "pip", "install", "--no-index", str(wheel)], check=True
    )
    subprocess.run(
        [
            python,
            "-c",
            "import importlib.util; assert not importlib.util.find_spec('yaml')",
        ],
        cwd=fixture,
        check=True,
    )
    subprocess.run([cli, "."], cwd=fixture, check=True)
    output = subprocess.check_output([cli, ".", "--json"], cwd=fixture, text=True)
    report = json.loads(output)
    assert report["count"] == 1 and report["findings"][0]["kind"] == "env_var"
    assert report["incomplete"] and "branchdust[ci]" in report["skipped"][0]["reason"]
    subprocess.run(
        [cli, ".", "--baseline-update", "base", "--fail-on"], cwd=fixture, check=True
    )
    subprocess.run(
        [cli, ".", "--baseline", "base", "--fail-on"], cwd=fixture, check=True
    )


if __name__ == "__main__":
    directory = Path(sys.argv[1])
    wheel = _one(directory, "*.whl")
    _verify_archives(wheel, _one(directory, "*.tar.gz"))
    with TemporaryDirectory() as work:
        _smoke(wheel, Path(work))
