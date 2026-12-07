"""Browser contracts for shareable dashboard views.

Serves the committed static assets (no Redis, Celery, or live API) and drives
the real :file:`dashboard.js` implementation with Chromium: shared-link
restoration for disease, claim filters, conditions and comparisons, URL writes
on interaction, Back/Forward restoration, the legacy ``?left=&right=`` shape,
and the copy-view control.
"""

from __future__ import annotations

import json
import re
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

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

CONDITION_CURIE = "MONDO:0005148"
CONDITION_SUMMARY = {
    "curie": CONDITION_CURIE,
    "label": "Type 2 diabetes",
    "definition": "A metabolic condition used by the share-link tests.",
    "synonyms": ["T2D"],
    "mappings": [],
    "snapshots": [],
    "readiness": {"ontology_present": True, "legacy_curated": False},
    "disclaimer": {"text": "For research use only."},
}

CLIPBOARD_STUB = """
Object.defineProperty(navigator, 'clipboard', {
  configurable: true,
  value: { writeText: async (text) => { window.__copiedView = text; } },
});
"""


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


class _StaticServer(ThreadingHTTPServer):
    # Chromium keeps HTTP connections alive; joining handler threads on close
    # would stall teardown until those sockets time out.
    daemon_threads = True
    block_on_close = False


@pytest.fixture(scope="session")
def static_server() -> str:
    server = _StaticServer(("127.0.0.1", 0), _StaticHandler)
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
    # The dashboard loads two CDN scripts; blocking them keeps DOMContentLoaded
    # fast and deterministic in this offline test server.
    page.route("https://cdnjs.cloudflare.com/**", lambda route: route.abort())
    try:
        yield page
    finally:
        context.close()


def _wait_for_boot(page: Page) -> None:
    page.wait_for_function("() => document.body.dataset.booted === 'true'")


def _json(route, payload, status: int = 200) -> None:
    route.fulfill(status=status, content_type="application/json", body=json.dumps(payload))


def _mock_diseases(page: Page) -> None:
    page.route(
        "**/api/system/diseases*",
        lambda route: _json(route, DISEASE_PAYLOAD),
    )


def _wait_for_disease_options(page: Page) -> None:
    page.wait_for_function(
        "() => document.querySelector('#disease-selector').tomselect"
        " && Object.keys(document.querySelector('#disease-selector').tomselect.options).length === 2"
    )


def _claim_detail(claim_id: str) -> dict:
    return {
        "claim_id": claim_id,
        "subject_curie": CONDITION_CURIE,
        "subject_label": "Type 2 diabetes",
        "object_curie": "HP:0000001",
        "object_label": "Phenotype",
        "predicate": "HAS_PHENOTYPE",
        "evidence_summary": "SUPPORTS",
        "supporting_count": 1,
        "contradictory_count": 0,
        "inconclusive_count": 0,
        "source_count": 1,
        "provenance": [],
        "disclaimer": {"text": "For research use only."},
    }


def _evidence_page(claim_id: str) -> dict:
    return {
        "items": [
            {
                "id": f"E-{claim_id}",
                "summary": "SUPPORTS",
                "direction": "supports",
                "evidence_type": "literature",
                "publication_date": "2024-01-01",
                "population": "human",
                "source_name": "PubMed",
                "quality": {"species_context": "human", "study_design": "cohort"},
                "provenance": [
                    {"stage": "ingestion", "resource_name": "pubmed", "snapshot_version": "v1"}
                ],
            }
        ],
        "total": 1,
        "limit": 100,
        "offset": 0,
    }


def _mock_claims(page: Page) -> None:
    def handle(route):
        url = route.request.url
        match = re.search(r"/api/v1/claims/([^/?#]+)", url)
        claim_id = unquote(match.group(1)) if match else "unknown"
        if "/evidence" in url:
            _json(route, _evidence_page(claim_id))
        elif "/related" in url:
            _json(route, [])
        else:
            _json(route, _claim_detail(claim_id))

    page.route("**/api/v1/claims/**", handle)


def _mock_conditions(page: Page) -> None:
    def handle(route):
        url = route.request.url
        if "/search" in url:
            _json(route, {"items": [{"curie": CONDITION_CURIE, "label": "Type 2 diabetes"}]})
        elif "/hierarchy" in url:
            _json(route, {"nodes": []})
        elif "/claims" in url:
            _json(route, {"items": []})
        else:
            _json(route, CONDITION_SUMMARY)

    page.route("**/api/v1/conditions/**", handle)


