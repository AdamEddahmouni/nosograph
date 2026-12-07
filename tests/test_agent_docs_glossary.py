"""Static contracts for the docs glossary and its inline-definition client.

The rendered behavior (first-occurrence linking, tooltip focus handling,
filtering, no-JavaScript completeness) is covered by
``test_agent_docs_glossary_browser.py``; these checks guard the committed
content, wiring, accessibility hooks, and styling without a browser.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
GLOSSARY = DOCS / "concepts" / "glossary.md"
GLOSSARY_JS = DOCS / "javascripts" / "glossary.js"
GLOSSARY_CSS = DOCS / "stylesheets" / "glossary.css"
MKDOCS = ROOT / "mkdocs.yml"

TERM_PATTERN = re.compile(
    r"^## (?P<term>[^{]+?) \{: #(?P<slug>term-[a-z0-9-]+) \}$",
    re.MULTILINE,
)

CORE_SLUGS = {
    "term-claim",
    "term-compare-v2",
    "term-curation-tier",
    "term-curie",
    "term-evidence",
    "term-evidence-direction",
    "term-hypothesis",
    "term-known-absent",
    "term-missingness",
    "term-not-recorded",
    "term-provenance",
    "term-snapshot",
}


def _glossary_text() -> str:
    return GLOSSARY.read_text(encoding="utf-8")


def _terms() -> list[tuple[str, str]]:
    return [
        (match.group("term").strip(), match.group("slug"))
        for match in TERM_PATTERN.finditer(_glossary_text())
    ]


def test_glossary_defines_core_terms_with_unique_anchors() -> None:
    terms = _terms()
    assert len(terms) >= 30
    names = [term.lower() for term, _ in terms]
    slugs = [slug for _, slug in terms]
    assert len(names) == len(set(names))
    assert len(slugs) == len(set(slugs))
    assert set(slugs) >= CORE_SLUGS
    # Alphabetical: a glossary is a lookup surface, and the A–Z chips assume it.
    assert names == sorted(names)


def test_every_term_has_a_real_definition_before_the_next_heading() -> None:
    text = _glossary_text()
    sections = re.split(r"(?m)^## ", text)[1:]
    assert len(sections) == len(_terms())
    for section in sections:
        lines = section.splitlines()
        body = "\n".join(lines[1:]).strip()
        assert body, f"{lines[0]} has no definition"
        assert len(body) > 40, f"{lines[0]} definition is too thin"
        assert not body.startswith("#"), f"{lines[0]} definition is a heading"


def test_glossary_is_wired_into_navigation_assets_and_theme() -> None:
    mkdocs = MKDOCS.read_text(encoding="utf-8")
    assert "Glossary: concepts/glossary.md" in mkdocs
    assert "javascripts/glossary.js" in mkdocs
    assert "stylesheets/glossary.css" in mkdocs
    # Loaded after the shell styles so the glossary layer can override them.
    assert mkdocs.index("stylesheets/glossary.css") > mkdocs.index("stylesheets/docs.css")
    # Cross-links from the concept pages that define the same vocabulary.
    for page in ("evidence.md", "claims.md", "provenance.md"):
        assert "glossary.md" in (DOCS / "concepts" / page).read_text(encoding="utf-8"), page


def test_client_reads_one_canonical_page_and_caches_it() -> None:
    js = GLOSSARY_JS.read_text(encoding="utf-8")
    # The rendered glossary page is the single source of truth.
    assert "const GLOSSARY_PATHS = ['concepts/glossary/', 'concepts/glossary.html'];" in js
    assert "new URL(candidate, base)" in js
    # Site root comes from the header logo, which MkDocs resolves on every page.
    assert "'.md-header .md-logo'" in js
    # One fetch per browser session.
    assert "sessionStorage.getItem(CACHE_KEY)" in js
    assert "sessionStorage.setItem(CACHE_KEY" in js
    # Degrades silently when the site is opened without a server.
    assert "catch {" in js
    assert "response.ok" in js


def test_client_links_first_whole_word_occurrence_outside_unsafe_contexts() -> None:
    js = GLOSSARY_JS.read_text(encoding="utf-8")
    # Whole-word boundaries, so HPO never matches inside HPOA.
    assert "function isWordChar(char)" in js
    assert "text[index - 1]" in js
    assert "text[index + needle.length]" in js
    # Never inside links, code, headings, or generated nodes.
    for token in ("'a',", "'code',", "'pre',", "'h1',", ".headerlink", ".ng-gloss-tip"):
        assert token in js, token
    # Longest term first, then first unlinked occurrence per term.
    assert "b.term.length - a.term.length" in js
    assert "function wrapFirstOccurrence(root, entry)" in js
    assert "return true;" in js
    # No HTML string injection: nodes are built with DOM APIs.
    assert "innerHTML" not in js
    assert "insertAdjacentHTML" not in js


def test_client_exposes_accessible_descriptions_and_dismissible_tooltip() -> None:
    js = GLOSSARY_JS.read_text(encoding="utf-8")
    assert "link.setAttribute('aria-describedby', descriptionId)" in js
    assert "description.className = 'ng-visually-hidden'" in js
    # Tooltip is visual-only, positioned on focus/hover, and Escape dismisses.
    assert "tip.setAttribute('aria-hidden', 'true')" in js
    assert "document.addEventListener('focusin'" in js
    assert "document.addEventListener('keydown'" in js
    assert "event.key === 'Escape'" in js
    assert "window.addEventListener('scroll', hide, true)" in js
    # The glossary page gets the filter and A–Z list, not inline duplicates.
    assert "function initGlossaryPage()" in js
    assert "document.querySelector('[data-ng-glossary-index]')" in js
    assert "ng-page-home" in js  # the composed landing page is left alone
    # No external origins: definitions come from this site only.
    assert "http://" not in js
    assert "https://" not in js


def test_styles_use_tokens_and_only_compositor_transitions() -> None:
    css = GLOSSARY_CSS.read_text(encoding="utf-8")
    for selector in (
        ".ng-gloss",
        ".ng-gloss:hover",
        ".ng-gloss-tip",
        ".ng-gloss-tip.is-visible",
        ".ng-glossary-toolbar",
        ".ng-glossary-alpha a",
        ".ng-glossary-entry[hidden]",
    ):
        assert selector in css, selector
    assert "var(--ng-" in css
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", css)  # tokens, never raw hex
    transitions = re.findall(r"transition:\s*([^;]+);", css)
    assert transitions
    for declaration in transitions:
        for part in declaration.split(","):
            # "none" is the reduced-motion kill switch; anything else must be
            # a compositor-only property.
            assert part.strip().split()[0] in {"opacity", "transform", "none"}, part
    assert "@media (prefers-reduced-motion: reduce)" in css
    assert "pointer-events: none;" in css  # the tooltip never traps the pointer
