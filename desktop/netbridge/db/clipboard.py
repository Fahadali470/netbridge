"""Persistent clipboard synchronization history stored in SQLite."""

from __future__ import annotations

import hashlib
import time

from .database import Database


class ClipboardStore:
    def __init__(self, db: Database, *, max_entries: int = 200):
        self.db = db
        self.max_entries = max(1, int(max_entries))

    def add(
        self,
        text: str,
        direction: str,
        *,
        content_id: str = "",
        peer_id: str = "",
        origin_id: str = "",
        sha256: str | None = None,
        sensitive: bool = False,
    ) -> int:
        raw = text.encode("utf-8")
        digest = sha256 or hashlib.sha256(raw).hexdigest()
        now = int(time.time())
        with self.db.transaction() as c:
            cur = c.execute(
                """INSERT INTO clipboard_history
                   (content_id, peer_id, origin_id, direction, text, sha256, size_bytes, sensitive, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (content_id, peer_id, origin_id, direction, text, digest, len(raw), int(sensitive), now),
            )
            c.execute(
                """DELETE FROM clipboard_history
                   WHERE id NOT IN (SELECT id FROM clipboard_history ORDER BY id DESC LIMIT ?)""",
                (self.max_entries,),
            )
            return int(cur.lastrowid or 0)

    def list(self, *, limit: int = 50, direction: str | None = None) -> list[dict]:
        if direction is not None:
            rows = self.db.query(
                "SELECT * FROM clipboard_history WHERE direction=? ORDER BY id DESC LIMIT ?",
                (direction, max(1, min(limit, 500))),
            )
        else:
            rows = self.db.query(
                "SELECT * FROM clipboard_history ORDER BY id DESC LIMIT ?",
                (max(1, min(limit, 500)),),
            )
        out = []
        for r in rows:
            d = dict(r)
            d["sensitive"] = bool(d["sensitive"])
            out.append(d)
        return out

    def get(self, entry_id: int) -> dict | None:
        rows = self.db.query("SELECT * FROM clipboard_history WHERE id=?", (entry_id,))
        if not rows:
            return None
        d = dict(rows[0])
        d["sensitive"] = bool(d["sensitive"])
        return d

    def clear(self) -> int:
        return self.db.execute("DELETE FROM clipboard_history").rowcount