def test_shared_link_restores_the_active_disease(page: Page, static_server: str) -> None:
    _mock_diseases(page)
    page.goto(f"{static_server}/index.html?disease=ra#condition-explorer")
    _wait_for_disease_options(page)
    _wait_for_boot(page)

    page.wait_for_function(
        "() => document.querySelector('#disease-selector').tomselect.getValue() === 'ra'"
    )
    expect(page.locator("#hero-disease-name")).to_have_text("Rheumatoid Arthritis")
    assert page.evaluate("() => window.localStorage.getItem('active-disease')") == "ra"


def test_disease_change_writes_the_url(page: Page, static_server: str) -> None:
    _mock_diseases(page)
    page.goto(f"{static_server}/index.html")
    _wait_for_disease_options(page)
    _wait_for_boot(page)

    page.evaluate("() => document.querySelector('#disease-selector').tomselect.setValue('ra')")
    page.wait_for_function("() => new URLSearchParams(location.search).get('disease') === 'ra'")


def test_back_restores_the_previous_disease(page: Page, static_server: str) -> None:
    _mock_diseases(page)
    page.goto(f"{static_server}/index.html")
    _wait_for_disease_options(page)
    _wait_for_boot(page)
    assert (
        page.evaluate("() => document.querySelector('#disease-selector').tomselect.getValue()")
        == "sle"
    )

    page.evaluate("() => document.querySelector('#disease-selector').tomselect.setValue('ra')")
    page.wait_for_function("() => new URLSearchParams(location.search).get('disease') === 'ra'")
    page.wait_for_function("() => dashboardRefreshing === false")

    page.go_back()
    page.wait_for_function(
        "() => document.querySelector('#disease-selector').tomselect.getValue() === 'sle'"
    )
    # Let the popstate refresh settle before the context is torn down.
    page.wait_for_function("() => dashboardRefreshing === false")


def test_evidence_deep_link_restores_claim_and_filters(page: Page, static_server: str) -> None:
    _mock_claims(page)
    evidence_requests: list[str] = []
    page.on(
        "request",
        lambda request: (
            evidence_requests.append(request.url)
            if "/api/v1/claims/C1/evidence" in request.url
            else None
        ),
    )
    page.goto(
        f"{static_server}/index.html?claim_id=C1&evidence_direction=supporting"
        "&evidence_species=human&evidence_sort=oldest#evidence-explorer"
    )
    _wait_for_boot(page)

    expect(page.locator("#evidence-claim-input")).to_have_value("C1")
    expect(page.locator("#evidence-filter-direction")).to_have_value("supporting")
    expect(page.locator("#evidence-filter-species")).to_have_value("human")
    expect(page.locator("#evidence-filter-sort")).to_have_value("oldest")
    expect(page.locator(".evidence-card")).to_have_count(1)
    assert any(
        "direction=supporting" in url and "species_context=human" in url and "sort=oldest" in url
        for url in evidence_requests
    ), evidence_requests


def test_evidence_filter_change_writes_the_url(page: Page, static_server: str) -> None:
    _mock_claims(page)
    page.goto(f"{static_server}/index.html?claim_id=C1#evidence-explorer")
    _wait_for_boot(page)
    expect(page.locator(".evidence-card")).to_have_count(1)

    page.select_option("#evidence-filter-direction", "contradictory")
    page.wait_for_function(
        "() => new URLSearchParams(location.search).get('evidence_direction') === 'contradictory'"
    )


def test_palette_share_action_copies_the_link(page: Page, static_server: str) -> None:
    page.add_init_script(CLIPBOARD_STUB)
    page.goto(f"{static_server}/index.html")
    _wait_for_boot(page)

    page.keyboard.press("Control+k")
    page.keyboard.type("copy link")
    page.keyboard.press("Enter")
    page.wait_for_function("() => Boolean(window.__copiedView)")


