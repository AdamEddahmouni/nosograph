"""Browser contracts for the dashboard command palette.

Serves the committed static assets (no Redis, Celery, or live API) and drives
the real :file:`dashboard.js` implementation with Chromium: the Ctrl/⌘+K
shortcut, combobox ARIA state, keyboard navigation, fuzzy matching, disease
quick-switch, recents, and focus restoration.
"""

from __future__ import annotations

import json
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import pytest

playwright = pytest.importorskip("playwright.sync_api")

Browser = playwright.Browser
Page = playwright.Page
expect = playwright.expect

PROJECT_ROOT = Path(__file__).parents[1]
STATIC_DIR = PROJECT_ROOT / "src" / "med_research" / "web" / "static"

pytestmark = [pytest.mark.slow, pytest.mark.browser]

DISEASE_PAYLOAD = {
    "count": 2,
    "diseases": [
        {
            "id": "sle",
            "name": "Systemic Lupus Erythematosus",
            "genes": 45,
            "curation_tier": "ci_validated",
            "tier_label": "CI-validated core module",
        },
        {
            "id": "ra",
            "name": "Rheumatoid Arthritis",
            "genes": 30,
            "curation_tier": "L2",
            "tier_label": "Structured curation",
        },
    ],
}


class _StaticHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(STATIC_DIR), **kwargs)

    def translate_path(self, path):
        parsed_path = urlsplit(path).path
        if parsed_path.startswith("/lib/"):
            return str(PROJECT_ROOT / parsed_path.lstrip("/"))
        return super().translate_path(path)

    def log_message(self, _format, *_args):
        return


@pytest.fixture(scope="session")
def static_server() -> str:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _StaticHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()


@pytest.fixture
def page(browser: Browser) -> Page:
    context = browser.new_context()
    page = context.new_page()
    try:
        yield page
    finally:
        context.close()


def _open_palette(page: Page) -> None:
    page.keyboard.press("Control+k")
    expect(page.locator("#command-palette")).to_have_attribute("data-open", "true")
    expect(page.locator("#command-input")).to_be_focused()


def test_ctrl_k_opens_accessible_dialog_and_escape_restores_focus(
    page: Page, static_server: str
) -> None:
    page.goto(f"{static_server}/index.html", wait_until="domcontentloaded")
    trigger = page.locator("#command-trigger")
    trigger.focus()

    _open_palette(page)
    search = page.locator("#command-input")
    expect(search).to_have_attribute("role", "combobox")
    expect(search).to_have_attribute("aria-expanded", "true")
    expect(search).to_have_attribute("aria-controls", "command-list")

    options = page.locator('#command-list [role="option"]')
    assert options.count() > 0
    assert search.get_attribute("aria-activedescendant") == options.first.get_attribute("id")
    assert page.locator('#command-list [role="option"][aria-selected="true"]').count() == 1

    # Tab cycles inside the dialog instead of escaping to the inert page.
    page.keyboard.press("Tab")
    expect(page.locator("#command-close")).to_be_focused()
    page.keyboard.press("Tab")
    expect(search).to_be_focused()

    page.keyboard.press("Escape")
    expect(page.locator("#command-palette")).to_have_attribute("data-open", "false")
    expect(search).to_have_attribute("aria-expanded", "false")
    expect(trigger).to_be_focused()


def test_arrow_keys_move_selection_and_wrap(page: Page, static_server: str) -> None:
    page.goto(f"{static_server}/index.html", wait_until="domcontentloaded")
    _open_palette(page)
    search = page.locator("#command-input")
    first = search.get_attribute("aria-activedescendant")
    page.keyboard.press("ArrowDown")
    second = search.get_attribute("aria-activedescendant")
    assert second and second != first
    page.keyboard.press("ArrowUp")
    assert search.get_attribute("aria-activedescendant") == first
    # Up from the first result wraps to the last.
    page.keyboard.press("ArrowUp")
    last = page.locator('#command-list [role="option"]').last.get_attribute("id")
    assert search.get_attribute("aria-activedescendant") == last


