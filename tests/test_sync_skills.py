"""Unit tests for ``scripts/sync_skills.py``, the agent-skill catalogue sync.

The script moves directory trees between three locations, so each test builds a
throwaway project next to a copy of it and runs it as a subprocess. That is the
same entry point a maintainer uses, and it keeps the script free of test-only
parameters.
"""

from __future__ import annotations

import importlib
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "sync_skills.py"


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


def run(
    root: Path, *args: str, check: bool = True, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(root / "scripts" / "sync_skills.py"), *args],
        cwd=root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=check,
        env={**os.environ, **env} if env else None,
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


def test_search_shows_the_term_that_matched(tmp_path):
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

    for term, name in (("axe-core", "beta"), ("lighthouse", "gamma")):
        line = next(
            line
            for line in run(root, "--search", term).stdout.splitlines()
            if f"] {name} - " in line
        )
        excerpt = line.split(f"] {name} - ", 1)[1]
        # A hit has to explain itself: the term and the words around it are both shown.
        assert term in excerpt.lower(), line
        assert len(excerpt) >= 90, line

    with pytest.raises(subprocess.CalledProcessError) as miss:
        run(root, "--search", "no-such-skill")
    assert miss.value.returncode == 1
    with pytest.raises(subprocess.CalledProcessError) as empty:
        run(root, "--search", "")
    assert empty.value.returncode == 2


def test_search_emits_utf8_under_a_legacy_console_encoding(tmp_path):
    root = project(tmp_path, "beta\n")
    skill(root / ".agents" / "skills", "beta", "Charts \u2014 also reviews layout.")

    # Windows consoles default to cp1252, which would turn the em dash into one
    # undecodable byte. The search output must stay UTF-8 whatever the console.
    output = run(root, "--search", "charts", env={"PYTHONIOENCODING": "cp1252"}).stdout

    assert "\u2014" in output
    assert "\ufffd" not in output


def load_sync_module():
    """The script itself, so the index guard compares against its own renderer."""
    sys.path.insert(0, str(SCRIPT.parent))
    try:
        return importlib.import_module("sync_skills")
    finally:
        sys.path.remove(str(SCRIPT.parent))


def test_tracked_index_matches_the_allowlist():
    """CI-safe: both files are tracked, while the catalogue itself is gitignored."""
    module = load_sync_module()
    names = module.load_allowlist()
    assert len(names) == len(set(names)), "duplicate names in skills-allowlist.txt"

    index = (ROOT / "skills-index.md").read_text(encoding="utf-8")
    active = index.split("## Active", 1)[1].split("## Library", 1)[0]
    assert set(re.findall(r"^- `([^`]+)`", active, re.MULTILINE)) == set(names)

    header = re.search(r"(\d+) are \*\*active\*\*", index)
    assert header, "index header no longer reports the active count"
    assert int(header.group(1)) == len(names)


@pytest.mark.skipif(
    not (ROOT / "skills-library").is_dir(),
    reason="the catalogue is gitignored, so it is only installed on a developer machine",
)
def test_tracked_index_is_exactly_what_the_sync_would_write():
    """A stale description, count, or library entry in the index must fail here."""
    module = load_sync_module()
    assert set(module.load_allowlist()) == set(module.skills(module.CANONICAL))

    rendered = module.render_index().encode("utf-8")
    assert (ROOT / "skills-index.md").read_bytes() == rendered, "stale: re-run the sync"


def test_snippet_keeps_a_term_wider_than_the_window():
    module = load_sync_module()
    wide = "wide-" + "x" * 200
    description = "start " + "padding " * 40 + wide

    assert module.snippet(description, wide) == f"...{wide}"
    assert module.snippet(description, "start").startswith("start")
    assert "end-term" in module.snippet(description + " end-term", "end-term")
    assert module.snippet("short description", "absent") == "short description"


def test_allowlist_ignores_comments_and_blank_lines(tmp_path):
    root = project(tmp_path, "# curated set\n  # indented comment\n\nalpha\n")
    skill(root / ".agents" / "skills", "alpha", "alpha")

    output = run(root).stdout

    assert "allowlisted=1" in output
    assert "active=1" in output


def test_refuses_to_rewrite_the_index_with_nothing_installed(tmp_path):
    root = project(tmp_path, "alpha\n")
    index = root / "skills-index.md"
    index.write_text("previous catalogue\n", encoding="utf-8")

    with pytest.raises(subprocess.CalledProcessError):
        run(root)

    assert index.read_text(encoding="utf-8") == "previous catalogue\n"


def test_unknown_allowlist_entry_fails_before_touching_anything(tmp_path):
    root = project(tmp_path, "alpha\nuninstalled-skill\n")
    skill(root / ".agents" / "skills", "alpha", "alpha")
    index = root / "skills-index.md"
    index.write_text("previous catalogue\n", encoding="utf-8")

    with pytest.raises(subprocess.CalledProcessError) as failure:
        run(root)

    assert failure.value.returncode == 1
    assert "uninstalled-skill" in failure.value.stderr
    assert index.read_text(encoding="utf-8") == "previous catalogue\n"
    assert not (root / ".claude" / "skills").exists()


def test_strips_the_model_invocation_flag_without_reformatting(tmp_path):
    root = project(tmp_path, "beta\n")
    path = skill(root / ".agents" / "skills", "beta", "beta") / "SKILL.md"
    path.write_text(
        "---\nname: beta\ndescription: beta\ndisable-model-invocation: true\n---\n\nline one\nline two\n",
        encoding="utf-8",
    )

    run(root)

    text = path.read_text(encoding="utf-8")
    assert "disable-model-invocation" not in text
    assert text.endswith("\n---\n\nline one\nline two\n")
    assert "\n\n---" not in text
