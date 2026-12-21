"""File transfer over an authenticated Session: offer/accept, windowed chunks, SHA-256, resume, folders, atomic finalize.

Wire (see docs/NETWORK_PROTOCOL.md):
  sender   file_offer     {transfer_id, name, size, rel_path?, resumable?}
  sender   file_resume    {transfer_id, name, size, rel_path?}
  receiver file_accept    {transfer_id, offset?, partial_sha256?}  | file_reject {transfer_id, reason}
  sender   data frames    [16-byte transfer id][u64 offset][bytes]   (window of unacknowledged chunks)
  receiver file_chunk_ack {transfer_id, offset}                      (offset = bytes received so far)
  sender   file_complete  {transfer_id, size, sha256}
  receiver file_complete  {transfer_id, ok, error?}
  either   file_cancel    {transfer_id, reason}
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
import struct
import threading
import time
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from netbridge.net.protocol import Message
from netbridge.net.session import Session, SessionClosed

from .metadata import classify_file, format_size
from .names import finalize_unique_rel, sanitize_filename, validate_rel_path

if TYPE_CHECKING:
    from netbridge.db.transfers import TransferStore

log = logging.getLogger("netbridge.transfer")
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
HDR = struct.Struct(">16sQ")
MAX_FILE_SIZE = 2**53 - 1  # JSON-safe integer
PARTIAL_DIR = ".netbridge-partial"
TRANSFER_TYPES = {
    "file_offer",
    "file_accept",
    "file_reject",
    "file_chunk_ack",
    "file_complete",
    "file_cancel",
    "file_resume",
}
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


class TransferError(Exception):
    pass


def _fail(fut: asyncio.Future, exc: Exception) -> None:
    if not fut.done():
        fut.set_exception(exc)
        fut.exception()  # mark retrieved so an unawaited future does not log noise


class TransferRejected(TransferError):
    pass


class TransferCancelled(TransferError):
    pass


class _PauseInterrupt(Exception):
    pass


@dataclass
class TransferState:
    transfer_id: str
    name: str
    size: int
    direction: str  # "send" | "receive"
    peer_id: str = ""
    state: str = "pending"  # queued, pending, active, paused, done, failed, cancelled, rejected, duplicate_skipped
    bytes_done: int = 0
    error: str = ""
    path: str = ""  # final path on the receiver (or source path on sender)
    rel_path: str = ""  # sanitized POSIX relative path inside download_dir (for folder sends)
    resumable: bool = False
    sha256: str = ""
    duration_ms: int = 0
    peak_speed: float = 0.0
    started: float = field(default_factory=time.monotonic)
    _samples: list = field(default_factory=list)

    def note(self) -> None:
        now = time.monotonic()
        self._samples.append((now, self.bytes_done))
        while len(self._samples) > 2 and now - self._samples[0][0] > 3.0:
            self._samples.pop(0)
        cur_speed = self.speed
        if cur_speed > self.peak_speed:
            self.peak_speed = cur_speed

    @property
    def speed(self) -> float:  # bytes per second over the last ~3 s
        if len(self._samples) < 2:
            return 0.0
        (t0, b0), (t1, b1) = self._samples[0], self._samples[-1]
        return (b1 - b0) / (t1 - t0) if t1 > t0 else 0.0

    @property
    def avg_speed(self) -> float:
        if self.duration_ms > 0:
            return self.bytes_done * 1000.0 / self.duration_ms
        elapsed = time.monotonic() - self.started
        return self.bytes_done / elapsed if elapsed > 0 else 0.0

    @property
    def eta(self) -> float | None:
        s = self.speed
        return (self.size - self.bytes_done) / s if s > 0 else None

    @property
    def file_type(self) -> str:
        return classify_file(self.name)[0]

    @property
    def mime_type(self) -> str:
        return classify_file(self.name)[1]

    @property
    def size_human(self) -> str:
        return format_size(self.size)


@dataclass
class _In:
    st: TransferState
    tmp: Path
    fh: Any
    hasher: Any
    expected: int = 0
    rel_segments: tuple[str, ...] = ()
    resumable: bool = False
    meta_path: Path | None = None
    lock: threading.Lock = field(default_factory=threading.Lock)
    closed: bool = False


@dataclass
class _Out:
    st: TransferState
    accepted: asyncio.Future
    done: asyncio.Future
    acked: int = 0
    ack_event: asyncio.Event = field(default_factory=asyncio.Event)
    accept_data: dict[str, Any] = field(default_factory=dict)
    paused: bool = False
    pause_event: asyncio.Event = field(default_factory=asyncio.Event)
    cancelled: str | None = None
    error: str | None = None

    def __post_init__(self) -> None:
        self.pause_event.set()


Decide = Callable[[dict], Awaitable[bool]]


def _hash_prefix(path: Path, length: int) -> tuple[str, Any]:
    """Read exactly `length` bytes from `path` in chunks and return (hex_digest, live_hasher)."""
    h = hashlib.sha256()
    remaining = length
    with open(path, "rb") as fh:
        while remaining > 0:
            chunk = fh.read(min(256 * 1024, remaining))
            if not chunk:
                raise OSError("unexpected end of file while hashing prefix")
            h.update(chunk)
            remaining -= len(chunk)
    return h.hexdigest(), h


def _hash_file(path: Path) -> str:
    """Compute SHA-256 of `path` in bounded 256 KiB chunks."""
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(256 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


class _BandwidthLimiter:
    """Async token-bucket byte rate limiter shared by outgoing transfers on a TransferManager."""

    def __init__(self, limit_bps: int = 0):
        self.limit_bps = max(0, int(limit_bps))
        self._tokens = 0.0
        self._last = time.monotonic()
        self._lock = asyncio.Lock()

    def set_limit(self, limit_bps: int) -> None:
        self.limit_bps = max(0, int(limit_bps))
        self._tokens = 0.0
        self._last = time.monotonic()

    async def acquire(self, nbytes: int, stop_check: Callable[[], None] | None = None) -> None:
        if self.limit_bps <= 0 or nbytes <= 0:
            return
        async with self._lock:
            while self.limit_bps > 0:
                if stop_check is not None:
                    stop_check()
                now = time.monotonic()
                elapsed = max(0.0, now - self._last)
                self._last = now
                cap = max(float(self.limit_bps) * 0.25, float(nbytes))
                self._tokens = min(cap, self._tokens + elapsed * self.limit_bps)
                if self._tokens >= nbytes:
                    self._tokens -= nbytes
                    return
                need = (nbytes - self._tokens) / self.limit_bps
                await asyncio.sleep(min(need, 0.1))


def _write_meta(meta_path: Path, payload: dict[str, Any]) -> None:
    fd = os.open(meta_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(payload, f, separators=(",", ":"))


class TransferManager:
    """One per Session. Wire it with session.run(mgr.on_message, mgr.on_data)."""

    def __init__(
        self,
        session: Session,
        download_dir: Path,
        decide: Decide,
        *,
        allowed: Callable[[], bool] | None = None,
        chunk_size: int = 256 * 1024,
        window_chunks: int = 16,
        reserve_bytes: int = 0,
        max_incoming: int = 8,
        offer_timeout: float = 120.0,
        free_space: Callable[[Path], int] | None = None,
        on_update: Callable[[TransferState], None] | None = None,
        store: TransferStore | None = None,
        allow_resume: bool = True,
        bandwidth_limit_bps: int = 0,
        skip_duplicates: bool = False,
    ):
        if not 1024 <= chunk_size <= 4 * 1024 * 1024:
            raise ValueError("chunk_size must be between 1 KiB and 4 MiB")
        self.s, self.dir, self.decide = session, Path(download_dir), decide
        self.allowed = allowed or (lambda: True)
        self.chunk_size, self.window = chunk_size, window_chunks
        self.reserve, self.max_incoming, self.offer_timeout = reserve_bytes, max_incoming, offer_timeout
        self.free_space = free_space or (lambda p: shutil.disk_usage(p).free)
        self.on_update = on_update
        self.store = store
        self.allow_resume = allow_resume
        self.skip_duplicates = skip_duplicates
        self._limiter = _BandwidthLimiter(bandwidth_limit_bps)
        self._in: dict[str, _In] = {}
        self._pending_in: set[str] = set()
        self._out: dict[str, _Out] = {}
        self.history: list[TransferState] = []
        self._tasks: set[asyncio.Task] = set()

    @property
    def bandwidth_limit_bps(self) -> int:
        return self._limiter.limit_bps

    def set_bandwidth_limit(self, bps: int) -> None:
        self._limiter.set_limit(bps)

    def set_chunk_size(self, chunk_size: int) -> None:
        if not 1024 <= chunk_size <= 4 * 1024 * 1024:
            raise ValueError("chunk_size must be between 1 KiB and 4 MiB")
        self.chunk_size = chunk_size

    # ---- helpers ------------------------------------------------------------
    def _update(self, st: TransferState) -> None:
        st.note()
        if self.store is not None:
            self.store.upsert(st)
        if self.on_update:
            self.on_update(st)

    def _finish(self, st: TransferState, state: str, error: str = "") -> None:
        st.duration_ms = max(st.duration_ms, int((time.monotonic() - st.started) * 1000))
        st.state, st.error = state, error
        self.history.append(st)
        self._update(st)

    def _partial_dir(self) -> Path:
        d = self.dir / PARTIAL_DIR
        self.dir.mkdir(parents=True, exist_ok=True)
        if d.is_symlink() or (d.exists() and not d.is_dir()):
            raise TransferError("partial directory is not a plain directory")
        d.mkdir(mode=0o700, exist_ok=True)
        return d

    async def _safe_send(self, type_: str, body: dict) -> None:
        try:
            await self.s.send(type_, body)
        except (SessionClosed, ConnectionError, OSError):
            pass

    @staticmethod
    def _cleanup_in_files(i: _In, *, keep_partial: bool) -> None:
        try:
            with i.lock:
                i.closed = True
                if keep_partial:
                    i.fh.flush()
                    os.fsync(i.fh.fileno())
                i.fh.close()
        finally:
            if not keep_partial:
                i.tmp.unlink(missing_ok=True)
                if i.meta_path is not None:
                    i.meta_path.unlink(missing_ok=True)

    # ---- dispatch -------------------------------------------------------------
    async def on_message(self, _session, msg: Message) -> None:
        t = msg.type
        if t == "file_offer":
            task = asyncio.create_task(self._handle_offer(msg.body))  # must not block the read loop
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
        elif t == "file_resume":
            task = asyncio.create_task(self._handle_resume(msg.body))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
        elif t == "file_accept":
            o = self._out.get(str(msg.body.get("transfer_id")))
            if o and not o.accepted.done():
                o.accept_data = dict(msg.body)
                o.accepted.set_result(True)
        elif t == "file_reject":
            o = self._out.get(str(msg.body.get("transfer_id")))
            if o and not o.accepted.done():
                _fail(o.accepted, TransferRejected(str(msg.body.get("reason", "rejected"))))
        elif t == "file_chunk_ack":
            o = self._out.get(str(msg.body.get("transfer_id")))
            off = msg.body.get("offset")
            if o and isinstance(off, int) and not isinstance(off, bool) and o.acked <= off <= o.st.size:
                o.acked = off
                o.ack_event.set()
        elif t == "file_complete":
            await self._on_complete(msg.body)
        elif t == "file_cancel":
            await self._on_cancel(msg.body)

    async def on_data(self, _session, payload: bytes) -> None:
        if len(payload) < HDR.size:
            return
        tid_b, offset = HDR.unpack_from(payload)
        tid = str(uuid.UUID(bytes=tid_b))
        i = self._in.get(tid)
        if i is None:
            return  # unknown or already finished: ignore
        data = payload[HDR.size :]
        if offset != i.expected:
            await self._abort_in(tid, "protocol_violation", "unexpected offset", notify=True)
            return
        if i.expected + len(data) > i.st.size:
            await self._abort_in(tid, "protocol_violation", "more data than declared", notify=True)
            return
        try:
            await asyncio.to_thread(self._write, i, data)
        except OSError as e:
            await self._abort_in(tid, "storage_error", f"write failed: {e.strerror or e}", notify=True)
            return
        if i.closed or tid not in self._in:
            return
        i.expected += len(data)
        i.st.bytes_done = i.expected
        self._update(i.st)
        await self._safe_send("file_chunk_ack", {"transfer_id": tid, "offset": i.expected})

    @staticmethod
    def _write(i: _In, data: bytes) -> None:
        with i.lock:
            if i.closed:
                return
            i.fh.write(data)
            i.hasher.update(data)

    # ---- receiving ------------------------------------------------------------
    def _parse_offer_common(self, b: dict) -> tuple[str, str, int, tuple[str, ...], str] | None:
        tid, name, size = b.get("transfer_id"), b.get("name"), b.get("size")
        if not (
            isinstance(tid, str)
            and _UUID.match(tid)
            and isinstance(name, str)
            and 0 < len(name) <= 1024
            and isinstance(size, int)
            and not isinstance(size, bool)
            and 0 <= size <= MAX_FILE_SIZE
        ):
            return None
        safe = sanitize_filename(name)
        rel_raw = b.get("rel_path")
        if rel_raw is not None:
            if not isinstance(rel_raw, str) or len(rel_raw) > 1024:
                return None
            try:
                segs = validate_rel_path(rel_raw)
            except ValueError:
                return None
            safe = segs[-1]
            rel_str = "/".join(segs)
        else:
            segs = (safe,)
            rel_str = ""
        return tid, safe, size, segs, rel_str

    async def _handle_offer(self, b: dict) -> None:
        parsed = self._parse_offer_common(b)
        if parsed is None:
            tid = b.get("transfer_id")
            if isinstance(tid, str) and _UUID.match(tid):
                await self._safe_send("file_reject", {"transfer_id": tid, "reason": "invalid_offer"})
            return
        tid, safe, size, segs, rel_str = parsed
        resumable = bool(b.get("resumable") is True and self.allow_resume)

        async def reject(reason: str, state: str = "rejected") -> None:
            st = TransferState(tid, safe, size, "receive", self.s.peer_fp, rel_path=rel_str, resumable=resumable)
            self._finish(st, state, reason)
            await self._safe_send("file_reject", {"transfer_id": tid, "reason": reason})

        if tid in self._in or tid in self._pending_in:
            return
        if not self.allowed():
            return await reject("not_permitted")
        if len(self._in) + len(self._pending_in) >= self.max_incoming:
            return await reject("too_many_transfers")
        offer_sha = b.get("sha256")
        if (
            self.skip_duplicates
            and self.store is not None
            and isinstance(offer_sha, str)
            and _SHA256.match(offer_sha.lower())
        ):
            dup = self.store.find_duplicate(offer_sha.lower(), size, direction="receive", verify_exists=True)
            if dup is not None:
                st = TransferState(
                    tid,
                    safe,
                    size,
                    "receive",
                    self.s.peer_fp,
                    rel_path=rel_str,
                    resumable=resumable,
                    sha256=offer_sha.lower(),
                    path=str(dup.get("local_path") or ""),
                )
                self._finish(st, "duplicate_skipped", "duplicate_file")
                await self._safe_send("file_reject", {"transfer_id": tid, "reason": "duplicate_file"})
                return
        self._pending_in.add(tid)
        try:
            try:
                free = self.free_space(self.dir if self.dir.exists() else self.dir.parent)
            except OSError:
                free = 0
            if size + self.reserve > free:
                return await reject("insufficient_storage")
            info = {
                "transfer_id": tid,
                "name": safe,
                "rel_path": rel_str,
                "size": size,
                "resumable": resumable,
                "resume": False,
                "peer_id": self.s.peer_fp,
                "peer": dict(self.s.peer_info),
            }
            try:
                ok = await asyncio.wait_for(self.decide(info), self.offer_timeout)
            except TimeoutError:
                return await reject("no_response")
            if not ok:
                return await reject("declined")
            try:
                part = self._partial_dir()
                tmp = part / f"{tid}.part"
                fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                fh = os.fdopen(fd, "wb")
                meta_path: Path | None = None
                if resumable:
                    meta_path = part / f"{tid}.meta.json"
                    _write_meta(
                        meta_path,
                        {
                            "transfer_id": tid,
                            "peer_id": self.s.peer_fp,
                            "name": safe,
                            "rel_path": rel_str,
                            "size": size,
                        },
                    )
            except (OSError, TransferError):
                return await reject("storage_error")
            st = TransferState(tid, safe, size, "receive", self.s.peer_fp, "active", rel_path=rel_str, resumable=resumable)
            self._in[tid] = _In(
                st,
                tmp,
                fh,
                hashlib.sha256(),
                rel_segments=segs,
                resumable=resumable,
                meta_path=meta_path,
            )
            self._update(st)
            await self._safe_send("file_accept", {"transfer_id": tid})
        finally:
            self._pending_in.discard(tid)

    async def _handle_resume(self, b: dict) -> None:
        parsed = self._parse_offer_common(b)
        if parsed is None:
            tid = b.get("transfer_id")
            if isinstance(tid, str) and _UUID.match(tid):
                await self._safe_send("file_reject", {"transfer_id": tid, "reason": "invalid_offer"})
            return
        tid, safe, size, segs, rel_str = parsed

        async def reject(reason: str, state: str = "rejected") -> None:
            st = TransferState(tid, safe, size, "receive", self.s.peer_fp, rel_path=rel_str, resumable=True)
            self._finish(st, state, reason)
            await self._safe_send("file_reject", {"transfer_id": tid, "reason": reason})

        if not self.allow_resume:
            return await reject("resume_unavailable")
        if tid in self._in or tid in self._pending_in:
            return
        if not self.allowed():
            return await reject("not_permitted")
        if len(self._in) + len(self._pending_in) >= self.max_incoming:
            return await reject("too_many_transfers")

        self._pending_in.add(tid)
        try:
            try:
                part = self._partial_dir()
            except TransferError:
                return await reject("storage_error")
            tmp = part / f"{tid}.part"
            meta_path = part / f"{tid}.meta.json"
            if (
                not tmp.is_file()
                or tmp.is_symlink()
                or not meta_path.is_file()
                or meta_path.is_symlink()
            ):
                return await reject("resume_unavailable")
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                part_size = tmp.stat().st_size
            except (OSError, json.JSONDecodeError):
                return await reject("resume_unavailable")
            if (
                meta.get("transfer_id") != tid
                or meta.get("peer_id") != self.s.peer_fp
                or meta.get("size") != size
                or part_size > size
            ):
                return await reject("resume_mismatch")

            remaining = size - part_size
            try:
                free = self.free_space(self.dir if self.dir.exists() else self.dir.parent)
            except OSError:
                free = 0
            if remaining + self.reserve > free:
                return await reject("insufficient_storage")

            info = {
                "transfer_id": tid,
                "name": safe,
                "rel_path": rel_str,
                "size": size,
                "offset": part_size,
                "resumable": True,
                "resume": True,
                "peer_id": self.s.peer_fp,
                "peer": dict(self.s.peer_info),
            }
            try:
                ok = await asyncio.wait_for(self.decide(info), self.offer_timeout)
            except TimeoutError:
                return await reject("no_response")
            if not ok:
                return await reject("declined")

            try:
                partial_hex, hasher = await asyncio.to_thread(_hash_prefix, tmp, part_size)
                fh = open(tmp, "r+b")
                fh.seek(part_size)
            except OSError:
                return await reject("storage_error")

            st = TransferState(
                tid,
                safe,
                size,
                "receive",
                self.s.peer_fp,
                "active",
                bytes_done=part_size,
                rel_path=rel_str,
                resumable=True,
            )
            self._in[tid] = _In(
                st,
                tmp,
                fh,
                hasher,
                expected=part_size,
                rel_segments=segs,
                resumable=True,
                meta_path=meta_path,
            )
            self._update(st)
            await self._safe_send(
                "file_accept",
                {"transfer_id": tid, "offset": part_size, "partial_sha256": partial_hex},
            )
        finally:
            self._pending_in.discard(tid)

    async def _abort_in(self, tid: str, reason: str, detail: str = "", notify: bool = False) -> None:
        i = self._in.pop(tid, None)
        if not i:
            return
        self._cleanup_in_files(i, keep_partial=False)
        self._finish(i.st, "cancelled" if reason in ("cancelled", "peer_cancelled") else "failed", detail or reason)
        if notify:
            await self._safe_send("file_cancel", {"transfer_id": tid, "reason": reason})

    async def _finish_in(self, tid: str, b: dict) -> None:
        i = self._in.get(tid)
        if i is None:
            return
        if b.get("size") != i.st.size or i.expected != i.st.size:
            return await self._complete_fail(tid, "size_mismatch")
        digest = b.get("sha256")
        if not isinstance(digest, str) or digest.lower() != i.hasher.hexdigest():
            return await self._complete_fail(tid, "hash_mismatch")
        try:

            def fin():
                with i.lock:
                    i.closed = True
                    i.fh.flush()
                    os.fsync(i.fh.fileno())
                    i.fh.close()
                segs = i.rel_segments or (i.st.name,)
                return finalize_unique_rel(i.tmp, self.dir, segs)

            final = await asyncio.to_thread(fin)
        except OSError as e:
            return await self._complete_fail(tid, f"storage_error: {e.strerror or e}")
        if i.meta_path is not None:
            i.meta_path.unlink(missing_ok=True)
        del self._in[tid]
        i.st.sha256 = i.hasher.hexdigest()
        i.st.path = str(final)
        self._finish(i.st, "done")
        await self._safe_send("file_complete", {"transfer_id": tid, "ok": True})

    async def _complete_fail(self, tid: str, error: str) -> None:
        i = self._in.pop(tid, None)
        if i:
            self._cleanup_in_files(i, keep_partial=False)
            self._finish(i.st, "failed", error)
        await self._safe_send("file_complete", {"transfer_id": tid, "ok": False, "error": error})

    async def _on_complete(self, b: dict) -> None:
        tid = b.get("transfer_id")
        if tid in self._in:  # we are the receiver
            await self._finish_in(tid, b)
        elif tid in self._out:  # we are the sender: final verdict
            o = self._out[tid]
            if not o.done.done():
                if b.get("ok") is True:
                    o.done.set_result(True)
                else:
                    _fail(o.done, TransferError(str(b.get("error", "receiver reported failure"))))

    async def _on_cancel(self, b: dict) -> None:
        tid, reason = b.get("transfer_id"), str(b.get("reason", "cancelled"))[:100]
        if tid in self._in:
            await self._abort_in(tid, "peer_cancelled", reason)
        o = self._out.get(str(tid))
        if o:
            o.cancelled = reason
            o.pause_event.set()
            o.ack_event.set()
            for fut in (o.accepted, o.done):
                _fail(fut, TransferCancelled(reason))

    # ---- user actions -----------------------------------------------------------------
    def pause(self, tid: str) -> bool:
        """Pause an active outgoing transfer in-session."""
        o = self._out.get(str(tid))
        if o and not o.done.done() and not o.paused and o.st.state in ("pending", "active"):
            o.paused = True
            o.pause_event.clear()
            o.st.state = "paused"
            self._update(o.st)
            return True
        return False

    def resume(self, tid: str) -> bool:
        """Resume a paused outgoing transfer in-session."""
        o = self._out.get(str(tid))
        if o and not o.done.done() and o.paused:
            o.paused = False
            o.st.state = "active"
            o.pause_event.set()
            self._update(o.st)
            return True
        return False

    async def cancel(self, tid: str, reason: str = "cancelled") -> bool:
        if tid in self._in:
            await self._abort_in(tid, "cancelled", reason, notify=True)
            return True
        o = self._out.get(str(tid))
        if o and not o.done.done():
            o.cancelled = reason
            o.pause_event.set()
            o.ack_event.set()
            await self._safe_send("file_cancel", {"transfer_id": tid, "reason": reason})
            for fut in (o.accepted, o.done):
                _fail(fut, TransferCancelled(reason))
            return True
        return False

    def abort_all(self, reason: str = "connection lost") -> None:
        """Call when the session ended: keep resumable partials on disk, discard others, and fail outgoing transfers."""
        for tid in list(self._in):
            i = self._in.pop(tid)
            self._cleanup_in_files(i, keep_partial=i.resumable)
            self._finish(i.st, "failed", reason)
        for o in self._out.values():
            o.error = o.error or reason
            o.pause_event.set()
            o.ack_event.set()
            for fut in (o.accepted, o.done):
                _fail(fut, TransferError(reason))

    # ---- sending ------------------------------------------------------------------------
    def _validate_send_path(self, path: str | Path) -> tuple[Path, int]:
        p = Path(path)
        try:
            if not p.is_file():
                raise TransferError("not a regular file")
            size = p.stat().st_size
        except OSError as e:
            raise TransferError(f"cannot read file: {e.strerror or e}") from e
        return p, size

    async def send_file(
        self,
        path: str | Path,
        name: str | None = None,
        *,
        rel_path: str | None = None,
        resumable: bool = False,
        transfer_id: str | None = None,
        skip_duplicates: bool | None = None,
    ) -> TransferState:
        p, size = self._validate_send_path(path)
        if transfer_id is not None:
            if not _UUID.match(transfer_id):
                raise TransferError("invalid transfer_id")
            tid = transfer_id
        else:
            tid = str(uuid.uuid4())
        norm_rel = ""
        if rel_path is not None:
            segs = validate_rel_path(rel_path)
            norm_rel = "/".join(segs)
            display_name = name or segs[-1]
        else:
            display_name = name or p.name
        st = TransferState(
            tid,
            display_name,
            size,
            "send",
            self.s.peer_fp,
            path=str(p),
            rel_path=norm_rel,
            resumable=resumable,
        )
        dedup = self.skip_duplicates if skip_duplicates is None else skip_duplicates
        offer: dict[str, Any] = {"transfer_id": tid, "name": display_name, "size": size}
        if dedup:
            file_sha = await asyncio.to_thread(_hash_file, p)
            st.sha256 = file_sha
            offer["sha256"] = file_sha
            if self.store is not None:
                dup = self.store.find_duplicate(file_sha, size, direction="send", peer_id=self.s.peer_fp)
                if dup is not None:
                    st.bytes_done = size
                    self._finish(st, "duplicate_skipped", "duplicate_file")
                    return st
        if norm_rel:
            offer["rel_path"] = norm_rel
        if resumable:
            offer["resumable"] = True
        return await self._send_common(p, st, "file_offer", offer, is_resume=False)

    async def resume_file(
        self,
        path: str | Path,
        transfer_id: str,
        name: str | None = None,
        *,
        rel_path: str | None = None,
    ) -> TransferState:
        """Resume a previously interrupted resumable transfer on a (new) session."""
        if not _UUID.match(transfer_id):
            raise TransferError("invalid transfer_id")
        p, size = self._validate_send_path(path)
        norm_rel = ""
        if rel_path is not None:
            segs = validate_rel_path(rel_path)
            norm_rel = "/".join(segs)
            display_name = name or segs[-1]
        else:
            display_name = name or p.name
        st = TransferState(
            transfer_id,
            display_name,
            size,
            "send",
            self.s.peer_fp,
            path=str(p),
            rel_path=norm_rel,
            resumable=True,
        )
        body: dict[str, Any] = {"transfer_id": transfer_id, "name": display_name, "size": size}
        if norm_rel:
            body["rel_path"] = norm_rel
        return await self._send_common(p, st, "file_resume", body, is_resume=True)

    async def _send_common(
        self,
        path: Path,
        st: TransferState,
        msg_type: str,
        body: dict[str, Any],
        *,
        is_resume: bool,
    ) -> TransferState:
        tid = st.transfer_id
        loop = asyncio.get_running_loop()
        o = _Out(st, loop.create_future(), loop.create_future())
        self._out[tid] = o
        try:
            await self.s.send(msg_type, body)
            try:
                await asyncio.wait_for(asyncio.shield(o.accepted), self.offer_timeout)
            except TimeoutError:
                await self._safe_send("file_cancel", {"transfer_id": tid, "reason": "no_response"})
                raise TransferError("no response to offer") from None

            start_offset = 0
            seed_hasher = None
            if is_resume:
                off = o.accept_data.get("offset", 0)
                partial_sha = o.accept_data.get("partial_sha256", "")
                if not isinstance(off, int) or isinstance(off, bool) or not 0 <= off <= st.size:
                    await self._safe_send("file_cancel", {"transfer_id": tid, "reason": "resume_mismatch"})
                    raise TransferError("invalid resume offset from receiver")
                if off > 0:
                    try:
                        local_hex, seed_hasher = await asyncio.to_thread(_hash_prefix, path, off)
                    except OSError as e:
                        await self._safe_send("file_cancel", {"transfer_id": tid, "reason": "storage_error"})
                        raise TransferError(f"cannot hash prefix: {e.strerror or e}") from e
                    if not isinstance(partial_sha, str) or local_hex != partial_sha.lower():
                        await self._safe_send("file_cancel", {"transfer_id": tid, "reason": "resume_mismatch"})
                        raise TransferError("local file changed since interruption")
                start_offset = off
                o.acked = off
                st.bytes_done = off

            st.state = "paused" if o.paused else "active"
            self._update(st)
            sha = await self._stream(path, o, start_offset=start_offset, seed_hasher=seed_hasher)
            st.sha256 = sha
            await self.s.send("file_complete", {"transfer_id": tid, "size": st.size, "sha256": sha})
            await asyncio.wait_for(asyncio.shield(o.done), self.offer_timeout)
            self._finish(st, "done")
            return st
        except TransferRejected as e:
            if str(e) == "duplicate_file":
                st.bytes_done = st.size
                self._finish(st, "duplicate_skipped", "duplicate_file")
                return st
            self._finish(st, "rejected", str(e))
            raise
        except TransferCancelled as e:
            self._finish(st, "cancelled", str(e))
            raise
        except (TimeoutError, TransferError, SessionClosed, ConnectionError, OSError) as e:
            if st.state not in ("done", "cancelled", "rejected", "failed"):
                self._finish(st, "failed", str(e) or type(e).__name__)
            if isinstance(e, TransferError):
                raise
            raise TransferError(str(e) or type(e).__name__) from e
        finally:
            self._out.pop(tid, None)

    async def send_folder(
        self,
        folder: str | Path,
        *,
        resumable: bool = False,
        max_concurrent: int = 2,
    ) -> list[TransferState]:
        """Recursively send all regular files in `folder` while preserving relative paths."""
        from .queue import TransferQueue

        q = TransferQueue(self, max_concurrent=max_concurrent)
        q.enqueue_folder(folder, resumable=resumable)
        return await q.wait_all()

    async def send_many(
        self,
        paths: Sequence[str | Path],
        *,
        resumable: bool = False,
        max_concurrent: int = 2,
    ) -> list[TransferState]:
        """Send multiple files and/or folders using a bounded-concurrency queue."""
        from .queue import TransferQueue

        q = TransferQueue(self, max_concurrent=max_concurrent)
        q.enqueue_many(paths, resumable=resumable)
        return await q.wait_all()

    async def _stream(
        self,
        path: Path,
        o: _Out,
        *,
        start_offset: int = 0,
        seed_hasher: Any = None,
    ) -> str:
        st = o.st
        h = seed_hasher if seed_hasher is not None else hashlib.sha256()
        tid_b = uuid.UUID(st.transfer_id).bytes
        offset = start_offset
        fh = await asyncio.to_thread(open, path, "rb")
        try:
            if start_offset > 0:
                await asyncio.to_thread(fh.seek, start_offset)
            while True:
                if o.error:
                    raise TransferError(o.error)
                if o.cancelled:
                    raise TransferCancelled(o.cancelled)
                while o.paused:
                    await o.pause_event.wait()
                    if o.error:
                        raise TransferError(o.error)
                    if o.cancelled:
                        raise TransferCancelled(o.cancelled)
                while offset - o.acked >= self.window * self.chunk_size:  # flow control
                    if o.paused:
                        break
                    o.ack_event.clear()
                    if o.error:
                        raise TransferError(o.error)
                    if o.cancelled:
                        raise TransferCancelled(o.cancelled)
                    try:
                        await asyncio.wait_for(o.ack_event.wait(), self.offer_timeout)
                    except TimeoutError:
                        if o.paused:
                            break
                        raise TransferError("receiver stopped acknowledging data") from None
                if o.paused:
                    continue
                chunk = await asyncio.to_thread(fh.read, self.chunk_size)
                if not chunk:
                    break
                if self._limiter.limit_bps > 0:
                    def _stop_check() -> None:
                        if o.error:
                            raise TransferError(o.error)
                        if o.cancelled:
                            raise TransferCancelled(o.cancelled)
                        if o.paused:
                            raise _PauseInterrupt()

                    try:
                        await self._limiter.acquire(len(chunk), stop_check=_stop_check)
                    except _PauseInterrupt:
                        await asyncio.to_thread(fh.seek, offset)
                        continue
                h.update(chunk)
                await self.s.send_data(HDR.pack(tid_b, offset) + chunk)
                offset += len(chunk)
                st.bytes_done = offset
                self._update(st)
        finally:
            await asyncio.to_thread(fh.close)
        if offset != st.size:
            raise TransferError("file changed while sending")
        return h.hexdigest()
