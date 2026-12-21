"""Unified persistent activity history store with search, filter, sort, date range, clear, and export."""

from __future__ import annotations

import csv
import io
import json
import time
from pathlib import Path
from typing import Any

from .database import Database

ACTIVITY_CATEGORIES = (
    "connection",
    "transfer",
    "clipboard",
    "pairing",
    "permission",
    "network",
    "security",
    "info",
    "notify",
)
_SORT_COLUMNS = {
    "ts": "ts",
    "category": "category",
    "event": "event",
    "device_name": "device_name",
    "severity": "severity",
}


class ActivityStore:
    def __init__(self, db: Database):
        self.db = db

    def log(
        self,
        category: str,
        event: str,
        *,
        device_id: str = "",
        device_name: str = "",
        ip: str = "",
        detail: str = "",
        severity: str = "info",
        ts: int | None = None,
    ) -> int:
        sev = severity if severity in ("info", "warning", "error") else "info"
        stamp = int(time.time()) if ts is None else int(ts)
        cur = self.db.execute(
            """INSERT INTO activity_log (ts, category, event, device_id, device_name, ip, detail, severity)
               VALUES (?,?,?,?,?,?,?,?)""",
            (stamp, category, event, device_id or "", device_name or "", ip or "", detail or "", sev),
        )
        return int(cur.lastrowid or 0)

    def query(
        self,
        *,
        search: str = "",
        category: str | None = None,
        device_id: str | None = None,
        severity: str | None = None,
        since: int | None = None,
        until: int | None = None,
        sort_by: str = "ts",
        descending: bool = True,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[object] = []
        q = search.strip()
        if q:
            like = f"%{q}%"
            clauses.append("(device_name LIKE ? OR device_id LIKE ? OR event LIKE ? OR detail LIKE ? OR ip LIKE ?)")
            params.extend([like, like, like, like, like])
        if category:
            clauses.append("category=?")
            params.append(category)
        if device_id:
            clauses.append("device_id=?")
            params.append(device_id)
        if severity:
            clauses.append("severity=?")
            params.append(severity)
        if since is not None:
            clauses.append("ts>=?")
            params.append(int(since))
        if until is not None:
            clauses.append("ts<=?")
            params.append(int(until))

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        col = _SORT_COLUMNS.get(sort_by, "ts")
        direction = "DESC" if descending else "ASC"
        order = f"{col} {direction}, id {direction}"
        params.append(max(1, min(int(limit), 5000)))
        rows = self.db.query(f"SELECT * FROM activity_log {where} ORDER BY {order} LIMIT ?", tuple(params))
        return [dict(r) for r in rows]

    def clear(self, *, category: str | None = None, before_ts: int | None = None) -> int:
        clauses: list[str] = []
        params: list[object] = []
        if category:
            clauses.append("category=?")
            params.append(category)
        if before_ts is not None:
            clauses.append("ts<?")
            params.append(int(before_ts))
        if not clauses:
            return self.db.execute("DELETE FROM activity_log").rowcount
        return self.db.execute(f"DELETE FROM activity_log WHERE {' AND '.join(clauses)}", tuple(params)).rowcount

    def export_json(self, path: str | Path | None = None, **filters: Any) -> str:
        rows = self.query(limit=5000, **filters)
        payload = json.dumps(rows, indent=2, ensure_ascii=False)
        if path is not None:
            Path(path).write_text(payload, encoding="utf-8")
        return payload

    def export_csv(self, path: str | Path | None = None, **filters: Any) -> str:
        rows = self.query(limit=5000, **filters)
        buf = io.StringIO()
        fields = ["id", "ts", "category", "event", "device_id", "device_name", "ip", "detail", "severity"]
        writer = csv.DictWriter(buf, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for r in rows:
            writer.writerow(r)
        text = buf.getvalue()
        if path is not None:
            Path(path).write_text(text, encoding="utf-8")
        return text
