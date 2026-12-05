"""Keep the installed agent-skill catalogue out of every prompt.

Freebuff/Codebuff, Claude Code and the other agent clients list every skill in
``.agents/skills/*/SKILL.md`` and ``.claude/skills/*/SKILL.md`` in the request;
the whole catalogue is ~1.5k skills and ~113k tokens per request.

So it is split:

* ``skills-allowlist.txt`` — the curated set, copied into both auto-loaded
  directories and offered to the model by name.
* ``skills-library/`` — everything else, installed and readable but in no
  directory any client scans. Promote one by adding its name to the allowlist.

``.agents/skills`` is canonical and ``.claude/skills`` is its copy;
``skills-index.md`` is generated for discovery. Run this after
``npx skills add``/``update``/``install``, which drop the whole catalogue back
into the auto-loaded directories::

    python scripts/sync_skills.py
    python scripts/sync_skills.py --search fhir

Nothing is ever deleted: non-curated skills move to the library, and the
``.claude`` copy is regenerated from ``.agents``.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import textwrap

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ALLOWLIST = os.path.join(ROOT, "skills-allowlist.txt")
INDEX = os.path.join(ROOT, "skills-index.md")
LIBRARY = os.path.join(ROOT, "skills-library")
CANONICAL = os.path.join(ROOT, ".agents", "skills")
DERIVED = os.path.join(ROOT, ".claude", "skills")
ACTIVE = (CANONICAL, DERIVED)

FLAG = re.compile(r"^disable-model-invocation:[^\n]*\n?", re.MULTILINE)
DESCRIPTION = re.compile(r"^description:\s*(.+?)(?:\n[a-zA-Z-]+:|\n---)", re.S | re.MULTILINE)


def skill_md(skills_dir: str, name: str) -> str:
    return os.path.join(skills_dir, name, "SKILL.md")


def skills(skills_dir: str) -> list[str]:
    """Installed skill names under skills_dir."""
    if not os.path.isdir(skills_dir):
        return []
    return sorted(
        name for name in os.listdir(skills_dir) if os.path.isfile(skill_md(skills_dir, name))
    )


def describe(skills_dir: str, name: str) -> str:
    with open(skill_md(skills_dir, name), encoding="utf-8", errors="replace") as handle:
        text = handle.read()
    match = DESCRIPTION.search(text)
    return " ".join(match.group(1).split()).lstrip("> -").strip("\"'") if match else ""


def manifest(path: str) -> list[tuple[str, int, int]]:
    """(relative path, size, mtime) per file.

    ``copytree`` preserves mtimes, so an untouched copy matches and a
    reinstalled or hand-edited skill does not.
    """
    return sorted(
        (
            os.path.relpath(os.path.join(base, name), path).replace(os.sep, "/"),
            os.path.getsize(os.path.join(base, name)),
            os.path.getmtime(os.path.join(base, name)),
        )
        for base, _dirs, files in os.walk(path)
        for name in files
    )


def replace_copy(source: str, target: str) -> None:
    if os.path.isdir(target):
        shutil.rmtree(target)
    shutil.copytree(source, target)


def unflag(path: str) -> bool:
    """Drop the model-invocation opt-out from a curated skill's frontmatter."""
    with open(path, encoding="utf-8", newline="") as handle:
        text = handle.read()
    opener = re.match(r"^\ufeff?---[ \t]*\r?\n", text)
    closing = text.find("\n---", opener.end() if opener else 0)
    if not opener or closing == -1:
        return False
    frontmatter, tail = text[opener.end() : closing], text[closing:]
    if not FLAG.search(frontmatter):
        return False
    with open(path, "w", encoding="utf-8", newline="") as handle:
        handle.write(text[: opener.end()] + FLAG.sub("", frontmatter) + tail)
    return True


def prune_strays() -> int:
    """Delete directories in the load paths that are not skills (interrupted copies)."""
    removed = 0
    for skills_dir in ACTIVE:
        if not os.path.isdir(skills_dir):
            continue
        for name in os.listdir(skills_dir):
            entry = os.path.join(skills_dir, name)
            if os.path.isdir(entry) and not os.path.isfile(os.path.join(entry, "SKILL.md")):
                shutil.rmtree(entry)
                removed += 1
    return removed


