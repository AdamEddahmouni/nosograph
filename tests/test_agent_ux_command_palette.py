"""Static contracts for the dashboard command palette and its documentation.

The behavior (focus trap, fuzzy ranking, disease switching) is covered by
``test_agent_ux_command_palette_browser.py``; these checks guard the committed
markup, ARIA wiring, styling hooks, and docs navigation without a browser.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "src" / "med_research" / "web" / "static"
INDEX = STATIC / "index.html"
DASHBOARD_JS = STATIC / "js" / "dashboard.js"
DASHBOARD_CSS = STATIC / "css" / "dashboard.css"
DOCS_PAGE = ROOT / "docs" / "using" / "keyboard-shortcuts.md"
MKDOCS = ROOT / "mkdocs.yml"


def test_palette_markup_is_a_labelled_modal_combobox() -> None:
    html = INDEX.read_text(encoding="utf-8")
    # Trigger advertises the dialog it opens and the chord that opens it.
    assert 'id="command-trigger"' in html
    assert 'aria-haspopup="dialog"' in html
    assert 'aria-controls="command-palette"' in html
    assert 'aria-keyshortcuts="Control+K Meta+K"' in html
    # Dialog is labelled and modal.
    assert 'id="command-palette"' in html
    assert 'role="dialog"' in html
    assert 'aria-modal="true"' in html
    assert 'aria-labelledby="command-palette-title"' in html
    assert 'aria-describedby="command-palette-help"' in html
    # Combobox pattern: input owns the listbox and its active option.
    assert 'id="command-input"' in html
    assert 'role="combobox"' in html
    assert 'aria-autocomplete="list"' in html
    assert 'aria-controls="command-list"' in html
    assert 'id="command-list"' in html
    assert 'role="listbox"' in html
    assert 'role="status"' in html  # empty state is announced
    # The keyboard reference in the footer matches the implemented keys.
    for key in ("↑", "↓", "Enter", "Esc"):
        assert f"<kbd>{key}</kbd>" in html, key


def test_palette_js_owns_focus_aria_and_the_shortcut() -> None:
    js = DASHBOARD_JS.read_text(encoding="utf-8")
    assert "function initCommandPalette()" in js
    assert "initCommandPalette();" in js  # wired into DOMContentLoaded
    # Ctrl/Cmd+K, guarded against repeats and already-handled events.
    assert "event.ctrlKey || event.metaKey" in js
    assert "event.key.toLowerCase() === 'k'" in js
    assert "event.preventDefault();" in js
    # Combobox state is kept in sync with the rendered options.
    assert "aria-activedescendant" in js
    assert "commandOptionId(index)" in js
    assert "aria-selected" in js
    # Focus is trapped in the dialog and restored on close.
    assert "palette.addEventListener('keydown'" in js
    assert "commandPaletteState.lastFocused" in js
    assert "previous.focus();" in js
    # Background content is inert while the modal is open.
    assert "commandSetBackgroundInert(true)" in js
    assert "setAttribute('inert'" in js
    # Escape closes; Tab is trapped at the dialog level.
    assert "palette.addEventListener('keydown'" in js
    assert "event.key === 'Escape'" in js
    assert "event.key !== 'Tab'" in js
    assert "commandSetActive(commandPaletteState.activeIndex + 1)" in js
    # Recents persist per browser without being required.
    assert "nosograph-command-recent" in js
    assert "window.localStorage.setItem(COMMAND_RECENT_KEY" in js


def test_palette_commands_cover_nav_diseases_and_actions() -> None:
    js = DASHBOARD_JS.read_text(encoding="utf-8")
    # Sections and tools are read from the rendered nav, not duplicated.
    assert "document.querySelectorAll('#nav-menu .nav-link[data-nav]')" in js
    assert "document.querySelectorAll('#nav-menu .nav-links--tools a.nav-link')" in js
    # Disease quick-switch uses the same Tom Select control as the top bar.
    assert "diseaseSelectControl.setValue(disease.id)" in js
    for action in (
        "action:focus-disease",
        "action:toggle-nav",
        "action:refresh-corpus",
        "action:api-health",
        "action:api-docs",
    ):
        assert action in js, action
    # Fuzzy matching is subsequence-based with boundary bonuses.
    assert "function commandFuzzyScore(" in js
    assert "haystack.indexOf(needle)" in js
    assert "queryIndex === needle.length" in js


def test_palette_css_uses_tokens_and_compositor_transitions() -> None:
    css = DASHBOARD_CSS.read_text(encoding="utf-8")
    for selector in (
        ".nav-command-trigger",
        ".command-palette-backdrop",
        ".command-palette-dialog",
        ".command-palette-input",
        '.command-option[aria-selected="true"]',
        ".command-option-label mark",
        ".command-palette-help kbd",
    ):
        assert selector in css, selector
    # Layout-property transitions are forbidden dashboard-wide; the palette
    # itself must only animate transform/opacity.
    palette_css = css[css.index(".command-palette-dialog") : css.index("/* ── Layout container")]
    transitions = re.findall(r"transition\s*:\s*([^;]+);", palette_css)
    assert transitions
    for declaration in transitions:
        for part in declaration.split(","):
            first = part.strip().split()[0]
            assert first in {"transform", "opacity"}, first
    # The mobile trigger drops its label but keeps the chord hint.
    assert ".nav-command-trigger" in css
    assert "min-height: var(--ng-dash-tap);" in css


def test_keyboard_reference_is_documented_and_navigable() -> None:
    docs = DOCS_PAGE.read_text(encoding="utf-8")
    assert "Ctrl+K" in docs or "Ctrl" in docs
    assert "⌘" in docs
    assert "Command palette" in docs
    assert "aria-current" in docs
    assert "prefers-reduced-motion" in docs
    mkdocs = MKDOCS.read_text(encoding="utf-8")
    assert "Keyboard shortcuts: using/keyboard-shortcuts.md" in mkdocs
    web = (ROOT / "docs" / "using" / "web.md").read_text(encoding="utf-8")
    assert "keyboard-shortcuts.md" in web
