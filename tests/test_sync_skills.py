"""Unit tests for ``scripts/sync_skills.py``, the agent-skill catalogue sync.

The script moves directory trees between three locations, so each test builds a
throwaway project next to a copy of it and runs it as a subprocess. That is the
same entry point a maintainer uses, and it keeps the script free of test-only
parameters.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "sync_skills.py"


def project(tmp_path: Path, allowlist: str) -> Path:
    """A throwaway repository containing the script and an allowlist."""
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "sync_skills.py").write_text(
        SCRIPT.read_text(encoding="utf-8"), encoding="utf-8"
    )
    (tmp_path / "skills-allowlist.txt").write_text(allowlist, encoding="utf-8")
    return tmp_path


def skill(root: Path, name: str, description: str) -> Path:
    """Create `<root>/<name>/SKILL.md` and return the skill directory."""
    directory = root / name
    directory.mkdir(parents=True)
    (directory / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: {description}\n---\n\nbody\n", encoding="utf-8"
    )
    return directory


def run(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(root / "scripts" / "sync_skills.py"), *args],
        cwd=root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )


def test_archives_non_allowlisted_and_promotes_from_derived(tmp_path):
    root = project(tmp_path, "alpha\n")
    skill(root / ".agents" / "skills", "beta", "fresh from a reinstall")
    skill(root / "skills-library", "beta", "stale library copy")
    skill(root / ".claude" / "skills", "alpha", "only present in the derived tree")

    run(root)

    # A fresh install replaces the stale library copy instead of being dropped.
    assert "fresh from a reinstall" in (root / "skills-library" / "beta" / "SKILL.md").read_text()
    # An allowlisted skill found only in the derived tree is promoted.
    assert (root / ".agents" / "skills" / "alpha" / "SKILL.md").is_file()
    assert not (root / ".agents" / "skills" / "beta").exists()


def test_mirrors_reference_files_and_sets_strays_aside(tmp_path):
    root = project(tmp_path, "beta\n")
    canonical = skill(root / ".agents" / "skills", "beta", "beta")
    (canonical / "references").mkdir()
    (canonical / "references" / "data.txt").write_text("canonical-v1", encoding="utf-8")
    derived = skill(root / ".claude" / "skills", "beta", "beta")
    (derived / "references").mkdir()
    (derived / "references" / "data.txt").write_text("stale-derived", encoding="utf-8")
    stray = root / ".agents" / "skills" / "partial"
    stray.mkdir()
    (stray / "notes.txt").write_text("keep me", encoding="utf-8")

    run(root)

    assert (
        root / ".claude" / "skills" / "beta" / "references" / "data.txt"
    ).read_text() == "canonical-v1"
    assert not stray.exists()
    # A directory without SKILL.md is an interrupted copy: moved aside, not deleted.
    assert (root / "skills-library" / "_strays" / "partial" / "notes.txt").read_text() == "keep me"


def test_second_run_changes_nothing(tmp_path):
    root = project(tmp_path, "beta\n")
    skill(root / ".agents" / "skills", "beta", "beta")

    run(root)
    output = run(root).stdout

    for counter in ("archived=0", "refreshed=0", "promoted=0", "derived=0", "strays=0"):
        assert counter in output


def test_search_reads_past_the_index_truncation(tmp_path):
    root = project(tmp_path, "beta\n")
    skill(
        root / ".agents" / "skills",
        "beta",
        "Charts and layout review. " + "padding " * 40 + "also covers axe-core checks.",
    )
    skill(
        root / "skills-library",
        "gamma",
        "Another archived skill. " + "padding " * 40 + "with lighthouse budgets at the end.",
    )

    assert "beta" in run(root, "--search", "axe-core").stdout
    assert "gamma" in run(root, "--search", "lighthouse").stdout
