#!/usr/bin/env python
"""Securely store the NCBI Entrez API key.

The key is read with a hidden prompt (never echoed), validated, and written to
the project's gitignored ``.env`` with owner-only permissions. The Entrez
client picks it up automatically (``NCBI_API_KEY``), raising the E-utilities
limit from 3 to 10 requests/second.

Usage::

    python scripts/set_ncbi_api_key.py           # hidden prompt, then store
    python scripts/set_ncbi_api_key.py --check   # masked status only
    python scripts/set_ncbi_api_key.py --clear   # remove the stored key

Get a key at https://trace.ncbi.nlm.nih.gov/datasets/docs/v2/api/api-keys/
(one key per NCBI account).
"""

from __future__ import annotations

import argparse
import getpass
from pathlib import Path

from med_research.pipeline.literature_mining.entrez_credentials import (
    ENV_VAR,
    clear_api_key,
    get_api_key,
    mask_secret,
    store_api_key,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ENV = REPO_ROOT / ".env"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, default=DEFAULT_ENV)
    parser.add_argument("--check", action="store_true", help="report status (masked) and exit")
    parser.add_argument("--clear", action="store_true", help="remove the stored key")
    args = parser.parse_args(argv)

    if args.check:
        key = get_api_key(args.env_file)
        print(f"{ENV_VAR}: {mask_secret(key) if key else 'not configured'}")
        return 0

    if args.clear:
        removed = clear_api_key(args.env_file)
        print(f"{ENV_VAR}: {'removed' if removed else 'was not configured'}")
        return 0

    first = getpass.getpass(f"Paste your NCBI API key for {ENV_VAR} (input hidden): ")
    second = getpass.getpass("Repeat to confirm (input hidden): ")
    if first != second:
        print("Keys do not match; nothing was stored.")
        return 1
    try:
        masked = store_api_key(args.env_file, first)
    except ValueError as exc:
        print(f"Invalid key: {exc}")
        return 1
    print(f"Stored {ENV_VAR} = {masked} in {args.env_file} (owner-only permissions).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
