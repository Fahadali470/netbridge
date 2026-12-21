"""Persistent file transfer history, duplicate lookup, and performance statistics."""

from __future__ import annotations

import time
from pathlib import Path
from typing import TYPE_CHECKING

from netbridge.transfer.metadata import classify_file, format_size

from .database import Database

if TYPE_CHECKING:
    from netbridge.transfer.engine import TransferState

TERMINAL_STATES = frozenset({"done", "failed", "cancelled", "rejected", "duplicate_skipped"})


class TransferStore:
    def __init__(self, db: Database):
        self.db = db

    def upsert(self, st: TransferState, *, local_path: str = "", resumable: bool | None = None) -> None:
        now = int(time.time())
        file_type, mime_type = classify_file(st.name)
        res_flag = int(st.resumable if resumable is None else resumable)
        finished = now if st.state in TERMINAL_STATES else None
        path_val = local_path or st.path
        rel_val = getattr(st, "rel_path", "") or ""
        sha_val = getattr(st, "sha256", "") or ""
        dur_ms = int(getattr(st, "duration_ms", 0) or 0)
        avg_bps = float(getattr(st, "avg_speed", 0.0) or 0.0)
        peak_bps = float(getattr(st, "peak_speed", 0.0) or 0.0)
        self.db.execute(
            """INSERT INTO transfers
               (transfer_id, peer_id, direction, name, rel_path, file_type, mime_type,
                size, bytes_done, state, error, local_path, resumable,
                sha256, duration_ms, avg_speed_bps, peak_speed_bps,
                created_at, updated_at, finished_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(transfer_id) DO UPDATE SET
                 bytes_done=excluded.bytes_done,
                 state=excluded.state,
                 error=excluded.error,
                 local_path=CASE WHEN excluded.local_path != '' THEN excluded.local_path ELSE transfers.local_path END,
                 resumable=excluded.resumable,
                 sha256=CASE WHEN excluded.sha256 != '' THEN excluded.sha256 ELSE transfers.sha256 END,
                 duration_ms=MAX(transfers.duration_ms, excluded.duration_ms),
                 avg_speed_bps=CASE WHEN excluded.avg_speed_bps > 0 THEN excluded.avg_speed_bps ELSE transfers.avg_speed_bps END,
                 peak_speed_bps=MAX(transfers.peak_speed_bps, excluded.peak_speed_bps),
                 updated_at=excluded.updated_at,
                 finished_at=COALESCE(excluded.finished_at, transfers.finished_at)""",
            (
                st.transfer_id,
                st.peer_id,
                st.direction,
                st.name,
                rel_val,
                file_type,
                mime_type,
                st.size,
                st.bytes_done,
                st.state,
                st.error,
                path_val,
                res_flag,
                sha_val,
                dur_ms,
                avg_bps,
                peak_bps,
                now,
                now,
                finished,
            ),
        )

    def get(self, transfer_id: str) -> dict | None:
        rows = self.db.query("SELECT * FROM transfers WHERE transfer_id=?", (transfer_id,))
        return self._row(rows[0]) if rows else None

    def list(
        self,
        *,
        limit: int = 100,
        peer_id: str | None = None,
        state: str | None = None,
        direction: str | None = None,
    ) -> list[dict]:
        clauses: list[str] = []
        params: list[object] = []
        if peer_id is not None:
            clauses.append("peer_id=?")
            params.append(peer_id)
        if state is not None:
            clauses.append("state=?")
            params.append(state)
        if direction is not None:
            clauses.append("direction=?")
            params.append(direction)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(limit, 1000)))
        rows = self.db.query(
            f"SELECT * FROM transfers {where} ORDER BY updated_at DESC, rowid DESC LIMIT ?",
            tuple(params),
        )
        return [self._row(r) for r in rows]

    def find_duplicate(
        self,
        sha256: str,
        size: int,
        *,
        direction: str | None = None,
        peer_id: str | None = None,
        verify_exists: bool = False,
    ) -> dict | None:
        """Return a completed transfer record matching sha256 and size, if present."""
        if not sha256:
            return None
        clauses = ["sha256=?", "size=?", "state='done'"]
        params: list[object] = [sha256.lower(), size]
        if direction is not None:
            clauses.append("direction=?")
            params.append(direction)
        if peer_id is not None:
            clauses.append("peer_id=?")
            params.append(peer_id)
        rows = self.db.query(
            f"SELECT * FROM transfers WHERE {' AND '.join(clauses)} ORDER BY finished_at DESC, rowid DESC",
            tuple(params),
        )
        for r in rows:
            d = self._row(r)
            if verify_exists:
                lp = d.get("local_path") or ""
                if not lp or not Path(lp).is_file():
                    continue
            return d
        return None

    def resumable_pending(self, peer_id: str | None = None) -> list[dict]:
        """List failed/interrupted outgoing resumable transfers that still have a readable source file."""
        clauses = ["direction='send'", "resumable=1", "state='failed'"]
        params: list[object] = []
        if peer_id is not None:
            clauses.append("peer_id=?")
            params.append(peer_id)
        rows = self.db.query(
            f"SELECT * FROM transfers WHERE {' AND '.join(clauses)} ORDER BY updated_at DESC",
            tuple(params),
        )
        return [self._row(r) for r in rows if r["local_path"] and Path(r["local_path"]).is_file()]

    def stats(self, *, peer_id: str | None = None) -> dict[str, object]:
        """Aggregate transfer performance statistics from SQLite."""
        where = "WHERE peer_id=?" if peer_id is not None else ""
        params = (peer_id,) if peer_id is not None else ()
        rows = self.db.query(
            f"""SELECT
                  COUNT(*) AS total_count,
                  COALESCE(SUM(CASE WHEN state='done' THEN 1 ELSE 0 END), 0) AS completed_count,
                  COALESCE(SUM(CASE WHEN state='failed' THEN 1 ELSE 0 END), 0) AS failed_count,
                  COALESCE(SUM(CASE WHEN state='cancelled' THEN 1 ELSE 0 END), 0) AS cancelled_count,
                  COALESCE(SUM(CASE WHEN state='rejected' THEN 1 ELSE 0 END), 0) AS rejected_count,
                  COALESCE(SUM(CASE WHEN state='duplicate_skipped' THEN 1 ELSE 0 END), 0) AS duplicate_count,
                  COALESCE(SUM(CASE WHEN state='done' AND direction='send' THEN bytes_done ELSE 0 END), 0) AS bytes_sent,
                  COALESCE(SUM(CASE WHEN state='done' AND direction='receive' THEN bytes_done ELSE 0 END), 0) AS bytes_received,
                  COALESCE(SUM(CASE WHEN state='done' THEN duration_ms ELSE 0 END), 0) AS total_duration_ms,
                  COALESCE(MAX(peak_speed_bps), 0.0) AS peak_speed_bps
                FROM transfers {where}""",
            params,
        )
        r = rows[0]
        total_bytes = int(r["bytes_sent"]) + int(r["bytes_received"])
        total_ms = int(r["total_duration_ms"])
        avg_bps = (total_bytes * 1000.0 / total_ms) if total_ms > 0 else 0.0
        return {
            "total_count": int(r["total_count"]),
            "completed_count": int(r["completed_count"]),
            "failed_count": int(r["failed_count"]),
            "cancelled_count": int(r["cancelled_count"]),
            "rejected_count": int(r["rejected_count"]),
            "duplicate_count": int(r["duplicate_count"]),
            "bytes_sent": int(r["bytes_sent"]),
            "bytes_received": int(r["bytes_received"]),
            "total_bytes": total_bytes,
            "total_bytes_human": format_size(total_bytes),
            "total_duration_ms": total_ms,
            "avg_speed_bps": avg_bps,
            "peak_speed_bps": float(r["peak_speed_bps"]),
        }

    def clear(self, *, state: str | None = None) -> int:
        if state is None:
            return self.db.execute("DELETE FROM transfers").rowcount
        return self.db.execute("DELETE FROM transfers WHERE state=?", (state,)).rowcount

    @staticmethod
    def _row(r) -> dict:
        d = dict(r)
        d["resumable"] = bool(d["resumable"])
        d["size_human"] = format_size(d["size"])
        return d
