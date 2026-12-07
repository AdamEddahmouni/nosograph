"""Browser tests for the docs glossary enhancement.

The committed docs site is built once per module and served statically, then
exercised without network access. These tests pin the behavior the static
contracts cannot see:

- concept pages get inline definitions for the first occurrence of each term,
  never inside headings, code, or existing links;
- every generated link resolves to a real glossary anchor;
- the definition tooltip follows keyboard focus and is dismissed by Escape;
- the glossary page's live filter and A–Z list work, and the page remains a
  complete plain list when JavaScript is disabled.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

playwright = pytest.importorskip("playwright.sync_api")
pytest.importorskip("mkdocs")

Browser = playwright.Browser
Page = playwright.Page

PROJECT_ROOT = Path(__file__).parents[1]

pytestmark = [pytest.mark.slow, pytest.mark.browser]

GLOSSARY_PATH = "/concepts/glossary/"


@pytest.fixture(scope="module")
def docs_server() -> str:
    """Build the MkDocs site once and serve it statically for the module."""
    with tempfile.TemporaryDirectory(prefix="ng-glossary-") as work:
        site_dir = Path(work) / "site"
        subprocess.run(
            [
                sys.executable,
                "-m",
                "mkdocs",
                "build",
                "--clean",
                "--site-dir",
                str(site_dir),
            ],
            cwd=PROJECT_ROOT,
            check=True,
            capture_output=True,
            text=True,
        )

        class _QuietHandler(SimpleHTTPRequestHandler):
            """No request logging or broken-pipe tracebacks during browser runs."""

            def log_message(self, *args, **kwargs):
                pass

            def handle_error(self, request, client_address):
                pass

        def _handler(*args, **kwargs):
            return _QuietHandler(*args, directory=str(site_dir), **kwargs)

        server = ThreadingHTTPServer(("127.0.0.1", 0), _handler)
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


def _open_evidence_page(page: Page, docs_server: str) -> None:
    page.goto(f"{docs_server}/concepts/evidence/", wait_until="domcontentloaded")
    page.wait_for_selector(".md-content .ng-gloss")


def test_concept_page_links_each_term_once_outside_unsafe_contexts(
    page: Page, docs_server: str
) -> None:
    _open_evidence_page(page, docs_server)
    links = page.locator(".md-content .ng-gloss")
    assert links.count() >= 5
    texts = links.evaluate_all("els => els.map(el => el.textContent.trim().toLowerCase())")
    for expected in ("evidence", "claim", "provenance"):
        assert expected in texts, (expected, texts)
    hrefs = links.evaluate_all("els => els.map(el => el.getAttribute('href'))")
    assert all("concepts/glossary" in href and "#term-" in href for href in hrefs), hrefs
    slugs = [href.split("#", 1)[1] for href in hrefs]
    assert len(slugs) == len(set(slugs)), "a term was linked twice on one page"
    # Links are whole terms in running text, never nested in other anchors or
    # injected into headings, code, or preformatted blocks.
    unsafe = links.evaluate_all(
        """els => els.filter(el => el.closest('h1,h2,h3,h4,h5,h6,code,pre')
            || (el.parentElement && el.parentElement.closest('a'))).length"""
    )
    assert unsafe == 0
    # Each link has an accessible description held outside the reading flow.
    described = links.evaluate_all(
        "els => els.filter(el => document.getElementById(el.getAttribute('aria-describedby'))).length"
    )
    assert described == links.count()


def test_generated_link_resolves_to_a_real_glossary_anchor(page: Page, docs_server: str) -> None:
    _open_evidence_page(page, docs_server)
    href = page.locator(".md-content .ng-gloss").first.get_attribute("href")
    assert href
    fragment = href.split("#", 1)[1]
    page.goto(href, wait_until="domcontentloaded")
    assert page.locator(f"#{fragment}").count() == 1
    # Definitions on the glossary page are not themselves linkified.
    assert page.locator(".md-content .ng-gloss").count() == 0


def test_tooltip_follows_focus_and_escape_dismisses_it(page: Page, docs_server: str) -> None:
    _open_evidence_page(page, docs_server)
    link = page.locator(".md-content .ng-gloss").first
    tip = page.locator(".ng-gloss-tip")
    assert tip.get_attribute("aria-hidden") == "true"
    # glossary.css is actually applied, not merely linked.
    assert tip.evaluate("el => getComputedStyle(el).position") == "fixed"
    link.focus()
    assert tip.evaluate("el => el.classList.contains('is-visible')")
    assert tip.inner_text().strip()
    page.keyboard.press("Escape")
    assert not tip.evaluate("el => el.classList.contains('is-visible')")


def test_glossary_page_filter_and_az_list(page: Page, docs_server: str) -> None:
    page.goto(f"{docs_server}{GLOSSARY_PATH}", wait_until="domcontentloaded")
    page.wait_for_selector("[data-ng-glossary-toolbar]:not([hidden])")
    assert (
        page.locator("[data-ng-glossary-toolbar]").evaluate("el => getComputedStyle(el).display")
        == "grid"
    )
    entries = page.locator(".ng-glossary-entry")
    total = entries.count()
    assert total >= 30
    assert page.locator("[data-ng-glossary-count]").inner_text() == f"{total} terms"

    # Matches definitions too, and announces the visible count.
    page.fill("[data-ng-glossary-filter]", "GA4GH")
    visible = page.locator(".ng-glossary-entry:not([hidden])")
    assert visible.count() == 1
    assert "Showing 1 of" in page.locator("[data-ng-glossary-count]").inner_text()

    page.fill("[data-ng-glossary-filter]", "provenance")
    assert 1 <= page.locator(".ng-glossary-entry:not([hidden])").count() < total

    page.fill("[data-ng-glossary-filter]", "no-such-term-anywhere")
    assert page.locator(".ng-glossary-entry:not([hidden])").count() == 0

    # A–Z entries exist and clear a narrow filter before jumping.
    alpha = page.locator("[data-ng-glossary-alpha] a")
    assert alpha.count() >= 10
    alpha.first.click()
    assert page.locator(".ng-glossary-entry:not([hidden])").count() == total

    page.fill("[data-ng-glossary-filter]", "")
    assert page.locator(".ng-glossary-entry:not([hidden])").count() == total


def test_glossary_page_is_complete_without_javascript(browser: Browser, docs_server: str) -> None:
    context = browser.new_context(java_script_enabled=False)
    page = context.new_page()
    try:
        page.goto(f"{docs_server}{GLOSSARY_PATH}", wait_until="domcontentloaded")
        assert page.locator("h2[id^='term-']").count() >= 30
        # Toolbar is progressive enhancement only.
        assert page.locator("[data-ng-glossary-toolbar]").is_hidden()
        assert page.locator("#term-evidence ~ p").count() >= 1
    finally:
        context.close()
