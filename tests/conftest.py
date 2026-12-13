"""Fixture factory: build synthetic project trees on disk (fake-backed).

Tests never touch a real project — they build a throwaway tree under
pytest's ``tmp_path`` with a synthetic ``.env.example`` and Python file,
then assert on the findings.  This keeps the suite hermetic and fast.
"""

from __future__ import annotations

from pathlib import Path

import pytest


def _make_project(
    tmp_path: Path,
    env_example: str = "",
    app_code: str = "",
) -> Path:
    """Write a synthetic project into ``tmp_path`` and return it."""
    if env_example:
        (tmp_path / ".env.example").write_text(env_example, encoding="utf-8")
    if app_code:
        (tmp_path / "app.py").write_text(app_code, encoding="utf-8")
    return tmp_path


@pytest.fixture
def make_project(tmp_path: Path):
    """Factory fixture: returns a closure building a project tree.

    Test bodies keep the ``make_project(tmp_path, ...)`` shape; the factory
    captures the per-test ``tmp_path``.
    """

    def build(
        root: Path,
        env_example: str = "",
        app_code: str = "",
    ) -> Path:
        """Write an optional ``.env.example`` and ``app.py`` into ``root``."""
        return _make_project(root, env_example=env_example, app_code=app_code)

    return build
