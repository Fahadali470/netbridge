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
