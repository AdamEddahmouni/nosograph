"""Public metadata consistency."""

from __future__ import annotations

import importlib.util
import re
import subprocess
import sys
import tomllib
from datetime import date, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CURRENT_VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"][
    "version"
]


def _status_value(field: str) -> str:
    """Live value from public-status.yaml, so overlays track the real counts."""
    text = (ROOT / "docs" / "generated" / "public-status.yaml").read_text(encoding="utf-8")
    match = re.search(rf"^\s*{field}:\s*(\d+)\s*$", text, re.MULTILINE)
    assert match, f"{field} missing from public-status.yaml"
    return match.group(1)


def _load_checker():
    spec = importlib.util.spec_from_file_location(
        "check_public_metadata", ROOT / "scripts" / "check_public_metadata.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _load_brand_generator():
    spec = importlib.util.spec_from_file_location(
        "generate_brand_assets", ROOT / "scripts" / "generate_brand_assets.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _assert_overlay_fails(
    monkeypatch: pytest.MonkeyPatch,
    relative: str,
    replacement: str,
    expected: str,
) -> None:
    checker = _load_checker()
    original_text = checker._text

    def overlay(path: str) -> str:
        return replacement if path == relative else original_text(path)

    monkeypatch.setattr(checker, "_text", overlay)
    with pytest.raises(SystemExit, match=expected):
        checker.main()


def test_public_metadata() -> None:
    subprocess.check_call(
        [sys.executable, str(ROOT / "scripts" / "check_public_metadata.py")],
        cwd=ROOT,
    )


def test_rejects_stale_citation_page_version(monkeypatch: pytest.MonkeyPatch) -> None:
    citation = (ROOT / "docs" / "project" / "citation.md").read_text(encoding="utf-8")
    _assert_overlay_fails(
        monkeypatch,
        "docs/project/citation.md",
        citation.replace(CURRENT_VERSION, "9.9.9"),
        r"docs/project/citation\.md version",
    )


def test_accepts_future_release_before_zenodo_version_doi(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    checker = _load_checker()
    original_text = checker._text
    concept_doi = "10.5281/zenodo.22055279"
    future_version = "9.8.7"

    def overlay(path: str) -> str:
        text = original_text(path)
        if path == "CITATION.cff":
            metadata, preferred = text.split("preferred-citation:", 1)
            metadata = metadata.replace(
                f"version: {CURRENT_VERSION}", f"version: {future_version}", 1
            )
            preferred = preferred.replace(
                f"  version: {CURRENT_VERSION}", f"  version: {future_version}"
            )
            preferred = re.sub(r"(?m)^  doi:.*$", f'  doi: "{concept_doi}"', preferred, count=1)
            return f"{metadata}preferred-citation:{preferred}"
        if path == "codemeta.json":
            evolved = text.replace(
                f'"version": "{CURRENT_VERSION}"', f'"version": "{future_version}"'
            )
            return re.sub(
                r'"identifier": "https://doi.org/10\.5281/zenodo\.\d+"',
                f'"identifier": "https://doi.org/{concept_doi}"',
                evolved,
                count=1,
            )
        evolved = text.replace(f"v{CURRENT_VERSION}", f"v{future_version}").replace(
            CURRENT_VERSION, future_version
        )
        if path in {"README.md", "docs/project/citation.md"}:
            evolved = re.sub(r"10\.5281/zenodo\.\d+", concept_doi, evolved)
        return evolved

    monkeypatch.setattr(checker, "_text", overlay)
    checker.main()


def test_rejects_stale_codemeta_description(monkeypatch: pytest.MonkeyPatch) -> None:
    codemeta = (ROOT / "codemeta.json").read_text(encoding="utf-8")
    _assert_overlay_fails(
        monkeypatch,
        "codemeta.json",
        codemeta.replace(
            "Open-source research software for connecting disease knowledge, evidence, "
            "and provenance across biomedical sources.",
            "Wrong description",
        ),
        r"codemeta\.json description",
    )


def test_rejects_stale_package_description(monkeypatch: pytest.MonkeyPatch) -> None:
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    _assert_overlay_fails(
        monkeypatch,
        "pyproject.toml",
        pyproject.replace(
            'description = "NosoGraph — Disease Intelligence. Connected. Open-source research software for connecting disease knowledge, evidence, and provenance across biomedical sources."',
            'description = "Wrong description"',
        ),
        "pyproject.toml description",
    )


def test_rejects_retired_positioning_on_current_surface(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    governance = (ROOT / "GOVERNANCE.md").read_text(encoding="utf-8")
    _assert_overlay_fails(
        monkeypatch,
        "GOVERNANCE.md",
        governance.replace(
            "Disease Intelligence. Connected.",
            "The Open Computational Map of Human Disease",
        ),
        "retired positioning",
    )


def test_rejects_lowercase_retired_positioning_variant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    faq = (ROOT / "docs" / "getting-started" / "faq.md").read_text(encoding="utf-8")
    _assert_overlay_fails(
        monkeypatch,
        "docs/getting-started/faq.md",
        faq.replace(
            "Disease Intelligence. Connected.",
            "An open computational map of human disease.",
        ),
        "retired positioning",
    )


def test_rejects_svg_social_metadata(monkeypatch: pytest.MonkeyPatch) -> None:
    template = (ROOT / "docs-theme" / "main.html").read_text(encoding="utf-8")
    _assert_overlay_fails(
        monkeypatch,
        "docs-theme/main.html",
        template.replace("social-preview.png", "social-preview.svg").replace(
            '<meta property="og:image:type" content="image/png">\n', ""
        ),
        "PNG social preview",
    )


def test_brand_assets_match_the_canonical_reference_system() -> None:
    assets = _load_brand_generator().build_assets()
    variation_names = {
        "symbol-mono-dark.svg",
        "symbol-reversed.svg",
        "logo-mono-dark.svg",
        "logo-reversed.svg",
    }
    assert variation_names <= assets.keys()
    assert variation_names <= set(_load_checker().REQUIRED_ASSETS)
    symbol = assets["symbol.svg"]
    dark_logo = assets["logo-dark.svg"]
    lockup = assets["tagline-lockup.svg"]

    assert len(re.findall(r"<circle\b", symbol)) == 7
    assert 'font-weight="400"' in dark_logo
    assert 'letter-spacing="6"' in dark_logo
    assert "DISEASE INTELLIGENCE." in dark_logo
    assert "CONNECTED." in dark_logo
    assert "<rect" not in lockup


def test_product_surfaces_use_the_canonical_nosograph_identity() -> None:
    dashboard = (ROOT / "src/med_research/web/static/index.html").read_text(encoding="utf-8")
    dashboard_css = (ROOT / "src/med_research/web/static/css/dashboard.css").read_text(
        encoding="utf-8"
    )
    dashboard_js = (ROOT / "src/med_research/web/static/js/dashboard.js").read_text(
        encoding="utf-8"
    )
    launcher = (ROOT / "index.html").read_text(encoding="utf-8")

    assert '<img class="nav-logo" src="/brand/symbol.svg"' in dashboard
    assert '<span class="nav-logo">🧬</span>' not in dashboard
    assert "fonts.googleapis.com" not in dashboard
    assert "⚡ API v" not in dashboard_js
    assert "🦠 ${info.label}" not in dashboard_js
    assert 'href="/css/tokens.css"' in dashboard
    app_tokens_css = (ROOT / "src/med_research/web/static/css/tokens.css").read_text(
        encoding="utf-8"
    )
    for color in ("#08142d", "#102246", "#19d2c7", "#2f86ff", "#7252f4"):
        assert color in app_tokens_css.lower()
    assert re.search(r"#[0-9a-f]{3,8}\b", dashboard_css, re.IGNORECASE) is None
    for token_ref in ("var(--ng-deep-navy)", "var(--ng-teal)", "var(--ng-violet)"):
        assert token_ref in dashboard_css
    for font in (
        "InterVariable.woff2",
        "JetBrainsMono-Variable.woff2",
        "Sora-Variable.ttf",
        "OFL-1.1.txt",
    ):
        assert (ROOT / "src/med_research/web/static/fonts" / font).is_file()
    assert "Disease Intelligence. Connected." in launcher
    assert "docs/assets/brand/symbol.svg" in launcher


def test_public_site_uses_canonical_brand_and_accessible_naming() -> None:
    homepage = (ROOT / "docs/index.md").read_text(encoding="utf-8")
    config = (ROOT / "mkdocs.yml").read_text(encoding="utf-8")
    header = (ROOT / "docs-theme/partials/header.html").read_text(encoding="utf-8")
    stylesheet = (ROOT / "docs/stylesheets/home.css").read_text(encoding="utf-8")

    assert 'class="ng-visually-hidden"' in homepage
    assert "assets/brand/mark.svg" in config
    assert "md-header__button md-logo ng-brand" in header
    assert 'aria-label="{{ config.site_name }}"' in header
    # Homepage full-bleed overrides are scoped by page context, not body:has().
    assert "html.ng-page-home .md-sidebar--primary" in stylesheet


def test_satellite_research_pages_use_public_brand_name() -> None:
    for name in (
        "agent.html",
        "lead_opt.html",
        "patient_matching.html",
        "pgx.html",
        "spatial.html",
    ):
        page = (ROOT / "src/med_research/web/static" / name).read_text(encoding="utf-8")
        assert "— med-research" not in page
        assert "med-research Dashboard" not in page
        assert "NosoGraph" in page


def test_media_kit_contains_reusable_approved_marketing_copy() -> None:
    launch_copy = (ROOT / "docs/project/launch-copy.md").read_text(encoding="utf-8")

    assert "Turning fragmented disease evidence into connected intelligence." in launch_copy
    assert "## Social bio" in launch_copy
    assert "## 50-word boilerplate" in launch_copy
    assert "## 150-word boilerplate" in launch_copy
    assert "## Calls to action" in launch_copy


def test_readme_is_a_balanced_repository_front_door() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")

    required = (
        "docs/assets/product/evidence-explorer.webp",
        "## What you can do",
        "## Choose your path",
        "## Quick start",
        "### For researchers",
        "### For developers and contributors",
        "Public alpha · research use only",
    )
    for marker in required:
        assert marker in readme

    assert "## At a glance" not in readme
    assert "## Researcher path" not in readme
    assert "## Developer path" not in readme
    assert readme.index("## What you can do") < readme.index("## Quick start")
    assert readme.index("## Choose your path") < readme.index("## Quick start")


def test_rejects_stale_readme_public_metric(monkeypatch: pytest.MonkeyPatch) -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    live = int(_status_value("discoverable_modules"))
    _assert_overlay_fails(
        monkeypatch,
        "README.md",
        readme.replace(
            f"| Discoverable modules | {live:,} |", f"| Discoverable modules | {live - 1:,} |"
        ),
        "README.md discoverable modules",
    )


def test_rejects_stale_readme_snapshot_date(monkeypatch: pytest.MonkeyPatch) -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    marker = re.search(r"repository snapshot (\d{4}-\d{2}-\d{2})", readme)
    assert marker, "README must state the repository snapshot date"
    stale = (date.fromisoformat(marker.group(1)) - timedelta(days=1)).isoformat()
    _assert_overlay_fails(
        monkeypatch,
        "README.md",
        readme.replace(marker.group(0), f"repository snapshot {stale}"),
        "README.md snapshot date",
    )


def test_live_metrics_skipped_when_package_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    checker = _load_checker()
    monkeypatch.setattr(checker, "_package_importable", lambda _name: False)
    checker.main()


def test_copy_drift_fails_when_package_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    checker = _load_checker()
    monkeypatch.setattr(checker, "_package_importable", lambda _name: False)
    original_text = checker._text
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    live = int(_status_value("discoverable_modules"))

    def overlay(path: str) -> str:
        if path == "README.md":
            return readme.replace(
                f"| Discoverable modules | {live:,} |",
                f"| Discoverable modules | {live - 1:,} |",
            )
        return original_text(path)

    monkeypatch.setattr(checker, "_text", overlay)
    with pytest.raises(SystemExit, match="README.md discoverable modules"):
        checker.main()


def test_live_metric_mismatch_fails_when_package_present(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    checker = _load_checker()
    assert checker._package_importable("med_research")
    original_text = checker._text

    def overlay(path: str) -> str:
        text = original_text(path)
        if path == "docs/generated/public-status.yaml":
            live = _status_value("discoverable_modules")
            return text.replace(f"discoverable_modules: {live}", "discoverable_modules: 1")
        return text

    monkeypatch.setattr(checker, "_text", overlay)
    with pytest.raises(SystemExit, match="discoverable_modules"):
        checker.main()


def test_rejects_stale_registry_metric(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    yaml_text = (ROOT / "docs" / "generated" / "public-status.yaml").read_text(encoding="utf-8")
    live = _status_value("registry_modules")
    stale = str(int(live) - 1)
    _assert_overlay_fails(
        monkeypatch,
        "docs/generated/public-status.yaml",
        yaml_text.replace(f"registry_modules: {live}", f"registry_modules: {stale}"),
        stale,
    )


def test_rejects_l2_sample_labeled_as_full_corpus(monkeypatch: pytest.MonkeyPatch) -> None:
    yaml_text = (ROOT / "docs" / "generated" / "public-status.yaml").read_text(encoding="utf-8")
    _assert_overlay_fails(
        monkeypatch,
        "docs/generated/public-status.yaml",
        yaml_text.replace("l2_strict_validated: sample", "l2_strict_validated: full-corpus"),
        "l2_strict_validated must remain metric_kind: sample",
    )


def test_rejects_pages_as_app_copy(monkeypatch: pytest.MonkeyPatch) -> None:
    overview = (ROOT / "docs" / "architecture" / "overview.md").read_text(encoding="utf-8")
    _assert_overlay_fails(
        monkeypatch,
        "docs/architecture/overview.md",
        overview + "\nGitHub Pages hosts the FastAPI dashboard.\n",
        "treats GitHub Pages as the app",
    )


def test_documentation_homepage_routes_both_audiences() -> None:
    homepage = (ROOT / "docs/index.md").read_text(encoding="utf-8")
    stylesheet = (ROOT / "docs/stylesheets/home.css").read_text(encoding="utf-8")

    for marker in (
        'class="ng-audience-routes"',
        'href="#researchers"',
        'href="#developers"',
        'id="researchers"',
        'id="developers"',
        'id="contribute"',
    ):
        assert marker in homepage
    assert ".ng-audience-routes" in stylesheet
    assert "Registered integrations" not in homepage
    assert "<strong>17</strong> registered integrations" not in homepage


def test_supporting_public_surfaces_route_new_contributors() -> None:
    contributing = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
    support = (ROOT / ".github" / "SUPPORT.md").read_text(encoding="utf-8")
    pull_request = (ROOT / ".github" / "pull_request_template.md").read_text(encoding="utf-8")
    settings = (ROOT / "docs" / "project" / "github-public-settings.md").read_text(encoding="utf-8")

    assert "## Your first contribution" in contributing
    assert "project/good-first-issues.md" in support
    assert "project/status.md" in support
    assert "make docs-build" in pull_request
    assert "Open-source research software for connecting disease knowledge" in settings
    assert "https://adameddahmouni.github.io/nosograph/" in settings


def test_launch_copy_uses_current_public_release() -> None:
    launch_copy = (ROOT / "docs" / "project" / "launch-copy.md").read_text(encoding="utf-8")

    assert f"NosoGraph v{CURRENT_VERSION} is a public alpha" in launch_copy
    assert f"NosoGraph v{CURRENT_VERSION} is Public Alpha" in launch_copy
    assert "NosoGraph v0.2.0 is a public alpha" not in launch_copy
    assert "NosoGraph v0.2.0 is Public Alpha" not in launch_copy


def test_documentation_gate_is_strict_and_checks_shipped_site() -> None:
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    workflow = (ROOT / ".github" / "workflows" / "docs.yml").read_text(encoding="utf-8")

    assert "python -m mkdocs build --strict" in makefile
    assert "python scripts/check_public_site_consistency.py" in makefile
    assert "python scripts/check_public_metadata.py" in workflow
    assert "python scripts/check_public_fonts.py" in workflow
    assert "python -m mkdocs build --strict" in workflow
    assert "python scripts/check_public_site_consistency.py" in workflow
    assert "pip install -r requirements-docs.txt" in workflow
    # Docs job stays on the docs toolchain. Live metric imports run only when
    # med_research is installed (Tests lint / make ci-local).
    assert "pip install -e" not in workflow


def test_typecheck_is_merge_blocking_via_tests_aggregator() -> None:
    workflow = (ROOT / ".github" / "workflows" / "test.yml").read_text(encoding="utf-8")
    needs_line = next(
        line.strip() for line in workflow.splitlines() if line.strip().startswith("needs:")
    )
    required = {
        name.strip() for name in needs_line.removeprefix("needs:").strip().strip("[]").split(",")
    }
    # Additional required jobs may be added without weakening the existing gates.
    assert {
        "lint",
        "security",
        "test",
        "integration-tests",
        "typecheck",
        "compose-validation",
    } <= required
    assert "continue-on-error" not in workflow.split("typecheck:", 1)[1].split("security:", 1)[0]
