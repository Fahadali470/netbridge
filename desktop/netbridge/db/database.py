"""SQLite access with versioned migrations (PRAGMA user_version). Thread-safe via one lock."""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path

# Each migration is a list of statements, applied in one transaction. Never edit an applied one; append a new one.
MIGRATIONS: list[Sequence[str]] = [
    [  # 1: devices, permissions, connection history
        """CREATE TABLE devices (
            device_id   TEXT PRIMARY KEY,
            pem         TEXT NOT NULL,
            name        TEXT NOT NULL DEFAULT '',
            alias       TEXT,
            os          TEXT NOT NULL DEFAULT '',
            device_type TEXT NOT NULL DEFAULT '',
            app_version TEXT NOT NULL DEFAULT '',
            paired_at   INTEGER NOT NULL,
            blocked     INTEGER NOT NULL DEFAULT 0 CHECK (blocked IN (0,1)),
            favorite    INTEGER NOT NULL DEFAULT 0 CHECK (favorite IN (0,1)),
            last_ip     TEXT,
            last_port   INTEGER,
            last_seen   INTEGER
        )""",
        """CREATE TABLE permissions (
            device_id TEXT NOT NULL REFERENCES devices(device_id) ON DELETE CASCADE,
            perm      TEXT NOT NULL,
            allowed   INTEGER NOT NULL CHECK (allowed IN (0,1)),
            PRIMARY KEY (device_id, perm)
        )""",
        """CREATE TABLE connection_history (
            id        INTEGER PRIMARY KEY AUTOINCREMENT,
            device_id TEXT NOT NULL REFERENCES devices(device_id) ON DELETE CASCADE,
            ts        INTEGER NOT NULL,
            event     TEXT NOT NULL,
            ip        TEXT,
            detail    TEXT
        )""",
        "CREATE INDEX idx_history_device_ts ON connection_history(device_id, ts)",
    ],
    [  # 2: persistent transfer history and application settings
        """CREATE TABLE transfers (
            transfer_id TEXT PRIMARY KEY,
            peer_id     TEXT NOT NULL DEFAULT '',
            direction   TEXT NOT NULL CHECK (direction IN ('send', 'receive')),
            name        TEXT NOT NULL,
            rel_path    TEXT NOT NULL DEFAULT '',
            file_type   TEXT NOT NULL DEFAULT '',
            mime_type   TEXT NOT NULL DEFAULT '',
            size        INTEGER NOT NULL,
            bytes_done  INTEGER NOT NULL DEFAULT 0,
            state       TEXT NOT NULL,
            error       TEXT NOT NULL DEFAULT '',
            local_path  TEXT NOT NULL DEFAULT '',
            resumable   INTEGER NOT NULL DEFAULT 0 CHECK (resumable IN (0, 1)),
            created_at  INTEGER NOT NULL,
            updated_at  INTEGER NOT NULL,
            finished_at INTEGER
        )""",
        "CREATE INDEX idx_transfers_created ON transfers(created_at DESC)",
        "CREATE INDEX idx_transfers_peer ON transfers(peer_id, created_at DESC)",
        """CREATE TABLE settings (
            key   TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )""",
    ],
    [  # 3: transfer integrity hash and performance statistics columns
        "ALTER TABLE transfers ADD COLUMN sha256 TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE transfers ADD COLUMN duration_ms INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE transfers ADD COLUMN avg_speed_bps REAL NOT NULL DEFAULT 0.0",
        "ALTER TABLE transfers ADD COLUMN peak_speed_bps REAL NOT NULL DEFAULT 0.0",
        "CREATE INDEX idx_transfers_sha ON transfers(sha256)",
    ],
    [  # 4: clipboard synchronization history
        """CREATE TABLE clipboard_history (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            content_id TEXT NOT NULL DEFAULT '',
            peer_id    TEXT NOT NULL DEFAULT '',
            origin_id  TEXT NOT NULL DEFAULT '',
            direction  TEXT NOT NULL CHECK (direction IN ('send', 'receive', 'local')),
            text       TEXT NOT NULL,
            sha256     TEXT NOT NULL,
            size_bytes INTEGER NOT NULL,
            sensitive  INTEGER NOT NULL DEFAULT 0 CHECK (sensitive IN (0, 1)),
            created_at INTEGER NOT NULL
        )""",
        "CREATE INDEX idx_clipboard_created ON clipboard_history(created_at DESC)",
    ],
    [  # 5: unified activity history across connections, transfers, clipboard, pairing, permissions, network
        """CREATE TABLE activity_log (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            ts          INTEGER NOT NULL,
            category    TEXT NOT NULL,
            event       TEXT NOT NULL,
            device_id   TEXT NOT NULL DEFAULT '',
            device_name TEXT NOT NULL DEFAULT '',
            ip          TEXT NOT NULL DEFAULT '',
            detail      TEXT NOT NULL DEFAULT '',
            severity    TEXT NOT NULL DEFAULT 'info' CHECK (severity IN ('info', 'warning', 'error'))
        )""",
        "CREATE INDEX idx_activity_ts ON activity_log(ts DESC)",
        "CREATE INDEX idx_activity_cat_ts ON activity_log(category, ts DESC)",
        "CREATE INDEX idx_activity_dev_ts ON activity_log(device_id, ts DESC)",
    ],
    [  # 6: user-defined device groups and tags
        """CREATE TABLE device_groups (
            group_id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE COLLATE NOCASE,
            created_at INTEGER NOT NULL
        )""",
        """CREATE TABLE device_group_members (
            group_id INTEGER NOT NULL REFERENCES device_groups(group_id) ON DELETE CASCADE,
            device_id TEXT NOT NULL REFERENCES devices(device_id) ON DELETE CASCADE,
            PRIMARY KEY (group_id, device_id)
        )""",
        "CREATE INDEX idx_device_group_members_device ON device_group_members(device_id)",
        """CREATE TABLE device_tags (
            device_id TEXT NOT NULL REFERENCES devices(device_id) ON DELETE CASCADE,
            tag TEXT NOT NULL COLLATE NOCASE,
            PRIMARY KEY (device_id, tag)
        )""",
    ],
]


class DatabaseError(Exception):
    pass


class Database:
    def __init__(self, path: str | Path, migrations: list[Sequence[str]] | None = None):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        if self.path != ":memory:":
            self._conn.execute("PRAGMA journal_mode = WAL")
        self._migrations = MIGRATIONS if migrations is None else migrations
        self._migrate()

    @property
    def version(self) -> int:
        return self._conn.execute("PRAGMA user_version").fetchone()[0]

    def _migrate(self) -> None:
        with self._lock:
            current, latest = self.version, len(self._migrations)
            if current > latest:
                raise DatabaseError(f"database schema v{current} is newer than this app (v{latest}); upgrade NetBridge")
            for i in range(current, latest):
                try:
                    self._conn.execute("BEGIN IMMEDIATE")
                    for stmt in self._migrations[i]:
                        self._conn.execute(stmt)
                    self._conn.execute(f"PRAGMA user_version = {i + 1}")
                    self._conn.execute("COMMIT")
                except sqlite3.Error as e:
                    self._conn.execute("ROLLBACK")
                    raise DatabaseError(f"migration {i + 1} failed: {e}") from e

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
                self._conn.execute("COMMIT")
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise

    def execute(self, sql: str, params: Sequence = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._conn.execute(sql, params)

    def query(self, sql: str, params: Sequence = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, params).fetchall()

    def close(self) -> None:
        with self._lock:
            self._conn.close()
