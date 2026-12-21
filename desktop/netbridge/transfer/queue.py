"""Bounded-concurrency, priority-ordered transfer queue with retry and recovery."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from .engine import TransferCancelled, TransferError, TransferManager, TransferRejected, TransferState
from .names import sanitize_filename

if TYPE_CHECKING:
    from netbridge.db.transfers import TransferStore


@dataclass
class QueuedTransfer:
    transfer_id: str
    path: Path
    name: str
    size: int
    rel_path: str | None
    priority: int
    seq: int
    resumable: bool
    resume: bool
    state: TransferState
    future: asyncio.Future[TransferState]
    max_retries: int = 0
    attempts: int = 0
    skip_duplicates: bool | None = None
    paused: bool = False
    cancelled: bool = False
    _active: bool = field(default=False, repr=False)


class TransferQueue:
    """Schedules outgoing file and folder transfers with a concurrency limit, priority ordering, and retries."""

    def __init__(
        self,
        manager: TransferManager,
        *,
        max_concurrent: int = 2,
        max_retries: int = 0,
        retry_delay: float = 0.25,
    ):
        if max_concurrent < 1:
            raise ValueError("max_concurrent must be >= 1")
        self.mgr = manager
        self.max_concurrent = max_concurrent
        self.max_retries = max(0, int(max_retries))
        self.retry_delay = max(0.0, float(retry_delay))
        self._items: dict[str, QueuedTransfer] = {}
        self._seq = 0
        self._wake = asyncio.Event()
        self._workers: list[asyncio.Task[None]] = []
        self._closed = False

    def _ensure_workers(self) -> None:
        if self._closed:
            raise TransferError("transfer queue is closed")
        self._workers = [t for t in self._workers if not t.done()]
        while len(self._workers) < self.max_concurrent:
            self._workers.append(asyncio.create_task(self._worker()))

    def _next_ready(self) -> QueuedTransfer | None:
        candidates = [
            it
            for it in self._items.values()
            if not it._active and not it.paused and not it.cancelled and not it.future.done()
        ]
        if not candidates:
            return None
        candidates.sort(key=lambda it: (-it.priority, it.seq))
        return candidates[0]

    async def _run_once(self, item: QueuedTransfer) -> TransferState:
        if item.resume:
            try:
                return await self.mgr.resume_file(
                    item.path,
                    item.transfer_id,
                    name=item.name,
                    rel_path=item.rel_path,
                )
            except TransferRejected as e:
                if str(e) not in ("resume_unavailable", "resume_mismatch"):
                    raise
                item.resume = False
        return await self.mgr.send_file(
            item.path,
            name=item.name,
            rel_path=item.rel_path,
            resumable=item.resumable,
            transfer_id=item.transfer_id,
            skip_duplicates=item.skip_duplicates,
        )

    async def _worker(self) -> None:
        while not self._closed:
            item = self._next_ready()
            if item is None:
                self._wake.clear()
                if self._closed:
                    return
                if not any(
                    not it._active and not it.paused and not it.cancelled and not it.future.done()
                    for it in self._items.values()
                ):
                    if all(it.future.done() for it in self._items.values()):
                        return
                    await self._wake.wait()
                continue
            item._active = True
            try:
                while True:
                    item.attempts += 1
                    try:
                        st = await self._run_once(item)
                        item.state = st
                        if not item.future.done():
                            item.future.set_result(st)
                        break
                    except (TransferCancelled, TransferRejected) as exc:
                        if not item.future.done():
                            item.future.set_exception(exc)
                            item.future.exception()
                        break
                    except TransferError as exc:
                        if item.cancelled or self._closed or item.attempts > item.max_retries:
                            if not item.future.done():
                                item.future.set_exception(exc)
                                item.future.exception()
                            break
                        if item.resumable:
                            item.resume = True
                        delay = self.retry_delay * (2 ** (item.attempts - 1))
                        if delay > 0:
                            await asyncio.sleep(delay)
            except BaseException as exc:
                if not item.future.done():
                    item.future.set_exception(exc)
                    item.future.exception()
            finally:
                item._active = False
                self._wake.set()

    def enqueue(
        self,
        path: str | Path,
        *,
        name: str | None = None,
        rel_path: str | None = None,
        priority: int = 0,
        resumable: bool = False,
        resume: bool = False,
        transfer_id: str | None = None,
        max_retries: int | None = None,
        skip_duplicates: bool | None = None,
    ) -> QueuedTransfer:
        p = Path(path)
        try:
            if not p.is_file():
                raise TransferError(f"not a regular file: {p}")
            size = p.stat().st_size
        except OSError as e:
            raise TransferError(f"cannot read file {p}: {e.strerror or e}") from e
        tid = transfer_id or str(uuid.uuid4())
        display_name = name or p.name
        st = TransferState(
            tid,
            display_name,
            size,
            "send",
            self.mgr.s.peer_fp,
            state="queued",
            path=str(p),
            rel_path=rel_path or "",
            resumable=resumable or resume,
        )
        self._seq += 1
        loop = asyncio.get_running_loop()
        item = QueuedTransfer(
            transfer_id=tid,
            path=p,
            name=display_name,
            size=size,
            rel_path=rel_path,
            priority=priority,
            seq=self._seq,
            resumable=resumable or resume,
            resume=resume,
            state=st,
            future=loop.create_future(),
            max_retries=self.max_retries if max_retries is None else max(0, int(max_retries)),
            skip_duplicates=skip_duplicates,
        )
        self._items[tid] = item
        self.mgr._update(st)
        self._ensure_workers()
        self._wake.set()
        return item

    def enqueue_folder(
        self,
        folder: str | Path,
        *,
        priority: int = 0,
        resumable: bool = False,
        max_retries: int | None = None,
        skip_duplicates: bool | None = None,
    ) -> list[QueuedTransfer]:
        root = Path(folder)
        if not root.is_dir() or root.is_symlink():
            raise TransferError(f"not a plain directory: {root}")
        root_name = sanitize_filename(root.name)
        files: list[tuple[Path, str]] = []

        def walk(cur: Path) -> None:
            for entry in sorted(cur.iterdir(), key=lambda e: e.name):
                if entry.is_symlink():
                    continue
                if entry.is_dir():
                    walk(entry)
                elif entry.is_file():
                    rel = f"{root_name}/{entry.relative_to(root).as_posix()}"
                    files.append((entry, rel))

        walk(root)
        return [
            self.enqueue(
                p,
                name=p.name,
                rel_path=rel,
                priority=priority,
                resumable=resumable,
                max_retries=max_retries,
                skip_duplicates=skip_duplicates,
            )
            for p, rel in files
        ]

    def enqueue_many(
        self,
        paths: Sequence[str | Path],
        *,
        priority: int = 0,
        resumable: bool = False,
        max_retries: int | None = None,
        skip_duplicates: bool | None = None,
    ) -> list[QueuedTransfer]:
        queued: list[QueuedTransfer] = []
        for raw in paths:
            p = Path(raw)
            if p.is_dir():
                queued.extend(
                    self.enqueue_folder(
                        p,
                        priority=priority,
                        resumable=resumable,
                        max_retries=max_retries,
                        skip_duplicates=skip_duplicates,
                    )
                )
            else:
                queued.append(
                    self.enqueue(
                        p,
                        priority=priority,
                        resumable=resumable,
                        max_retries=max_retries,
                        skip_duplicates=skip_duplicates,
                    )
                )
        return queued

    def recover_interrupted(self, store: TransferStore, *, priority: int = 0) -> list[QueuedTransfer]:
        """Re-enqueue failed resumable outgoing transfers for this session's peer."""
        recovered: list[QueuedTransfer] = []
        for r in store.resumable_pending(self.mgr.s.peer_fp):
            tid = r["transfer_id"]
            if tid in self._items:
                continue
            try:
                recovered.append(
                    self.enqueue(
                        r["local_path"],
                        name=r["name"],
                        rel_path=r["rel_path"] or None,
                        priority=priority,
                        resumable=True,
                        resume=True,
                        transfer_id=tid,
                    )
                )
            except TransferError:
                continue
        return recovered

    def set_priority(self, transfer_id: str, priority: int) -> bool:
        item = self._items.get(transfer_id)
        if item and not item._active and not item.future.done():
            item.priority = priority
            self._wake.set()
            return True
        return False

    def pause(self, transfer_id: str) -> bool:
        item = self._items.get(transfer_id)
        if not item or item.future.done():
            return False
        if item._active:
            return self.mgr.pause(transfer_id)
        if not item.paused:
            item.paused = True
            item.state.state = "paused"
            self.mgr._update(item.state)
            return True
        return False

    def resume(self, transfer_id: str) -> bool:
        item = self._items.get(transfer_id)
        if not item or item.future.done():
            return False
        if item._active:
            return self.mgr.resume(transfer_id)
        if item.paused:
            item.paused = False
            item.state.state = "queued"
            self.mgr._update(item.state)
            self._ensure_workers()
            self._wake.set()
            return True
        return False

    async def cancel(self, transfer_id: str, reason: str = "cancelled") -> bool:
        item = self._items.get(transfer_id)
        if not item or item.future.done():
            return False
        if item._active:
            return await self.mgr.cancel(transfer_id, reason=reason)
        item.cancelled = True
        self.mgr._finish(item.state, "cancelled", reason)
        if not item.future.done():
            item.future.set_exception(TransferCancelled(reason))
            item.future.exception()
        self._wake.set()
        return True

    def items(self) -> list[QueuedTransfer]:
        return list(self._items.values())

    def status(self) -> dict[str, int]:
        counts = {
            "queued": 0,
            "active": 0,
            "paused": 0,
            "done": 0,
            "failed": 0,
            "cancelled": 0,
            "rejected": 0,
            "duplicate_skipped": 0,
        }
        for it in self._items.values():
            st = it.state.state
            counts[st] = counts.get(st, 0) + 1
        return counts

    async def wait_all(self, *, return_exceptions: bool = False) -> list[TransferState]:
        if not self._items:
            return []
        self._ensure_workers()
        self._wake.set()
        futs = [it.future for it in self._items.values()]
        results = await asyncio.gather(*futs, return_exceptions=return_exceptions)
        await asyncio.gather(*self._workers, return_exceptions=True)
        return list(results)

    async def close(self) -> None:
        self._closed = True
        self._wake.set()
        for t in self._workers:
            t.cancel()
        await asyncio.gather(*self._workers, return_exceptions=True)
