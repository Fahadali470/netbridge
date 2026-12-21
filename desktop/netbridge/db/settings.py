"""Persistent key-value application settings stored in SQLite."""

from __future__ import annotations

from pathlib import Path

from .database import Database

DEFAULT_DOWNLOAD_DIR = Path("~/NetBridge").expanduser()
DEFAULT_CHUNK_SIZE = 256 * 1024
MIN_CHUNK_SIZE = 1024
MAX_CHUNK_SIZE = 4 * 1024 * 1024


class SettingsStore:
    def __init__(self, db: Database):
        self.db = db

    def get(self, key: str, default: str | None = None) -> str | None:
        rows = self.db.query("SELECT value FROM settings WHERE key=?", (key,))
        return rows[0]["value"] if rows else default

    def set(self, key: str, value: str) -> None:
        if not key or "\x00" in key:
            raise ValueError("invalid setting key")
        self.db.execute(
            "INSERT INTO settings (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )

    def delete(self, key: str) -> bool:
        return self.db.execute("DELETE FROM settings WHERE key=?", (key,)).rowcount > 0

    def all(self) -> dict[str, str]:
        return {r["key"]: r["value"] for r in self.db.query("SELECT key, value FROM settings ORDER BY key")}

    def download_dir(self, default: Path | None = None) -> Path:
        raw = self.get("download_dir")
        if raw:
            return Path(raw).expanduser()
        return (default or DEFAULT_DOWNLOAD_DIR).expanduser()

    def set_download_dir(self, path: str | Path) -> Path:
        text = str(path).strip()
        if not text or "\x00" in text:
            raise ValueError("invalid download directory")
        resolved = Path(text).expanduser()
        self.set("download_dir", str(resolved))
        return resolved

    def chunk_size(self) -> int:
        raw = self.get("chunk_size")
        if raw is None:
            return DEFAULT_CHUNK_SIZE
        try:
            val = int(raw)
        except ValueError:
            return DEFAULT_CHUNK_SIZE
        return val if MIN_CHUNK_SIZE <= val <= MAX_CHUNK_SIZE else DEFAULT_CHUNK_SIZE

    def set_chunk_size(self, size: int) -> int:
        if not MIN_CHUNK_SIZE <= int(size) <= MAX_CHUNK_SIZE:
            raise ValueError(f"chunk_size must be between {MIN_CHUNK_SIZE} and {MAX_CHUNK_SIZE}")
        self.set("chunk_size", str(int(size)))
        return int(size)

    def bandwidth_limit_bps(self) -> int:
        raw = self.get("bandwidth_limit_bps")
        if raw is None:
            return 0
        try:
            return max(0, int(raw))
        except ValueError:
            return 0

    def set_bandwidth_limit_bps(self, bps: int) -> int:
        val = max(0, int(bps))
        self.set("bandwidth_limit_bps", str(val))
        return val

    def skip_duplicates(self) -> bool:
        return self.get("skip_duplicates", "0") == "1"

    def set_skip_duplicates(self, enabled: bool) -> None:
        self.set("skip_duplicates", "1" if enabled else "0")

    def max_retries(self) -> int:
        raw = self.get("max_retries")
        if raw is None:
            return 2
        try:
            return max(0, min(10, int(raw)))
        except ValueError:
            return 2

    def set_max_retries(self, retries: int) -> int:
        val = max(0, min(10, int(retries)))
        self.set("max_retries", str(val))
        return val

    def clipboard_auto_sync(self) -> bool:
        return self.get("clipboard_auto_sync", "1") == "1"

    def set_clipboard_auto_sync(self, enabled: bool) -> None:
        self.set("clipboard_auto_sync", "1" if enabled else "0")

    def clipboard_max_bytes(self) -> int:
        raw = self.get("clipboard_max_bytes")
        if raw is None:
            return 64 * 1024
        try:
            val = int(raw)
        except ValueError:
            return 64 * 1024
        return val if 1024 <= val <= 512 * 1024 else 64 * 1024

    def set_clipboard_max_bytes(self, max_bytes: int) -> int:
        val = int(max_bytes)
        if not 1024 <= val <= 512 * 1024:
            raise ValueError("clipboard_max_bytes must be between 1024 and 524288")
        self.set("clipboard_max_bytes", str(val))
        return val

    def clipboard_block_sensitive(self) -> bool:
        return self.get("clipboard_block_sensitive", "1") == "1"

    def set_clipboard_block_sensitive(self, enabled: bool) -> None:
        self.set("clipboard_block_sensitive", "1" if enabled else "0")

    def clipboard_save_history(self) -> bool:
        return self.get("clipboard_save_history", "1") == "1"

    def set_clipboard_save_history(self, enabled: bool) -> None:
        self.set("clipboard_save_history", "1" if enabled else "0")

    def info_sharing_prefs(self) -> dict[str, bool]:
        defaults = {
            "battery": True,
            "storage": True,
            "os": True,
            "name": True,
            "app_version": True,
            "connectivity": True,
        }
        return {k: self.get(f"share_info_{k}", "1" if v else "0") == "1" for k, v in defaults.items()}

    def set_info_sharing_pref(self, field: str, enabled: bool) -> None:
        if field not in ("battery", "storage", "os", "name", "app_version", "connectivity"):
            raise ValueError(f"unsupported info field: {field}")
        self.set(f"share_info_{field}", "1" if enabled else "0")

    def allow_remote_notify(self) -> bool:
        return self.get("allow_remote_notify", "1") == "1"

    def set_allow_remote_notify(self, enabled: bool) -> None:
        self.set("allow_remote_notify", "1" if enabled else "0")

    def notification_event_prefs(self) -> dict[str, bool]:
        keys = (
            "new_device",
            "pairing_request",
            "device_disconnected",
            "device_reconnected",
            "transfer_done",
            "transfer_failed",
            "clipboard_synced",
            "security_alert",
            "remote_alert",
        )
        return {k: self.get(f"notify_event_{k}", "1") == "1" for k in keys}

    def is_notification_event_enabled(self, event_key: str) -> bool:
        return self.get("notifications_enabled", "1") == "1" and self.get(f"notify_event_{event_key}", "1") == "1"

    def set_notification_event_pref(self, event_key: str, enabled: bool) -> None:
        valid = {
            "new_device",
            "pairing_request",
            "device_disconnected",
            "device_reconnected",
            "transfer_done",
            "transfer_failed",
            "clipboard_synced",
            "security_alert",
            "remote_alert",
        }
        if event_key not in valid:
            raise ValueError(f"unknown notification event: {event_key}")
        self.set(f"notify_event_{event_key}", "1" if enabled else "0")
