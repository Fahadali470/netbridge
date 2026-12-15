# Contributing to NetBridge

Thanks for helping. This project values honesty about status: a feature is "done" only when it is implemented, tested,
and documented.

## Setup

Linux: `./scripts/setup_linux.sh`. Windows: `scripts\setup_windows.ps1`. Both create `desktop/.venv`, install the
package with dev tools and run the checks. Android: see "Android environment" in [docs/DEVELOPER_GUIDE.md](docs/DEVELOPER_GUIDE.md).

## Before you open a pull request

From `desktop/` with the virtual environment active:

```
ruff check .
ruff format --check .
mypy
QT_QPA_PLATFORM=offscreen python -m pytest -q
```
(On Windows PowerShell: `$env:QT_QPA_PLATFORM="offscreen"` first.) CI runs the same commands on Linux and Windows.

## Rules

- Small, focused changes. Add or update tests with the code; add a regression test for every bug fix.
- Do not mark roadmap items in `phases.md` as done until tests pass; say in the PR what was tested and on which platform.
- Documentation must match the code. Do not document features as available before they are.
- No fake data in the UI, no hardcoded credentials or keys, no telemetry.
- Security-sensitive changes (identity, TLS, pairing, file paths, permissions) need extra review and tests for the failure cases.
- The wire protocol is shared with the Android app: change `docs/NETWORK_PROTOCOL.md` and `protocol/vectors` together with the code.
- Report vulnerabilities privately; see [SECURITY.md](SECURITY.md).

## Style

Python 3.11+ syntax, type hints, ruff formatting (line length 120). Kotlin: official Kotlin style.
Commit messages: short imperative summary, details in the body.
