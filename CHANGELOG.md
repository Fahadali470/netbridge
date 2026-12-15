# Changelog

All notable changes are listed here. Format based on Keep a Changelog; versions follow Semantic Versioning.
Nothing has been released yet.

## [Unreleased]

### Added
- Wire protocol v1: framing, envelope, validation, shared test vectors.
- Device identity (EC P-256 certificate), TLS 1.3 mutual authentication with pinning, replay protection.
- Pairing with a 6-digit code (commit-reveal nonces).
- Discovery: mDNS and UDP announce/query, device registry.
- SQLite device store with migrations, per-device permissions, connection history.
- File transfer engine: offer/accept, chunked streaming, SHA-256 verification, safe file names, cancel.
- Command-line tool (`netbridge.cli`) and a minimal desktop window (`python -m netbridge`).
- Developer tooling: pyproject packaging (Python 3.11+), ruff, mypy, pytest, Linux and Windows setup scripts, VS Code settings, CI workflow (not yet run on GitHub), Android project skeleton (never built), data-directory handling.
- Documentation set: architecture, protocol, security, threat model, requirements, ADRs.
