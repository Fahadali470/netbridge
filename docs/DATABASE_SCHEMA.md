# Database Schema

SQLite, file `<data-dir>/netbridge.db` (WAL mode, foreign keys on). Version is stored in `PRAGMA user_version`.
Migrations live in `desktop/netbridge/db/database.py` as an append-only list; each runs in one transaction and
rolls back on failure. A database newer than the app is refused (no silent downgrade).

Status: schema v6 (devices, permissions, connection history, transfers with SHA-256 & performance stats, settings, clipboard history, unified activity log, device groups and tags).
Android will use Room with an equivalent schema (not started).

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

## v2

transfers (`desktop/netbridge/db/transfers.py`)
- transfer_id TEXT PK, peer_id TEXT, direction ('send' | 'receive'), name, rel_path, file_type (category),
  mime_type, size INTEGER, bytes_done INTEGER, state, error, local_path, resumable 0/1,
  created_at, updated_at, finished_at.
- Indexes on (created_at DESC) and (peer_id, created_at DESC).

settings (`desktop/netbridge/db/settings.py`)
- key TEXT PK, value TEXT NOT NULL.
- Stores persistent desktop preferences (`download_dir`, `chunk_size`, `bandwidth_limit_bps`, `skip_duplicates`, `max_retries`, `theme`, `notifications_enabled`, `auto_accept_files`).

## v3

transfers (columns added)
- sha256 TEXT, duration_ms INTEGER, avg_speed_bps REAL, peak_speed_bps REAL.
- Index `idx_transfers_sha` on `(sha256)` for duplicate file detection and aggregate `TransferStore.stats()`.

## v4

clipboard_history (`desktop/netbridge/db/clipboard.py`)
- id INTEGER PK AUTOINCREMENT, content_id TEXT, peer_id TEXT, origin_id TEXT,
  direction ('send' | 'receive' | 'local'), text TEXT, sha256 TEXT, size_bytes INTEGER,
  sensitive 0/1, created_at INTEGER.
- Index `idx_clipboard_created` on `(created_at DESC)`. Bounded retention (default 200 entries).

## v5

activity_log (`desktop/netbridge/db/activity.py`)
- id INTEGER PK AUTOINCREMENT, ts INTEGER, category TEXT (`connection`, `transfer`, `clipboard`, `pairing`, `permission`, `network`, `security`, `info`, `notify`),
  event TEXT, device_id TEXT, device_name TEXT, ip TEXT, detail TEXT, severity ('info' | 'warning' | 'error').
- Indexes on `(ts DESC)`, `(category, ts DESC)`, `(device_id, ts DESC)`.
- Supports search, category/device/severity filtering, date ranges (`since`..`until`), multi-column sorting, clear, and JSON/CSV export.

## v6

device_groups (`desktop/netbridge/db/devices.py`)
- group_id INTEGER PK, name TEXT UNIQUE (case-insensitive), created_at INTEGER.

device_group_members
- group_id FK to device_groups and device_id FK to devices, cascading deletes, composite primary key.

device_tags
- device_id FK to devices with cascading deletes, tag TEXT case-insensitive, composite primary key.
- DeviceStore enforces at most 20 tags per device, 32 characters per tag, and rejects control characters. Group names are limited to 64 characters.
