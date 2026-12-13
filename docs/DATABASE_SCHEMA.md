# Database Schema

SQLite, file `<data-dir>/netbridge.db` (WAL mode, foreign keys on). Version is stored in `PRAGMA user_version`.
Migrations live in `desktop/netbridge/db/database.py` as an append-only list; each runs in one transaction and
rolls back on failure. A database newer than the app is refused (no silent downgrade).

Status: schema v1 (devices, permissions, connection history). Activity history, transfers, clipboard history and
settings tables are not created yet. Android will use Room with an equivalent schema (not started).

## v1

devices
- device_id TEXT PK (SHA-256 of cert, 64 hex), pem TEXT (peer certificate), name, alias (local rename, NULL = none),
  os, device_type, app_version, paired_at (epoch s), blocked 0/1, favorite 0/1, last_ip, last_port, last_seen.

permissions (device_id FK cascade, perm, allowed 0/1), PK (device_id, perm)
- Names: files, clipboard, info, notifications. Defaults for a newly paired device: files on, notifications on,
  clipboard off, info off. Re-pairing keeps earlier choices.
- `has_permission()` is false for unknown devices, blocked devices, unknown names and anything not granted.

connection_history (id, device_id FK cascade, ts, event, ip, detail), index on (device_id, ts)
- Events recorded so far: paired, blocked, unblocked, permission, connected, disconnected, and (CLI listener/sender) file_sent_* / file_received_* with the state (done, failed, cancelled, rejected) and the file name in `detail`. A dedicated transfers table is not created yet.

Removing a device deletes its permissions and history. The Phase 4 `trust.json` is imported once (verified against
certificate fingerprints) and renamed to `trust.json.imported`.
