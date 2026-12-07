"""Keep the installed agent-skill catalogue out of every prompt.

Clients list every skill in ``.agents/skills/*/SKILL.md`` and
``.claude/skills/*/SKILL.md`` in the request, and the full catalogue is ~1.5k
skills and ~113k tokens per request. So it is split: ``skills-allowlist.txt``
is the curated set, copied into both auto-loaded directories and offered to the
model by name; ``skills-library/`` holds everything else, installed and readable
but in no directory any client scans.

``.agents/skills`` is canonical and ``.claude/skills`` is its copy;
``skills-index.md`` is generated for discovery. Run this after
``npx skills add``/``update``/``install``, which drop the whole catalogue back
into the auto-loaded directories::

    python scripts/sync_skills.py
    python scripts/sync_skills.py --search fhir
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import sys
import textwrap

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ALLOWLIST = os.path.join(ROOT, "skills-allowlist.txt")
INDEX = os.path.join(ROOT, "skills-index.md")
LIBRARY = os.path.join(ROOT, "skills-library")
CANONICAL = os.path.join(ROOT, ".agents", "skills")
DERIVED = os.path.join(ROOT, ".claude", "skills")
ACTIVE = (CANONICAL, DERIVED)
STRAYS = os.path.join(LIBRARY, "_strays")

FLAG = re.compile(r"^disable-model-invocation:[^\n]*\n?", re.MULTILINE)
DESCRIPTION = re.compile(r"^description:\s*(.+?)(?:\n[a-zA-Z-]+:|\n---)", re.S | re.MULTILINE)

INDEX_WIDTH = 110
SEARCH_WIDTH = 150


def skill_md(skills_dir: str, name: str) -> str:
    return os.path.join(skills_dir, name, "SKILL.md")


def skills(skills_dir: str) -> list[str]:
    """Installed skill names under skills_dir."""
    if not os.path.isdir(skills_dir):
        return []
    return sorted(n for n in os.listdir(skills_dir) if os.path.isfile(skill_md(skills_dir, n)))


def describe(skills_dir: str, name: str) -> str:
    with open(skill_md(skills_dir, name), encoding="utf-8", errors="replace") as handle:
        text = handle.read()
    match = DESCRIPTION.search(text)
    return " ".join(match.group(1).split()).lstrip("> -").strip("\"'") if match else ""


def snippet(description: str, term: str = "", width: int = INDEX_WIDTH) -> str:
    """A one-line description, keeping ``term`` visible when it sits past the head.

    A term wider than the window is printed whole rather than cut off.
    """
    shortened = textwrap.shorten(description, width, placeholder="...")
    match = re.search(re.escape(term), description, re.IGNORECASE) if term else None
    if match is None or match.group(0) in shortened:
        return shortened
    start, end = match.span()
    body_width = width - 6  # room for an ellipsis on either side
    if end - start >= body_width:
        return f"...{description[start:end]}"
    left = max(0, start - (body_width - (end - start)) // 2)
    right = min(len(description), left + body_width)
    left = max(0, right - body_width)
    space = description.find(" ", left, start)  # trim the partial word, keep the context
    if space != -1:
        left = space + 1
    space = description.rfind(" ", end, right)
    if space != -1:
        right = space
    return (
        f"{'...' if left > 0 else ''}{description[left:right]}"
        f"{'...' if right < len(description) else ''}"
    )


def load_allowlist() -> list[str]:
    """Curated skill names in file order, ignoring comments and blank lines."""
    names = []
    with open(ALLOWLIST, encoding="utf-8") as handle:
        for line in handle:
            entry = line.strip()
            if entry and not entry.startswith("#"):
                names.append(entry)
    return names


def manifest(path: str) -> list[tuple[str, int, int]]:
    """(relative path, size, mtime_ns) per file.

    ``copytree`` preserves mtimes, so an untouched copy matches and a
    reinstalled or hand-edited skill does not.
    """
    found = []
    for base, _dirs, files in os.walk(path):
        for name in files:
            full = os.path.join(base, name)
            stat = os.stat(full)
            found.append(
                (os.path.relpath(full, path).replace(os.sep, "/"), stat.st_size, stat.st_mtime_ns)
            )
    return sorted(found)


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
    cleaned = FLAG.sub("", frontmatter).rstrip("\n")
    with open(path, "w", encoding="utf-8", newline="") as handle:
        handle.write(text[: opener.end()] + cleaned + tail)
    return True


def set_aside_strays() -> int:
    """Move directories that are not skills (interrupted copies) out of the load paths."""
    moved = 0
    for skills_dir in ACTIVE:
        if not os.path.isdir(skills_dir):
            continue
        for name in os.listdir(skills_dir):
            entry = os.path.join(skills_dir, name)
            if not os.path.isdir(entry) or os.path.isfile(skill_md(skills_dir, name)):
                continue
            target, serial = os.path.join(STRAYS, name), 1
            os.makedirs(STRAYS, exist_ok=True)
            while os.path.exists(target):
                target = os.path.join(STRAYS, f"{name}-{serial}")
                serial += 1
            shutil.move(entry, target)
            moved += 1
    return moved


def archive(allow: set[str], stats: dict[str, int]) -> None:
    """Move every non-allowlisted skill out of the load paths into the library."""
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
        stats["refreshed" if replacing else "archived"] += 1


def promote(allow: set[str], stats: dict[str, int]) -> None:
    """Put every allowlisted skill in .agents/skills and mirror it to .claude/skills."""
    for name in sorted(allow):
        canonical = os.path.join(CANONICAL, name)
        if not os.path.isfile(os.path.join(canonical, "SKILL.md")):
            fallbacks = (os.path.join(LIBRARY, name), os.path.join(DERIVED, name))
            source = next(p for p in fallbacks if os.path.isfile(os.path.join(p, "SKILL.md")))
            replace_copy(source, canonical)
            stats["promoted"] += 1
        if unflag(os.path.join(canonical, "SKILL.md")):
            stats["cleaned"] += 1
        derived = os.path.join(DERIVED, name)
        if manifest(canonical) != manifest(derived):
            replace_copy(canonical, derived)
            stats["derived"] += 1
        if os.path.isdir(os.path.join(LIBRARY, name)):
            shutil.rmtree(os.path.join(LIBRARY, name))


def render_index() -> str:
    active = {name: describe(CANONICAL, name) for name in skills(CANONICAL)}
    library = {name: describe(LIBRARY, name) for name in skills(LIBRARY)}
    chars = sum(len(description) for description in active.values())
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
        *(f"- `{n}` - {snippet(d)}" for n, d in active.items()),
        "",
        "## Library (on demand)",
        "",
        *(f"- `{n}` - {snippet(d)}" for n, d in library.items()),
    ]
    return "\n".join(lines) + "\n"


def write_index() -> None:
    with open(INDEX, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(render_index())


def search(term: str) -> int:
    # Windows consoles default to a legacy code page; emit UTF-8 regardless.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    needle = term.strip().lower()
    if not needle:
        print("empty search term")
        return 2
    hits = 0
    for label, skills_dir in (("active", CANONICAL), ("library", LIBRARY)):
        for name in skills(skills_dir):
            description = describe(skills_dir, name)
            if needle in name.lower() or needle in description.lower():
                hits += 1
                print(f"[{label}] {name} - {snippet(description, term.strip(), SEARCH_WIDTH)}")
    print(f"{hits} match(es) for {term!r}")
    return 0 if hits else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--search", metavar="TERM", help="find a skill in either tier")
    args = parser.parse_args()
    if args.search is not None:
        return search(args.search)

    if not os.path.isfile(ALLOWLIST):
        raise SystemExit(f"missing allowlist: {ALLOWLIST}")
    allow = set(load_allowlist())
    installed = {*skills(CANONICAL), *skills(DERIVED), *skills(LIBRARY)}
    if allow and not installed:
        raise SystemExit(
            "no skills installed: run `npx skills install` first (see skills-lock.json)"
        )
    missing = sorted(allow - installed)
    if missing:
        raise SystemExit(f"allowlisted but not installed: {' '.join(missing)}")

    stats = dict.fromkeys(("archived", "refreshed", "promoted", "derived", "cleaned"), 0)
    strays = set_aside_strays()
    archive(allow, stats)
    promote(allow, stats)
    write_index()
    counters = " ".join(f"{key}={value}" for key, value in stats.items())
    print(
        f"active={len(skills(CANONICAL))} library={len(skills(LIBRARY))} "
        f"allowlisted={len(allow)} strays={strays} {counters}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
