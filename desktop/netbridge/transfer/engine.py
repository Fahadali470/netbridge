"""File transfer over an authenticated Session: offer/accept, windowed chunks, SHA-256, atomic finalize.

Wire (see docs/NETWORK_PROTOCOL.md):
  sender   file_offer   {transfer_id, name, size}
  receiver file_accept  {transfer_id}                | file_reject {transfer_id, reason}
  sender   data frames  [16-byte transfer id][u64 offset][bytes]   (window of unacknowledged chunks)
  receiver file_chunk_ack {transfer_id, offset}      (offset = bytes received so far)
  sender   file_complete {transfer_id, size, sha256}
  receiver file_complete {transfer_id, ok, error?}
  either   file_cancel  {transfer_id, reason}
Resume after an interrupted connection is not implemented yet: partial files are deleted.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import shutil
import struct
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from netbridge.net.protocol import Message
from netbridge.net.session import Session, SessionClosed

from .names import finalize_unique, sanitize_filename

log = logging.getLogger("netbridge.transfer")
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
HDR = struct.Struct(">16sQ")
MAX_FILE_SIZE = 2**53 - 1  # JSON-safe integer
PARTIAL_DIR = ".netbridge-partial"
TRANSFER_TYPES = {"file_offer", "file_accept", "file_reject", "file_chunk_ack", "file_complete", "file_cancel"}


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


@dataclass
class TransferState:
    transfer_id: str
    name: str
    size: int
    direction: str  # "send" | "receive"
    peer_id: str = ""
    state: str = "pending"  # pending, active, done, failed, cancelled, rejected
    bytes_done: int = 0
    error: str = ""
    path: str = ""  # final path on the receiver
    started: float = field(default_factory=time.monotonic)
    _samples: list = field(default_factory=list)

    def note(self) -> None:
        now = time.monotonic()
        self._samples.append((now, self.bytes_done))
        while len(self._samples) > 2 and now - self._samples[0][0] > 3.0:
            self._samples.pop(0)

    @property
    def speed(self) -> float:  # bytes per second over the last ~3 s
        if len(self._samples) < 2:
            return 0.0
        (t0, b0), (t1, b1) = self._samples[0], self._samples[-1]
        return (b1 - b0) / (t1 - t0) if t1 > t0 else 0.0

    @property
    def eta(self) -> float | None:
        s = self.speed
        return (self.size - self.bytes_done) / s if s > 0 else None


@dataclass
class _In:
    st: TransferState
    tmp: Path
    fh: Any
    hasher: Any
    expected: int = 0


@dataclass
class _Out:
    st: TransferState
    accepted: asyncio.Future
    done: asyncio.Future
    acked: int = 0
    ack_event: asyncio.Event = field(default_factory=asyncio.Event)
    cancelled: str | None = None
    error: str | None = None


Decide = Callable[[dict], Awaitable[bool]]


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
    ):
        if not 1024 <= chunk_size <= 4 * 1024 * 1024:
            raise ValueError("chunk_size must be between 1 KiB and 4 MiB")
        self.s, self.dir, self.decide = session, Path(download_dir), decide
        self.allowed = allowed or (lambda: True)
        self.chunk_size, self.window = chunk_size, window_chunks
        self.reserve, self.max_incoming, self.offer_timeout = reserve_bytes, max_incoming, offer_timeout
        self.free_space = free_space or (lambda p: shutil.disk_usage(p).free)
        self.on_update = on_update
        self._in: dict[str, _In] = {}
        self._pending_in: set[str] = set()
        self._out: dict[str, _Out] = {}
        self.history: list[TransferState] = []
        self._tasks: set[asyncio.Task] = set()

    # ---- helpers ------------------------------------------------------------
    def _update(self, st: TransferState) -> None:
        st.note()
        if self.on_update:
            self.on_update(st)

    def _finish(self, st: TransferState, state: str, error: str = "") -> None:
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

    # ---- dispatch -------------------------------------------------------------
    async def on_message(self, _session, msg: Message) -> None:
        t = msg.type
        if t == "file_offer":
            task = asyncio.create_task(self._handle_offer(msg.body))  # must not block the read loop
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
        elif t == "file_accept":
            o = self._out.get(str(msg.body.get("transfer_id")))
            if o and not o.accepted.done():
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
        i.expected += len(data)
        i.st.bytes_done = i.expected
        self._update(i.st)
        await self._safe_send("file_chunk_ack", {"transfer_id": tid, "offset": i.expected})

    @staticmethod
    def _write(i: _In, data: bytes) -> None:
        i.fh.write(data)
        i.hasher.update(data)

    # ---- receiving ----------------------------------------------------------------
    async def _handle_offer(self, b: dict) -> None:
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
            if isinstance(tid, str) and _UUID.match(tid):
                await self._safe_send("file_reject", {"transfer_id": tid, "reason": "invalid_offer"})
            return

        async def reject(reason: str, state="rejected") -> None:
            st = TransferState(tid, sanitize_filename(name), size, "receive", self.s.peer_fp)
            self._finish(st, state, reason)
            await self._safe_send("file_reject", {"transfer_id": tid, "reason": reason})

        if tid in self._in or tid in self._pending_in:
            return
        if not self.allowed():
            return await reject("not_permitted")
        if len(self._in) + len(self._pending_in) >= self.max_incoming:
            return await reject("too_many_transfers")
        safe = sanitize_filename(name)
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
                "size": size,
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
            except (OSError, TransferError):
                return await reject("storage_error")
            st = TransferState(tid, safe, size, "receive", self.s.peer_fp, "active")
            self._in[tid] = _In(st, tmp, fh, hashlib.sha256())
            self._update(st)
            await self._safe_send("file_accept", {"transfer_id": tid})
        finally:
            self._pending_in.discard(tid)

    async def _abort_in(self, tid: str, reason: str, detail: str = "", notify: bool = False) -> None:
        i = self._in.pop(tid, None)
        if not i:
            return
        try:
            i.fh.close()
        finally:
            i.tmp.unlink(missing_ok=True)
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
                i.fh.flush()
                os.fsync(i.fh.fileno())
                i.fh.close()
                return finalize_unique(i.tmp, self.dir, i.st.name)

            final = await asyncio.to_thread(fin)
        except OSError as e:
            return await self._complete_fail(tid, f"storage_error: {e.strerror or e}")
        del self._in[tid]
        i.st.path = str(final)
        self._finish(i.st, "done")
        await self._safe_send("file_complete", {"transfer_id": tid, "ok": True})

    async def _complete_fail(self, tid: str, error: str) -> None:
        i = self._in.pop(tid, None)
        if i:
            try:
                i.fh.close()
            finally:
                i.tmp.unlink(missing_ok=True)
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
            o.ack_event.set()
            for fut in (o.accepted, o.done):
                _fail(fut, TransferCancelled(reason))

    # ---- user actions -----------------------------------------------------------------
    async def cancel(self, tid: str, reason: str = "cancelled") -> bool:
        if tid in self._in:
            await self._abort_in(tid, "cancelled", reason, notify=True)
            return True
        o = self._out.get(str(tid))
        if o and not o.done.done():
            o.cancelled = reason
            o.ack_event.set()
            await self._safe_send("file_cancel", {"transfer_id": tid, "reason": reason})
            for fut in (o.accepted, o.done):
                _fail(fut, TransferCancelled(reason))
            return True
        return False

    def abort_all(self, reason: str = "connection lost") -> None:
        """Call when the session ended: discard partial files and fail outgoing transfers."""
        for tid in list(self._in):
            i = self._in.pop(tid)
            try:
                i.fh.close()
            finally:
                i.tmp.unlink(missing_ok=True)
            self._finish(i.st, "failed", reason)
        for o in self._out.values():
            o.error = o.error or reason
            o.ack_event.set()
            for fut in (o.accepted, o.done):
                _fail(fut, TransferError(reason))

    # ---- sending ------------------------------------------------------------------------
    async def send_file(self, path: str | Path, name: str | None = None) -> TransferState:
        path = Path(path)
        try:
            size = path.stat().st_size
            if not path.is_file():
                raise TransferError("not a regular file")
        except OSError as e:
            raise TransferError(f"cannot read file: {e.strerror or e}") from e
        tid = str(uuid.uuid4())
        st = TransferState(tid, name or path.name, size, "send", self.s.peer_fp)
        loop = asyncio.get_running_loop()
        o = _Out(st, loop.create_future(), loop.create_future())
        self._out[tid] = o
        try:
            await self.s.send("file_offer", {"transfer_id": tid, "name": st.name, "size": size})
            try:
                await asyncio.wait_for(asyncio.shield(o.accepted), self.offer_timeout)
            except TimeoutError:
                await self._safe_send("file_cancel", {"transfer_id": tid, "reason": "no_response"})
                raise TransferError("no response to offer") from None
            st.state = "active"
            self._update(st)
            sha = await self._stream(path, o)
            await self.s.send("file_complete", {"transfer_id": tid, "size": size, "sha256": sha})
            await asyncio.wait_for(asyncio.shield(o.done), self.offer_timeout)
            self._finish(st, "done")
            return st
        except TransferRejected as e:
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

    async def _stream(self, path: Path, o: _Out) -> str:
        st, h = o.st, hashlib.sha256()
        tid_b = uuid.UUID(st.transfer_id).bytes
        offset = 0
        fh = await asyncio.to_thread(open, path, "rb")
        try:
            while True:
                if o.error:
                    raise TransferError(o.error)
                if o.cancelled:
                    raise TransferCancelled(o.cancelled)
                while offset - o.acked >= self.window * self.chunk_size:  # flow control
                    o.ack_event.clear()
                    if o.error:
                        raise TransferError(o.error)
                    if o.cancelled:
                        raise TransferCancelled(o.cancelled)
                    try:
                        await asyncio.wait_for(o.ack_event.wait(), self.offer_timeout)
                    except TimeoutError:
                        raise TransferError("receiver stopped acknowledging data") from None
                chunk = await asyncio.to_thread(fh.read, self.chunk_size)
                if not chunk:
                    break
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
