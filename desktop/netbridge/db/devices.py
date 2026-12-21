"""Paired-device storage: identity certs, alias, block/favorite, permissions, connection history."""

from __future__ import annotations

import json
import re
import sqlite3
import time
from pathlib import Path

from netbridge.security.identity import fingerprint_pem

from .database import Database

PERMISSIONS = ("files", "clipboard", "info", "notifications")
# Secure defaults: a newly paired device may send files (still subject to the receive-confirmation
# setting) and notifications; clipboard and device info are opt-in.
_List = list  # DeviceStore.list() shadows the builtin inside the class body
DEFAULT_PERMISSIONS = {"files": True, "clipboard": False, "info": False, "notifications": True}
_CTRL = re.compile(r"[\x00-\x1f\x7f]")


class DeviceError(Exception):
    pass


class DeviceStore:
    def __init__(self, db: Database):
        self.db = db

    # ---- pairing / lifecycle ---------------------------------------------
    def add(self, info: dict, pem: bytes) -> str:
        fp = fingerprint_pem(pem)
        now = int(time.time())
        with self.db.transaction() as c:
            c.execute(
                """INSERT INTO devices (device_id, pem, name, os, device_type, app_version, paired_at)
                   VALUES (?,?,?,?,?,?,?)
                   ON CONFLICT(device_id) DO UPDATE SET pem=excluded.pem, name=excluded.name, os=excluded.os,
                     device_type=excluded.device_type, app_version=excluded.app_version, blocked=0""",
                (
                    fp,
                    pem.decode(),
                    info.get("name", ""),
                    info.get("os", ""),
                    info.get("device_type", ""),
                    info.get("app_version", ""),
                    now,
                ),
            )
            for perm, allowed in DEFAULT_PERMISSIONS.items():  # re-pairing never widens existing choices
                c.execute("INSERT OR IGNORE INTO permissions VALUES (?,?,?)", (fp, perm, int(allowed)))
            c.execute("INSERT INTO connection_history (device_id, ts, event) VALUES (?,?,?)", (fp, now, "paired"))
        return fp

    def remove(self, fp: str) -> bool:
        return self.db.execute("DELETE FROM devices WHERE device_id=?", (fp,)).rowcount > 0

    def _require(self, fp: str) -> None:
        if not self.db.query("SELECT 1 FROM devices WHERE device_id=?", (fp,)):
            raise KeyError(fp)

    def set_blocked(self, fp: str, blocked: bool) -> None:
        self._require(fp)
        self.db.execute("UPDATE devices SET blocked=? WHERE device_id=?", (int(blocked), fp))
        self.record_event(fp, "blocked" if blocked else "unblocked")

    def rename(self, fp: str, alias: str | None) -> None:
        """Local alias only; the device's own name is untouched. Empty string clears it."""
        self._require(fp)
        alias = (alias or "").strip()
        if _CTRL.search(alias):
            raise DeviceError("alias contains control characters")
        if len(alias) > 64:
            raise DeviceError("alias too long (max 64)")
        self.db.execute("UPDATE devices SET alias=? WHERE device_id=?", (alias or None, fp))

    def set_favorite(self, fp: str, favorite: bool) -> None:
        self._require(fp)
        self.db.execute("UPDATE devices SET favorite=? WHERE device_id=?", (int(favorite), fp))

    def set_tags(self, fp: str, tags: list[str] | tuple[str, ...]) -> list[str]:
        self._require(fp)
        clean: dict[str, str] = {}
        for value in tags:
            tag = value.strip()
            if not tag or len(tag) > 32 or _CTRL.search(tag):
                if tag:
                    raise DeviceError("tags must be 1–32 characters and contain no control characters")
                continue
            clean.setdefault(tag.casefold(), tag)
        if len(clean) > 20:
            raise DeviceError("a device can have at most 20 tags")
        with self.db.transaction() as c:
            c.execute("DELETE FROM device_tags WHERE device_id=?", (fp,))
            c.executemany("INSERT INTO device_tags (device_id, tag) VALUES (?,?)", [(fp, t) for t in clean.values()])
        return sorted(clean.values(), key=str.casefold)

    def tags(self, fp: str) -> list[str]:
        return [r["tag"] for r in self.db.query("SELECT tag FROM device_tags WHERE device_id=? ORDER BY tag COLLATE NOCASE", (fp,))]

    def create_group(self, name: str) -> int:
        name = name.strip()
        if not name or len(name) > 64 or _CTRL.search(name):
            raise DeviceError("group name must be 1–64 characters and contain no control characters")
        try:
            cur = self.db.execute("INSERT INTO device_groups (name, created_at) VALUES (?,?)", (name, int(time.time())))
        except sqlite3.IntegrityError as e:
            raise DeviceError("a group with that name already exists") from e
        return int(cur.lastrowid or 0)

    def delete_group(self, group_id: int) -> bool:
        return self.db.execute("DELETE FROM device_groups WHERE group_id=?", (int(group_id),)).rowcount > 0

    def add_to_group(self, group_id: int, fp: str) -> None:
        self._require(fp)
        self.db.execute("INSERT OR IGNORE INTO device_group_members (group_id, device_id) VALUES (?,?)", (int(group_id), fp))

    def remove_from_group(self, group_id: int, fp: str) -> bool:
        return self.db.execute("DELETE FROM device_group_members WHERE group_id=? AND device_id=?", (int(group_id), fp)).rowcount > 0

    def groups(self, fp: str | None = None) -> list[dict]:
        if fp is None:
            rows = self.db.query("SELECT g.group_id, g.name, COUNT(m.device_id) AS device_count FROM device_groups g LEFT JOIN device_group_members m USING(group_id) GROUP BY g.group_id ORDER BY g.name COLLATE NOCASE")
        else:
            rows = self.db.query("SELECT g.group_id, g.name, COUNT(m.device_id) AS device_count FROM device_groups g JOIN device_group_members mine USING(group_id) LEFT JOIN device_group_members m USING(group_id) WHERE mine.device_id=? GROUP BY g.group_id ORDER BY g.name COLLATE NOCASE", (fp,))
        return [dict(r) for r in rows]

    def touch(self, fp: str, ip: str | None = None, port: int | None = None) -> None:
        self.db.execute(
            "UPDATE devices SET last_seen=?, last_ip=COALESCE(?, last_ip), last_port=COALESCE(?, last_port)"
            " WHERE device_id=?",
            (int(time.time()), ip, port, fp),
        )

    # ---- reading ------------------------------------------------------------
    def get(self, fp: str) -> dict | None:
        rows = self.db.query("SELECT * FROM devices WHERE device_id=?", (fp,))
        return self._row(rows[0]) if rows else None

    def list(self) -> dict[str, dict]:
        result = {r["device_id"]: self._row(r) for r in self.db.query("SELECT * FROM devices ORDER BY paired_at, device_id")}
        for fp, device in result.items():
            device["tags"] = self.tags(fp)
            device["groups"] = self.groups(fp)
        return result

    @staticmethod
    def _row(r) -> dict:
        d = dict(r)
        d["blocked"], d["favorite"] = bool(d["blocked"]), bool(d["favorite"])
        d["display_name"] = d["alias"] or d["name"]
        return d

    def pem(self, fp: str) -> bytes:
        rows = self.db.query("SELECT pem FROM devices WHERE device_id=?", (fp,))
        if not rows:
            raise KeyError(fp)
        return rows[0]["pem"].encode()

    def apply_to(self, node) -> None:
        for fp, d in self.list().items():
            node.trust(d["pem"].encode())
            if d["blocked"]:
                node.block(fp)

    # ---- permissions ---------------------------------------------------------
    def set_permission(self, fp: str, perm: str, allowed: bool) -> None:
        if perm not in PERMISSIONS:
            raise DeviceError(f"unknown permission: {perm}")
        self._require(fp)
        self.db.execute(
            "INSERT INTO permissions VALUES (?,?,?) ON CONFLICT(device_id, perm) DO UPDATE SET allowed=excluded.allowed",
            (fp, perm, int(allowed)),
        )
        self.record_event(fp, "permission", detail=f"{perm}={'on' if allowed else 'off'}")

    def permissions(self, fp: str) -> dict[str, bool]:
        got = {
            r["perm"]: bool(r["allowed"])
            for r in self.db.query("SELECT perm, allowed FROM permissions WHERE device_id=?", (fp,))
        }
        return {p: got.get(p, False) for p in PERMISSIONS}

    def has_permission(self, fp: str, perm: str) -> bool:
        """False for unknown devices, blocked devices, unknown permission names, or anything not granted."""
        if perm not in PERMISSIONS:
            return False
        rows = self.db.query(
            """SELECT p.allowed FROM devices d JOIN permissions p ON p.device_id=d.device_id
                                WHERE d.device_id=? AND p.perm=? AND d.blocked=0""",
            (fp, perm),
        )
        return bool(rows and rows[0]["allowed"])

    # ---- history -------------------------------------------------------------
    def record_event(self, fp: str, event: str, ip: str | None = None, detail: str | None = None) -> None:
        self.db.execute(
            "INSERT INTO connection_history (device_id, ts, event, ip, detail) VALUES (?,?,?,?,?)",
            (fp, int(time.time()), event, ip, detail),
        )

    def history(self, fp: str, limit: int = 100) -> _List[dict]:
        rows = self.db.query(
            "SELECT ts, event, ip, detail FROM connection_history WHERE device_id=? ORDER BY id DESC LIMIT ?",
            (fp, max(1, min(limit, 1000))),
        )
        return [dict(r) for r in rows]

    # ---- migration from the Phase 4 JSON store -------------------------------
    def import_legacy_json(self, path: Path) -> int:
        path = Path(path)
        if not path.exists():
            return 0
        data = json.loads(path.read_text(encoding="utf-8"))["devices"]
        n = 0
        for fp, d in data.items():
            if fingerprint_pem(d["pem"]) != fp:
                raise DeviceError(f"legacy entry {fp[:12]} has a mismatched certificate")
        for fp, d in data.items():
            self.add(d, d["pem"].encode())
            if d.get("blocked"):
                self.set_blocked(fp, True)
            n += 1
        path.rename(path.with_suffix(".json.imported"))
        return n
