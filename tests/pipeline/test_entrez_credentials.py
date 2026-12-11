"""Unit tests for secure NCBI API-key handling."""

from __future__ import annotations

from pathlib import Path

import pytest

from med_research.pipeline.literature_mining.entrez_credentials import (
    ENV_VAR,
    clear_api_key,
    get_api_key,
    mask_secret,
    read_env_var,
    remove_env_var,
    store_api_key,
    upsert_env_var,
    validate_api_key,
)

pytestmark = pytest.mark.unit

KEY = "0123456789abcdef0123456789abcdef0123"


def test_mask_secret_never_shows_the_middle():
    assert mask_secret("") == "<unset>"
    assert mask_secret("short") == "*****"
    masked = mask_secret(KEY)
    assert KEY not in masked
    assert masked.startswith("0123") and "abcdef0123456789" not in masked


def test_validate_api_key_accepts_and_normalizes():
    assert validate_api_key(f"  {KEY}  ") == KEY
    assert validate_api_key("abc-DEF_123456") == "abc-DEF_123456"


@pytest.mark.parametrize("value", ["", "   ", "short", "has space in it", "bad;characters!!"])
def test_validate_api_key_rejects(value: str) -> None:
    with pytest.raises(ValueError):
        validate_api_key(value)


def test_upsert_replaces_existing_line_and_keeps_others():
    text = "API_KEY=abc\nNCBI_API_KEY=old\nDEBUG=true\n"
    updated = upsert_env_var(text, ENV_VAR, KEY)
    assert f"{ENV_VAR}={KEY}" in updated
    assert "NCBI_API_KEY=old" not in updated
    assert "API_KEY=abc" in updated and "DEBUG=true" in updated


def test_upsert_appends_when_missing():
    updated = upsert_env_var("DEBUG=true", ENV_VAR, KEY)
    assert updated.splitlines() == ["DEBUG=true", f"{ENV_VAR}={KEY}"]


def test_remove_and_read():
    text = f"DEBUG=true\n{ENV_VAR}={KEY}\n"
    assert read_env_var(text, ENV_VAR) == KEY
    assert read_env_var(remove_env_var(text, ENV_VAR), ENV_VAR) is None
    assert "DEBUG=true" in remove_env_var(text, ENV_VAR)


def test_store_creates_restricted_env_file(tmp_path: Path):
    env_file = tmp_path / ".env"
    env_file.write_text("DEBUG=true\n", encoding="utf-8")
    masked = store_api_key(env_file, KEY)
    assert KEY not in masked
    content = env_file.read_text(encoding="utf-8")
    assert f"{ENV_VAR}={KEY}" in content
    assert "DEBUG=true" in content


def test_store_replaces_previous_key(tmp_path: Path):
    env_file = tmp_path / ".env"
    store_api_key(env_file, KEY)
    store_api_key(env_file, "another-key-1234567890")
    content = env_file.read_text(encoding="utf-8")
    assert content.count(ENV_VAR) == 1
    assert "another-key-1234567890" in content


def test_clear_removes_key(tmp_path: Path):
    env_file = tmp_path / ".env"
    store_api_key(env_file, KEY)
    assert clear_api_key(env_file) is True
    assert ENV_VAR not in env_file.read_text(encoding="utf-8")
    assert clear_api_key(env_file) is False


def test_get_api_key_prefers_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    env_file = tmp_path / ".env"
    store_api_key(env_file, KEY)
    monkeypatch.delenv(ENV_VAR, raising=False)
    assert get_api_key(env_file) == KEY
    monkeypatch.setenv(ENV_VAR, "from-environment-123")
    assert get_api_key(env_file) == "from-environment-123"


def test_get_api_key_returns_none_when_absent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv(ENV_VAR, raising=False)
    assert get_api_key(tmp_path / "missing.env") is None