def test_fuzzy_query_runs_a_section_command(page: Page, static_server: str) -> None:
    page.goto(f"{static_server}/index.html", wait_until="domcontentloaded")
    _open_palette(page)
    page.keyboard.type("cond comp")
    first_label = page.locator('#command-list [role="option"]').first.locator(
        ".command-option-label"
    )
    assert "Compare" in first_label.inner_text()
    page.keyboard.press("Enter")
    page.wait_for_function("() => window.location.hash === '#condition-comparison'")
    expect(page.locator("#command-palette")).to_have_attribute("data-open", "false")


def test_unmatched_query_shows_announced_empty_state(page: Page, static_server: str) -> None:
    page.goto(f"{static_server}/index.html", wait_until="domcontentloaded")
    _open_palette(page)
    page.keyboard.type("zzzzzz")
    expect(page.locator("#command-empty")).to_be_visible()
    expect(page.locator("#command-empty")).to_have_attribute("role", "status")
    assert page.locator('#command-list [role="option"]').count() == 0
    assert page.locator("#command-input").get_attribute("aria-activedescendant") is None


def test_disease_command_switches_the_active_disease(page: Page, static_server: str) -> None:
    page.route(
        "**/api/system/diseases*",
        lambda route: route.fulfill(
            status=200, content_type="application/json", body=json.dumps(DISEASE_PAYLOAD)
        ),
    )
    page.goto(f"{static_server}/index.html", wait_until="domcontentloaded")
    page.wait_for_function(
        "() => document.querySelector('#disease-selector').tomselect"
        " && Object.keys(document.querySelector('#disease-selector').tomselect.options).length === 2"
    )
    _open_palette(page)
    page.keyboard.type("rheumatoid")
    page.keyboard.press("Enter")
    page.wait_for_function("() => window.localStorage.getItem('active-disease') === 'ra'")
    assert page.evaluate("() => document.querySelector('#disease-selector').value") == "ra"


def test_recent_commands_are_remembered(page: Page, static_server: str) -> None:
    page.goto(f"{static_server}/index.html", wait_until="domcontentloaded")
    _open_palette(page)
    page.keyboard.type("compare")
    page.keyboard.press("Enter")
    page.wait_for_function("() => window.location.hash === '#condition-comparison'")

    _open_palette(page)
    expect(page.locator(".command-group-label").first).to_have_text("Recent")
    expect(page.locator('#command-list [role="option"]').first).to_contain_text("Compare")


def test_backdrop_click_closes_the_palette(page: Page, static_server: str) -> None:
    page.goto(f"{static_server}/index.html", wait_until="domcontentloaded")
    page.locator("#command-trigger").click()
    expect(page.locator("#command-palette")).to_have_attribute("data-open", "true")
    page.mouse.click(6, 6)
    expect(page.locator("#command-palette")).to_have_attribute("data-open", "false")


def test_plain_letter_does_not_open_the_palette(page: Page, static_server: str) -> None:
    """Only the modifier chord opens it, so typing in fields is never hijacked."""
    page.goto(f"{static_server}/index.html", wait_until="domcontentloaded")
    page.keyboard.press("k")
    expect(page.locator("#command-palette")).to_have_attribute("data-open", "false")


def test_mobile_trigger_stays_reachable(page: Page, static_server: str) -> None:
    page.set_viewport_size({"width": 375, "height": 812})
    page.goto(f"{static_server}/index.html", wait_until="domcontentloaded")
    # The trigger lives in the second nav row, which is a disclosure on phones.
    page.locator("#nav-toggle").click()
    expect(page.locator("#nav-menu")).to_be_visible()
    trigger = page.locator("#command-trigger")
    expect(trigger).to_be_visible()
    trigger.click()
    expect(page.locator("#command-palette")).to_have_attribute("data-open", "true")
    expect(page.locator("#command-input")).to_be_focused()