def archive(allow: set[str]) -> tuple[int, int]:
    """Move every non-allowlisted skill out of the load paths into the library."""
    archived = refreshed = 0
    for name in sorted({*skills(CANONICAL), *skills(DERIVED)} - allow):
        sources = [d for d in ACTIVE if os.path.isfile(skill_md(d, name))]
        target = os.path.join(LIBRARY, name)
        replacing = os.path.isdir(target)
        if replacing:
            shutil.rmtree(target)
        else:
            os.makedirs(LIBRARY, exist_ok=True)
        shutil.move(os.path.join(sources[0], name), target)
        for extra in sources[1:]:
            shutil.rmtree(os.path.join(extra, name))
        if replacing:
            refreshed += 1
        else:
            archived += 1
    return archived, refreshed


def promote(allow: set[str]) -> tuple[int, int, int]:
    """Put every allowlisted skill in .agents/skills and mirror it to .claude/skills."""
    promoted = derived = cleaned = 0
    for name in sorted(allow):
        canonical = os.path.join(CANONICAL, name)
        if not os.path.isfile(os.path.join(canonical, "SKILL.md")):
            fallbacks = (os.path.join(LIBRARY, name), *(os.path.join(d, name) for d in ACTIVE))
            source = next(
                (p for p in fallbacks if os.path.isfile(os.path.join(p, "SKILL.md"))), None
            )
            if source is None:
                print(f"WARNING: allowlisted but not installed anywhere: {name}")
                continue
            replace_copy(source, canonical)
            promoted += 1
        if unflag(os.path.join(canonical, "SKILL.md")):
            cleaned += 1
        derived_dir = os.path.join(DERIVED, name)
        if manifest(canonical) != manifest(derived_dir):
            replace_copy(canonical, derived_dir)
            derived += 1
        if os.path.isdir(os.path.join(LIBRARY, name)):
            shutil.rmtree(os.path.join(LIBRARY, name))
    return promoted, derived, cleaned


def shorten(text: str, width: int = 110) -> str:
    return textwrap.shorten(text, width=width, placeholder="...") if text else ""


def write_index() -> None:
    active, library = skills(CANONICAL), skills(LIBRARY)
    chars = sum(len(describe(CANONICAL, name)) for name in active)
    lines = [
        "# Agent skill catalogue",
        "",
        "Generated by `scripts/sync_skills.py` — do not edit by hand.",
        "",
        f"{len(active) + len(library)} skills installed. {len(active)} are **active**:",
        "copied into `.agents/skills/` and `.claude/skills/`, so every agent client",
        f"sees them in the request (~{chars / 4000:.1f}k tokens).",
        f"The other {len(library)} sit in `skills-library/`: installed and readable,",
        "but in no directory a client scans. Promote one by adding its name to",
        "`skills-allowlist.txt` and re-running this script.",
        "",
        "## Active",
        "",
        *(f"- `{name}` - {shorten(describe(CANONICAL, name))}" for name in active),
        "",
        "## Library (on demand)",
        "",
        *(f"- `{name}` - {shorten(describe(LIBRARY, name))}" for name in library),
    ]
    with open(INDEX, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(lines) + "\n")


def search(term: str) -> int:
    if not os.path.isfile(INDEX):
        raise SystemExit("skills-index.md is missing; run this script without --search first")
    needle = term.lower()
    with open(INDEX, encoding="utf-8") as handle:
        hits = [
            line.rstrip() for line in handle if line.startswith("- `") and needle in line.lower()
        ]
    print("\n".join(hits) if hits else f"no skill matches {term!r}")
    print(f"{len(hits)} match(es) for {term!r}")
    return 0 if hits else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--search", metavar="TERM", help="find a skill in skills-index.md")
    args = parser.parse_args()
    if args.search:
        return search(args.search)

    if not os.path.isfile(ALLOWLIST):
        raise SystemExit(f"missing allowlist: {ALLOWLIST}")
    with open(ALLOWLIST, encoding="utf-8") as handle:
        allow = {line.strip() for line in handle if line.strip() and not line.startswith("#")}

    strays = prune_strays()
    archived, refreshed = archive(allow)
    promoted, derived, cleaned = promote(allow)
    write_index()
    print(
        f"active={len(skills(CANONICAL))} library={len(skills(LIBRARY))} allowlisted={len(allow)} "
        f"archived={archived} refreshed={refreshed} promoted={promoted} "
        f"derived={derived} cleaned={cleaned} strays={strays}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
