"""Clipboard synchronization engine: validation, sensitive-content guard, duplicate & loop prevention."""

from __future__ import annotations

import hashlib
import re
import time
import uuid
from collections import deque
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from netbridge.db.clipboard import ClipboardStore

_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")

_SENSITIVE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("private_key", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
    ("jwt_token", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")),
    ("api_token", re.compile(r"\b(?:sk_live_|sk_test_|ghp_|gho_|github_pat_|glpat-|xox[baprs]-|AIza[0-9A-Za-z_-]{20,})[A-Za-z0-9_-]*")),
    ("secret_assignment", re.compile(r"(?i)\b(?:password|passwd|passphrase|secret|api_key|access_token|private_key)\s*[:=]\s*\S+")),
)


class ClipboardError(Exception):
    pass


def is_sensitive_text(text: str) -> tuple[bool, str]:
    """Detect common secrets/credentials that should not auto-sync or enter plaintext history."""
    for reason, pat in _SENSITIVE_PATTERNS:
        if pat.search(text):
            return True, reason
    return False, ""


class ClipboardSyncManager:
    """Manages outgoing/incoming clipboard_push messages with loop prevention and size/sensitivity guards."""

    def __init__(
        self,
        own_id: str,
        *,
        store: ClipboardStore | None = None,
        max_bytes: int = 64 * 1024,
        block_sensitive: bool = True,
        save_history: bool = True,
        suppress_ttl: float = 15.0,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.own_id = own_id
        self.store = store
        self.max_bytes = max(1024, min(int(max_bytes), 512 * 1024))
        self.block_sensitive = block_sensitive
        self.save_history = save_history
        self.suppress_ttl = suppress_ttl
        self._clock = clock

        self._last_sent_hash: str = ""
        self._last_local_hash: str = ""
        self._suppressed: dict[str, float] = {}
        self._seen_ids: deque[str] = deque(maxlen=512)

    def _prune_suppressed(self) -> None:
        now = self._clock()
        for h, exp in list(self._suppressed.items()):
            if exp <= now:
                del self._suppressed[h]

    def _is_suppressed(self, digest: str) -> bool:
        self._prune_suppressed()
        return digest in self._suppressed

    def mark_applied(self, text: str) -> str:
        """Record that `text` was written locally from a remote peer so echoing it back is suppressed."""
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        self._last_local_hash = digest
        self._last_sent_hash = digest
        self._suppressed[digest] = self._clock() + self.suppress_ttl
        return digest

    def prepare_outgoing(
        self,
        text: str,
        *,
        sensitive_hint: bool = False,
        manual: bool = False,
    ) -> dict[str, Any] | None:
        if not isinstance(text, str) or not text or not text.strip():
            if manual:
                raise ClipboardError("clipboard text is empty")
            return None
        raw = text.encode("utf-8")
        if len(raw) > self.max_bytes:
            if manual:
                raise ClipboardError(f"clipboard text exceeds {self.max_bytes} bytes limit")
            return None
        sensitive, reason = is_sensitive_text(text)
        sensitive = sensitive or sensitive_hint
        if sensitive and self.block_sensitive:
            if manual:
                raise ClipboardError(f"sensitive content blocked ({reason or 'os_hint'})")
            return None
        if sensitive and not manual:
            # Even if manual sharing of flagged secrets is allowed, never auto-sync sensitive content
            return None

        digest = hashlib.sha256(raw).hexdigest()
        if not manual:
            if digest == self._last_sent_hash or digest == self._last_local_hash or self._is_suppressed(digest):
                return None

        cid = str(uuid.uuid4())
        self._last_sent_hash = digest
        self._last_local_hash = digest
        self._seen_ids.append(cid)
        if self.store is not None and self.save_history and not sensitive:
            self.store.add(text, "send", content_id=cid, origin_id=self.own_id, sha256=digest, sensitive=sensitive)
        return {
            "content_id": cid,
            "text": text,
            "sha256": digest,
            "origin_id": self.own_id,
            "sensitive": sensitive,
            "ts": int(time.time() * 1000),
        }

    def handle_incoming(self, peer_id: str, body: dict[str, Any], *, allowed: bool) -> dict[str, Any] | None:
        if not allowed:
            return None
        cid = body.get("content_id")
        text = body.get("text")
        sha = body.get("sha256")
        origin = body.get("origin_id")
        ts = body.get("ts")
        sensitive_flag = body.get("sensitive", False)
        if not (
            isinstance(cid, str)
            and _UUID.match(cid)
            and isinstance(text, str)
            and text
            and isinstance(sha, str)
            and _HEX64.match(sha.lower())
            and isinstance(origin, str)
            and _HEX64.match(origin.lower())
            and isinstance(ts, int)
            and not isinstance(ts, bool)
            and isinstance(sensitive_flag, bool)
        ):
            return None
        raw = text.encode("utf-8")
        if len(raw) > self.max_bytes:
            return None
        digest = hashlib.sha256(raw).hexdigest()
        if digest != sha.lower():
            return None

        # Loop & duplicate prevention
        if origin.lower() == self.own_id.lower():
            return None
        if cid in self._seen_ids:
            return None
        self._seen_ids.append(cid)

        detected_sensitive, _ = is_sensitive_text(text)
        is_sensitive = sensitive_flag or detected_sensitive
        if is_sensitive and self.block_sensitive:
            return None

        if digest == self._last_local_hash or self._is_suppressed(digest):
            return None

        self.mark_applied(text)
        if self.store is not None and self.save_history and not is_sensitive:
            self.store.add(
                text,
                "receive",
                content_id=cid,
                peer_id=peer_id,
                origin_id=origin.lower(),
                sha256=digest,
                sensitive=is_sensitive,
            )
        return {
            "content_id": cid,
            "peer_id": peer_id,
            "origin_id": origin.lower(),
            "text": text,
            "sha256": digest,
            "size_bytes": len(raw),
            "sensitive": is_sensitive,
            "ts": ts,
        }
