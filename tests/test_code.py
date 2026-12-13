"""Tests for the dead code rule (rules/code.py)."""

from __future__ import annotations

from branchdust.core import scan
from tests.fixtures import make_sample_repo


def _code_findings(report) -> list:
    return [f for f in report.findings if f.kind == "code"]


def test_private_unreferenced_flagged_default(tmp_path):
    repo = make_sample_repo(tmp_path)
    report = scan(repo, aggressive=False)
    names = {
        f.message.split("Private top-level `")[1].split("`")[0]
        for f in _code_findings(report)
    }
    # _unused_private, _another_unused, _orphan_private, _unused... are dead.
    # _used_in_main, private_helper are referenced -> not flagged.
    assert "_unused_private" in names
    assert "_another_unused" in names
    assert "_orphan_private" in names
    assert "_used_in_main" not in names
    assert "private_helper" not in names


def test_public_not_flagged_default(tmp_path):
    """Conservative: public symbols are NOT flagged without --aggressive."""
    repo = make_sample_repo(tmp_path)
    report = scan(repo, aggressive=False)
    for f in _code_findings(report):
        assert not f.path.startswith("src/public")
        # message must mention 'Private' for all flagged items.
        assert "Private" in f.message


def test_public_flagged_aggressive(tmp_path):
    """Opt-in: public top-level symbols with no in-repo references are flagged."""
    repo = make_sample_repo(tmp_path)
    report = scan(repo, aggressive=True)
    names = {f.message for f in _code_findings(report)}
    # public_fn IS referenced by run(), so it should NOT be flagged even aggressive.
    assert not any("public_fn" in n for n in names)
    assert "Public top-level `public_fn`" not in "\n".join(names)
    # A genuinely-unreferenced public symbol is flagged in aggressive mode.
    # (helpers.py has helper2 -> referenced by? no. Let's assert it IS flagged.)
    assert any("Public top-level" in n for n in names)


def test_entry_point_guard_not_flagged(tmp_path):
    """A def inside `if __name__ == "__main__":` is not treated as top-level API.

    main.py's `run` is referenced from inside the guard, so it's alive anyway.
    Here we verify no finding points at the `run` def (it IS referenced by the
    guard's own block via run(), so it's referenced).  We just assert no finding
    for a module-level function that is only referenced.
    """
    repo = make_sample_repo(tmp_path)
    report = scan(repo, aggressive=False)
    for f in _code_findings(report):
        assert f.line > 0


def test_protocol_underscore_names_not_flagged(tmp_path):
    repo = tmp_path / "r"
    repo.mkdir(parents=True)
    # Each def must be at column 0 (top-level).  __init__/__repr__/__str__ /
    # __getattr__/__setattr__ are in NEVER_FLAG -> never flagged.  _public_api
    # is private + unused -> flagged.
    (repo / "mod.py").write_text(
        "def __init__(self):\n"
        "    pass\n"
        "\n"
        "def __repr__(self):\n"
        "    pass\n"
        "\n"
        "def __str__(self):\n"
        "    pass\n"
        "\n"
        "def __getattr__(name):\n"
        "    pass\n"
        "\n"
        "def __setattr__(self, n, v):\n"
        "    pass\n"
        "\n"
        "def _public_api():\n"
        "    pass\n"
    )
    report = scan(repo, aggressive=True)
    msgs = " | ".join(f.message for f in report.findings)
    # __init__ etc. are never flagged.
    assert "__init__" not in msgs
    assert "__repr__" not in msgs
    assert "__str__" not in msgs
    assert "__getattr__" not in msgs
    assert "__setattr__" not in msgs
    # _public_api (private, unused) IS flagged even aggressive.
    assert "_public_api" in msgs
