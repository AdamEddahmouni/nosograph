"""Static contracts for shareable dashboard views.

The behavior (restoring a shared URL, copying the current view, Back/Forward)
is covered by ``test_agent_frontend_share_links_browser.py``. These checks
guard the committed markup and the URL-state module without a browser.
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "src" / "med_research" / "web" / "static"
INDEX = STATIC / "index.html"
DASHBOARD_JS = STATIC / "js" / "dashboard.js"


def test_share_control_is_a_nav_tool() -> None:
    html = INDEX.read_text(encoding="utf-8")
    assert 'id="share-view-trigger"' in html
    assert 'data-action="share-view"' in html
    assert 'aria-label="Copy a link to this view"' in html
    # Reuses the command-trigger styling and sits in the tools row next to it.
    assert 'class="nav-command-trigger nav-share-trigger"' in html
    tools = html.index("nav-links--tools")
    share = html.index('id="share-view-trigger"')
    command = html.index('id="command-trigger"')
    assert tools < share < command


def test_share_state_module_reads_and_writes_the_url() -> None:
    js = DASHBOARD_JS.read_text(encoding="utf-8")
    for function in (
        "function shareHashQuery()",
        "function shareSectionId()",
        "function readShareState()",
        "function writeShareState(",
        "function applyShareStateFromUrl()",
        "function currentShareSnapshot()",
        "function buildShareableUrl()",
        "async function copyShareableViewLink()",
        "function initShareableViewState()",
    ):
        assert function in js, function
    # Writes are real history operations, reads accept both URL shapes.
    assert "window.history.pushState({ nosographView: true }" in js
    assert "window.history.replaceState({ nosographView: true }" in js
    assert "new URLSearchParams(hash.slice(index + 1))" in js
    assert ".split('?')[0] || 'evidence-workspace'" in js
    # Back/Forward re-applies the URL instead of only moving the page.
    assert "window.addEventListener('popstate'" in js


def test_share_state_covers_research_context_and_legacy_links() -> None:
    js = DASHBOARD_JS.read_text(encoding="utf-8")
    assert "disease: get('disease')" in js
    assert "claimId: get('claim_id')" in js
    assert "direction: get('evidence_direction')" in js
    assert "species: get('evidence_species')" in js
    assert "sort: get('evidence_sort')" in js
    assert "curie: get('curie')" in js
    # Legacy ?left=&right= links still prefill the comparison.
    assert "[get('left'), get('right')].filter(Boolean)" in js
    assert "openConditionComparison(left || '', right || '')" in js
    # The snapshot captures in-memory state before copying.
    assert "claim_id: activeEvidenceClaimId || null" in js
    assert "curie: activeConditionCurie || null" in js
    assert "compare: selectedComparisonConditions().join(',') || null" in js
    assert "disease: getActiveDisease() || null" in js


def test_share_action_is_wired_in_the_nav_and_palette() -> None:
    js = DASHBOARD_JS.read_text(encoding="utf-8")
    assert "case 'share-view': void copyShareableViewLink(); break;" in js
    assert "id: 'action:share-view'" in js
    assert "run: () => { void copyShareableViewLink(); }" in js
    # Clipboard write with an execCommand fallback for non-secure contexts.
    assert "navigator.clipboard.writeText" in js
    assert "document.execCommand('copy')" in js
    assert "View link copied" in js


def test_share_links_do_not_rewrite_history_at_boot() -> None:
    js = DASHBOARD_JS.read_text(encoding="utf-8")
    # Deep-link application is guarded so loading a shared URL adds no entries.
    assert "shareStateApplying = true;" in js
    assert "if (shareStateApplying) return;" in js
