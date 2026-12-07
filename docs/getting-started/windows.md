---
title: Windows quickstart (PowerShell)
description: Native PowerShell setup, environment loading, serving, worker and test commands for NosoGraph on Windows.
---

# Windows quickstart (PowerShell)

Native PowerShell equivalents of the contributor workflow. No Git Bash or WSL
is required. Every command on this page was executed on Windows with Python
3.12; the ones that were only resolved (`--dry-run`) are marked.

## 1. Prerequisites

- Windows 10 or 11 and Git for Windows
- Python 3.11 or 3.12. A bare `python` on Windows can be older than that -
  check `python --version` first. `uv` is the easiest way to pick a runtime.
- Optional: Docker Desktop (Redis for the worker, or the demo image)

## 2. Create the environment

```powershell
uv venv --python 3.12 .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
```

`py -3.12 -m venv .venv` is equivalent when your launcher resolves 3.12
(`py --list` shows installed runtimes, but `py -3.12` does not match every
install).

If activation is blocked by the execution policy, allow it for this shell only
(or skip activation and call `.\.venv\Scripts\python.exe` directly):

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
```

## 3. Install the pinned dependencies

The lock files are resolved on Linux, so the Linux-only pins (all `nvidia-*`
packages, `uvloop`, `triton`) have no Windows wheels and a raw
`pip install -r requirements-lock.txt` stops on `nvidia-nccl-cu12`. Filter them
into a temporary file and install that:

```powershell
$filter = '^(nvidia-|uvloop==|triton==)'
foreach ($lock in 'requirements-lock.txt', 'requirements-dev-lock.txt') {
    Get-Content $lock | Where-Object { $_ -notmatch $filter } |
        Set-Content "$env:TEMP\win-$lock" -Encoding utf8
    python -m pip install -r "$env:TEMP\win-$lock"
}
python -m pip install -e .
```

The filtered files and `pip install -e .` were verified with `--dry-run`
(exit 0) on this host.

## 4. Load `.env` into the PowerShell session

`serve` does not load `.env` itself. This snippet sets every `KEY=value` line as
an environment variable for the current window (`.env.example` starts with a
UTF-8 BOM, which `Get-Content` handles):

```powershell
Get-Content .env | Where-Object { $_ -match '^\s*[^#\s][^=]*=' } | ForEach-Object {
    $name, $value = $_ -split '=', 2
    Set-Item -Path "Env:$($name.Trim())" -Value $value.Trim()
}
```

Check it with `$env:DEBUG` and `[bool]$env:API_KEY`.

## 5. Serve the dashboard and API

```powershell
python -m med_research.cli serve --host 127.0.0.1 --port 8000
```

Open <http://127.0.0.1:8000/>, or probe it from a second window:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/health
```

## 6. Run the Celery worker

The worker needs Redis. With Docker Desktop:

```powershell
docker run -d --rm --name nosograph-redis -p 6379:6379 redis:7-alpine
```

Then, in a second PowerShell window with `.env` loaded (step 4):

```powershell
.\.venv\Scripts\celery.exe -A med_research.web.tasks.analysis_tasks worker --loglevel=info --concurrency=2
```

Windows has no `SIGUSR1`, so Celery prints one expected "Soft timeouts are not
supported" warning. Stop Redis when done: `docker stop nosograph-redis`.

## 7. Run focused tests

```powershell
python -m pytest tests/test_health_version.py -n 0 -q --tb=short
```

`-n 0` runs serially; drop it to use the parallel default from
`pyproject.toml`. Browser tests additionally need
`python -m playwright install chromium`.

## 8. Notes

- `make` is not available in a plain Windows shell. The `Makefile` targets list
  the underlying commands; run `.\.venv\Scripts\python.exe -m <tool>` for each.
- Python resolves `/tmp` to `C:\tmp` on Windows, unlike Git Bash. Prefer
  `$env:TEMP` in scripts.
- Paths in `pytest` output use backslashes; quote them in PowerShell.
