"""Secure handling of the NCBI Entrez API key.

The key is read from the environment or from the project's gitignored ``.env``
file and is never logged. ``scripts/set_ncbi_api_key.py`` is the interactive CLI
that stores it with owner-only permissions.

An API key raises the NCBI E-utilities limit from 3 to 10 requests/second.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Optional

ENV_VAR = "NCBI_API_KEY"
_ALLOWED_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def mask_secret(value: str) -> str:
    """Show only enough of a secret to recognize it -- never the middle."""
    value = (value or "").strip()
    if not value:
        return "<unset>"
    if len(value) <= 8:
        return "*" * len(value)
    return f"{value[:4]}...{value[-4:]} (len {len(value)})"


def validate_api_key(value: str) -> str:
    """Normalize and validate an NCBI API key; raises ``ValueError`` when invalid."""
    key = (value or "").strip()
    if not key:
        raise ValueError("API key is empty")
    if not 10 <= len(key) <= 128:
        raise ValueError("API key has an implausible length")
    if not _ALLOWED_RE.fullmatch(key):
        raise ValueError("API key may only contain letters, digits, '-' and '_'")
    return key


def upsert_env_var(text: str, name: str, value: str) -> str:
    """Return ``text`` with ``name=value`` replaced in place, or appended."""
    pattern = re.compile(rf"^\s*{re.escape(name)}\s*=.*$", re.MULTILINE)
    line = f"{name}={value}"
    if pattern.search(text):
        return pattern.sub(lambda _match: line, text, count=1)
    if text and not text.endswith(("\n", "\r")):
        text += "\n"
    return text + line + "\n"


def remove_env_var(text: str, name: str) -> str:
    """Return ``text`` without any ``name=...`` line."""
    pattern = re.compile(rf"^\s*{re.escape(name)}\s*=.*(?:\r?\n)?", re.MULTILINE)
    return pattern.sub("", text)


def read_env_var(text: str, name: str) -> Optional[str]:
    """Return the value of ``name`` in dotenv text, or ``None``."""
    match = re.search(rf"^\s*{re.escape(name)}\s*=\s*(\S.*?)\s*$", text, re.MULTILINE)
    return match.group(1).strip() if match else None


def secure_file_permissions(path: Path) -> None:
    """Restrict ``path`` to the current user (ACL on Windows, ``chmod 600`` elsewhere)."""
    path = Path(path)
    if sys.platform == "win32":
        user = os.environ.get("USERNAME") or ""
        if not user:
            return
        subprocess.run(
            ["icacls", str(path), "/inheritance:r", "/grant:r", f"{user}:F"],
            check=False,
            capture_output=True,
        )
    else:
        path.chmod(0o600)


def default_env_path() -> Path:
    """The repository's ``.env`` (four levels above this module)."""
    return Path(__file__).resolve().parents[4] / ".env"


def _read_text(path: Path) -> str:
    if not path.is_file():
        return ""
    with path.open(encoding="utf-8", errors="replace", newline="") as handle:
        return handle.read()


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        handle.write(text)


def store_api_key(env_path: Path, value: str) -> str:
    """Validate ``value``, store it in ``env_path`` and lock the file down.

    Returns the masked key (safe to print). The key itself is never returned to
    the caller for display.
    """
    key = validate_api_key(value)
    path = Path(env_path)
    _write_text(path, upsert_env_var(_read_text(path), ENV_VAR, key))
    secure_file_permissions(path)
    return mask_secret(key)


def clear_api_key(env_path: Path) -> bool:
    """Remove the stored key from ``env_path``; returns whether a line existed."""
    path = Path(env_path)
    text = _read_text(path)
    had_key = read_env_var(text, ENV_VAR) is not None
    if had_key:
        _write_text(path, remove_env_var(text, ENV_VAR))
    return had_key


def get_api_key(env_path: Optional[Path] = None) -> Optional[str]:
    """The NCBI API key from the environment, else from ``.env`` (never logged)."""
    value = (os.environ.get(ENV_VAR) or "").strip()
    if value:
        return value
    path = Path(env_path) if env_path is not None else default_env_path()
    stored = read_env_var(_read_text(path), ENV_VAR)
    return stored or None