def test_hash_embedded_condition_link_opens_the_condition(page: Page, static_server: str) -> None:
    _mock_conditions(page)
    page.goto(f"{static_server}/index.html#condition-explorer?curie=MONDO%3A0005148")
    _wait_for_boot(page)

    expect(page.locator("#condition-explorer-detail h3")).to_have_text("Type 2 diabetes")
    expect(page.locator('.nav-link[data-nav="condition-explorer"]')).to_have_attribute(
        "aria-current", "true"
    )
    # The hash only names the section; its query is canonicalized into search.
    assert page.evaluate("() => location.hash") == "#condition-explorer"
    assert (
        page.evaluate("() => new URLSearchParams(location.search).get('curie')") == CONDITION_CURIE
    )


def test_condition_selection_writes_the_curie(page: Page, static_server: str) -> None:
    _mock_conditions(page)
    page.goto(f"{static_server}/index.html#condition-explorer")
    _wait_for_boot(page)

    page.locator("#condition-search-input").fill("diabetes")
    expect(page.locator(".condition-result-item")).to_have_count(1)
    page.locator(".condition-result-item").click()

    expect(page.locator("#condition-explorer-detail h3")).to_have_text("Type 2 diabetes")
    page.wait_for_function(
        "() => new URLSearchParams(location.search).get('curie') === 'MONDO:0005148'"
    )


def test_compare_state_round_trips_through_the_url(page: Page, static_server: str) -> None:
    page.goto(
        f"{static_server}/index.html?compare=MONDO:0000001,MONDO:0000002#condition-comparison"
    )
    page.wait_for_function(
        "() => { const el = document.querySelector('#comparison-condition-curies');"
        " return el && el.tomselect && el.tomselect.getValue().length === 2; }"
    )
    expect(page.locator("#comparison-selection-status")).to_have_text("2 of 5 conditions selected.")

    page.evaluate(
        """() => {
            const control = document.querySelector('#comparison-condition-curies').tomselect;
            control.addOption({ curie: 'MONDO:0000003', label: 'Third condition' });
            control.addItem('MONDO:0000003');
        }"""
    )
    page.wait_for_function(
        "() => new URLSearchParams(location.search).get('compare')"
        " === 'MONDO:0000001,MONDO:0000002,MONDO:0000003'"
    )


def test_legacy_left_right_link_still_opens_compare(page: Page, static_server: str) -> None:
    page.goto(f"{static_server}/index.html?left=MONDO:0000001&right=MONDO:0000002")
    page.wait_for_function("() => location.hash === '#condition-comparison'")
    page.wait_for_function(
        "() => { const el = document.querySelector('#comparison-condition-curies');"
        " return el && el.tomselect && el.tomselect.getValue().length === 2; }"
    )


def test_back_forward_restores_the_previous_claim(page: Page, static_server: str) -> None:
    _mock_claims(page)
    page.goto(f"{static_server}/index.html#evidence-explorer")
    _wait_for_boot(page)

    input_box = page.locator("#evidence-claim-input")
    input_box.fill("C1")
    page.locator("#evidence-explorer-load-btn").click()
    expect(page.locator(".evidence-claim-meta")).to_contain_text("claim C1")
    assert page.evaluate("() => new URLSearchParams(location.search).get('claim_id')") == "C1"

    input_box.fill("C2")
    page.locator("#evidence-explorer-load-btn").click()
    expect(page.locator(".evidence-claim-meta")).to_contain_text("claim C2")

    page.go_back()
    expect(page.locator("#evidence-claim-input")).to_have_value("C1")
    expect(page.locator(".evidence-claim-meta")).to_contain_text("claim C1")

    page.go_back()
    expect(page.locator("#evidence-claim-input")).to_have_value("")

    page.go_forward()
    expect(page.locator("#evidence-claim-input")).to_have_value("C1")


def test_share_control_copies_the_current_view(page: Page, static_server: str) -> None:
    page.add_init_script(CLIPBOARD_STUB)
    _mock_diseases(page)
    page.goto(f"{static_server}/index.html?disease=ra#condition-explorer")
    _wait_for_disease_options(page)
    _wait_for_boot(page)

    page.locator("#share-view-trigger").click()
    page.wait_for_function("() => Boolean(window.__copiedView)")
    copied = page.evaluate("() => window.__copiedView")
    assert copied == page.url
    assert "disease=ra" in copied
    assert copied.endswith("#condition-explorer")
    expect(page.locator(".toast").last).to_contain_text("View link copied")
