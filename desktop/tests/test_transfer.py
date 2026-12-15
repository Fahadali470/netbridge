import asyncio
import errno
import hashlib
import os
import tracemalloc
import uuid
from pathlib import Path

import pytest

from netbridge.net.node import Node
from netbridge.security import identity as idm
from netbridge.transfer.engine import (
    HDR,
    PARTIAL_DIR,
    TransferCancelled,
    TransferError,
    TransferManager,
    TransferRejected,
    TransferState,
)


@pytest.fixture()
def ids(tmp_path):
    return [idm.load_or_create(tmp_path / "id" / n, n) for n in ("a", "b")]


def run(coro, t=60):
    return asyncio.run(asyncio.wait_for(coro, t))


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class Link:
    """A (receiver-side listener) and B (client) connected over real pinned TLS, each with a TransferManager."""

    def __init__(self, ids, tmp, decide_a=None, decide_b=None, kw_a=None, kw_b=None):
        self.ids, self.tmp = ids, tmp
        self.dl_a, self.dl_b = tmp / "dl_a", tmp / "dl_b"
        self.decide_a = decide_a or self._yes
        self.decide_b = decide_b or self._yes
        self.kw_a, self.kw_b = kw_a or {}, kw_b or {}
        self.updates_a, self.updates_b = [], []

    @staticmethod
    async def _yes(info):
        return True

    async def __aenter__(self):
        a, b = self.ids
        self.na, self.nb = Node(a, "A"), Node(b, "B")
        self.na.trust(b.cert_pem)
        self.nb.trust(a.cert_pem)
        ready = asyncio.Event()

        async def on_sess(s):
            self.sa = s
            self.ma = TransferManager(s, self.dl_a, self.decide_a, on_update=self.updates_a.append, **self.kw_a)
            ready.set()
            try:
                await s.run(self.ma.on_message, self.ma.on_data, heartbeat=None)
            finally:
                self.ma.abort_all()

        self.na.on_session = on_sess
        port = await self.na.start("127.0.0.1")
        self.sb = await self.nb.connect("127.0.0.1", port, a.cert_pem)
        self.mb = TransferManager(self.sb, self.dl_b, self.decide_b, on_update=self.updates_b.append, **self.kw_b)
        self.task_b = asyncio.create_task(self._run_b())
        await asyncio.wait_for(ready.wait(), 5)
        return self

    async def _run_b(self):
        try:
            await self.sb.run(self.mb.on_message, self.mb.on_data, heartbeat=None)
        finally:
            self.mb.abort_all()

    async def __aexit__(self, *exc):
        await self.sb.close()
        await asyncio.gather(self.task_b, return_exceptions=True)
        await self.na.stop()

    def partials(self, which="a"):
        d = (self.dl_a if which == "a" else self.dl_b) / PARTIAL_DIR
        return list(d.iterdir()) if d.exists() else []

    def finals(self, which="a"):
        d = self.dl_a if which == "a" else self.dl_b
        return sorted(p.name for p in d.iterdir() if p.is_file()) if d.exists() else []


def mkfile(path: Path, size: int, seed=b"nb") -> Path:
    block = hashlib.sha256(seed).digest() * 32768  # 1 MiB
    with open(path, "wb") as f:
        left = size
        while left > 0:
            f.write(block[: min(left, len(block))])
            left -= len(block)
    return path


def test_send_small_file_integrity_and_progress(ids, tmp_path):
    async def go():
        src = mkfile(tmp_path / "hello.bin", 3 * 1024 * 1024 + 123)
        async with Link(ids, tmp_path, kw_b={"chunk_size": 64 * 1024}) as L:
            st = await L.mb.send_file(src)
            assert st.state == "done" and st.bytes_done == st.size == src.stat().st_size
            assert L.finals() == ["hello.bin"] and sha(L.dl_a / "hello.bin") == sha(src)
            assert not L.partials()
            recv = [u for u in L.updates_a if u.state == "done"][0]
            assert recv.path == str(L.dl_a / "hello.bin") and recv.bytes_done == recv.size
            assert [u.bytes_done for u in L.updates_b if u.state == "active"] == sorted(
                u.bytes_done for u in L.updates_b if u.state == "active"
            )

    run(go())


def test_empty_file_and_both_directions(ids, tmp_path):
    async def go():
        e = tmp_path / "empty.txt"
        e.write_bytes(b"")
        r = mkfile(tmp_path / "reply.dat", 70000)
        async with Link(ids, tmp_path) as L:
            await L.mb.send_file(e)
            await L.ma.send_file(r)  # A (listener) sends back to B
            assert L.finals("a") == ["empty.txt"] and (L.dl_a / "empty.txt").stat().st_size == 0
            assert sha(L.dl_b / "reply.dat") == sha(r)

    run(go())


def test_name_sanitized_on_receive_and_collisions(ids, tmp_path):
    async def go():
        src = mkfile(tmp_path / "x.txt", 1000)
        async with Link(ids, tmp_path) as L:
            await L.mb.send_file(src, name="../../evil.txt")
            await L.mb.send_file(src, name="CON.txt")
            await L.mb.send_file(src)
            await L.mb.send_file(src)
            assert L.finals() == ["_CON.txt", "evil.txt", "x (1).txt", "x.txt"]
            outside = [p for p in tmp_path.rglob("evil.txt")]
            assert outside == [L.dl_a / "evil.txt"]

    run(go())


def test_decline_not_permitted_storage_and_timeout(ids, tmp_path):
    async def go():
        src = mkfile(tmp_path / "f.bin", 5000)

        async def no(info):
            return False

        async with Link(ids, tmp_path, decide_a=no) as L:
            with pytest.raises(TransferRejected, match="declined"):
                await L.mb.send_file(src)
            assert not L.finals() and not L.partials()
        async with Link(ids, tmp_path, kw_a={"allowed": lambda: False}) as L:
            with pytest.raises(TransferRejected, match="not_permitted"):
                await L.mb.send_file(src)
        async with Link(ids, tmp_path, kw_a={"free_space": lambda p: 100}) as L:
            with pytest.raises(TransferRejected, match="insufficient_storage"):
                await L.mb.send_file(src)
        async with Link(ids, tmp_path, kw_a={"reserve_bytes": 10**15}) as L:
            with pytest.raises(TransferRejected, match="insufficient_storage"):
                await L.mb.send_file(src)

        async def never(info):
            await asyncio.sleep(30)

        async with Link(ids, tmp_path, decide_a=never, kw_a={"offer_timeout": 0.3}) as L:
            with pytest.raises(TransferRejected, match="no_response"):
                await L.mb.send_file(src)

    run(go())


def test_large_file_uses_bounded_memory(ids, tmp_path):
    async def go():
        size = 64 * 1024 * 1024
        src = mkfile(tmp_path / "big.bin", size)
        async with Link(ids, tmp_path) as L:
            tracemalloc.start()
            try:
                st = await L.mb.send_file(src)
                peak = tracemalloc.get_traced_memory()[1]
            finally:
                tracemalloc.stop()
            assert st.state == "done" and sha(L.dl_a / "big.bin") == sha(src)
            assert peak < 24 * 1024 * 1024, (
                f"peak python allocations {peak / 1e6:.1f} MB for a {size / 1e6:.0f} MB file"
            )

    run(go(), 120)


def test_receiver_cancels_midway(ids, tmp_path):
    async def go():
        src = mkfile(tmp_path / "c.bin", 8 * 1024 * 1024)
        holder = {}

        def cb(st):
            if st.state == "active" and st.bytes_done > 300_000 and "t" not in holder:
                holder["t"] = asyncio.get_running_loop().create_task(
                    holder["L"].ma.cancel(st.transfer_id, "user_cancelled")
                )

        async with Link(ids, tmp_path, kw_b={"chunk_size": 16 * 1024, "window_chunks": 4}) as L:
            holder["L"] = L
            L.ma.on_update = cb
            with pytest.raises(TransferCancelled):
                await L.mb.send_file(src)
            await holder["t"]
            assert not L.finals() and not L.partials()
            assert L.ma.history[-1].state == "cancelled" and L.mb.history[-1].state == "cancelled"

    run(go())


def test_sender_cancels_midway(ids, tmp_path):
    async def go():
        src = mkfile(tmp_path / "c.bin", 8 * 1024 * 1024)
        holder = {}

        def cb(st):
            if st.state == "active" and st.bytes_done > 300_000 and "t" not in holder:
                holder["t"] = asyncio.get_running_loop().create_task(holder["L"].mb.cancel(st.transfer_id))

        async with Link(ids, tmp_path, kw_b={"chunk_size": 16 * 1024, "window_chunks": 4}) as L:
            holder["L"] = L
            L.mb.on_update = cb
            with pytest.raises(TransferCancelled):
                await L.mb.send_file(src)
            await holder["t"]
            await asyncio.sleep(0.2)
            assert not L.finals() and not L.partials()

    run(go())


def test_disconnect_midway_cleans_partial(ids, tmp_path):
    async def go():
        src = mkfile(tmp_path / "d.bin", 16 * 1024 * 1024)
        holder = {}

        def cb(st):
            if st.state == "active" and st.bytes_done > 500_000 and "t" not in holder:
                holder["t"] = asyncio.get_running_loop().create_task(holder["L"].sb.close())

        async with Link(ids, tmp_path, kw_b={"chunk_size": 16 * 1024, "window_chunks": 4}) as L:
            holder["L"] = L
            L.mb.on_update = cb
            with pytest.raises(TransferError):
                await L.mb.send_file(src)
            await asyncio.sleep(0.5)
            assert not L.finals() and not L.partials()
            assert L.ma.history and L.ma.history[-1].state == "failed"

    run(go())


def test_disk_error_during_write_cancels_cleanly(ids, tmp_path, monkeypatch):
    async def go():
        src = mkfile(tmp_path / "e.bin", 2 * 1024 * 1024)
        calls = {"n": 0}

        def bad(i, data):
            calls["n"] += 1
            if calls["n"] > 3:
                raise OSError(errno.ENOSPC, "No space left on device")
            i.fh.write(data)
            i.hasher.update(data)

        monkeypatch.setattr(TransferManager, "_write", staticmethod(bad))
        async with Link(ids, tmp_path, kw_b={"chunk_size": 32 * 1024}) as L:
            with pytest.raises(TransferCancelled, match="storage_error"):
                await L.mb.send_file(src)
            await asyncio.sleep(0.2)
            assert not L.finals() and not L.partials()

    run(go())


def test_concurrent_transfers_both_directions(ids, tmp_path):
    async def go():
        files_b = [mkfile(tmp_path / f"b{i}.bin", 600_000 + i * 1111, seed=b"b%d" % i) for i in range(3)]
        files_a = [mkfile(tmp_path / f"a{i}.bin", 400_000 + i * 777, seed=b"a%d" % i) for i in range(2)]
        async with Link(ids, tmp_path, kw_b={"chunk_size": 32 * 1024}, kw_a={"chunk_size": 32 * 1024}) as L:
            await asyncio.gather(*[L.mb.send_file(f) for f in files_b], *[L.ma.send_file(f) for f in files_a])
            for f in files_b:
                assert sha(L.dl_a / f.name) == sha(f)
            for f in files_a:
                assert sha(L.dl_b / f.name) == sha(f)
            assert not L.partials("a") and not L.partials("b")

    run(go())


def test_max_incoming_limit(ids, tmp_path):
    async def go():
        src = mkfile(tmp_path / "f.bin", 1000)
        gate = asyncio.Event()

        async def slow(info):
            await gate.wait()
            return True

        async with Link(ids, tmp_path, decide_a=slow, kw_a={"max_incoming": 2}) as L:
            t1 = asyncio.create_task(L.mb.send_file(src))
            t2 = asyncio.create_task(L.mb.send_file(src))
            await asyncio.sleep(0.3)
            with pytest.raises(TransferRejected, match="too_many_transfers"):
                await L.mb.send_file(src)
            gate.set()
            await asyncio.gather(t1, t2)
            assert len(L.finals()) == 2

    run(go())


def test_partial_dir_symlink_is_refused(ids, tmp_path):
    async def go():
        src = mkfile(tmp_path / "f.bin", 1000)
        dl = tmp_path / "dl_a"
        dl.mkdir()
        target = tmp_path / "elsewhere"
        target.mkdir()
        os.symlink(target, dl / PARTIAL_DIR)
        async with Link(ids, tmp_path) as L:
            with pytest.raises(TransferRejected, match="storage_error"):
                await L.mb.send_file(src)
            assert not list(target.iterdir())

    run(go())


# ---- hostile sender (raw messages over a real authenticated session) --------------------------------
async def raw_offer(L, size, name="x.bin", tid=None):
    tid = tid or str(uuid.uuid4())
    await L.sb.send("file_offer", {"transfer_id": tid, "name": name, "size": size})
    return tid


def hostile(ids, tmp_path, scenario):
    async def go():
        async with Link(ids, tmp_path) as L:
            L.task_b.cancel()  # we drive B's session by hand
            await asyncio.gather(L.task_b, return_exceptions=True)
            await scenario(L)

    run(go())


async def next_msg(L, timeout=3):
    return await L.sb.recv(timeout)


def test_hash_mismatch_discarded(ids, tmp_path):
    async def sc(L):
        data = b"hello world" * 100
        tid = await raw_offer(L, len(data))
        assert (await next_msg(L)).type == "file_accept"
        await L.sb.send_data(HDR.pack(uuid.UUID(tid).bytes, 0) + data)
        assert (await next_msg(L)).type == "file_chunk_ack"
        await L.sb.send("file_complete", {"transfer_id": tid, "size": len(data), "sha256": "0" * 64})
        m = await next_msg(L)
        assert m.type == "file_complete" and m.body["ok"] is False and m.body["error"] == "hash_mismatch"
        assert not L.finals() and not L.partials()

    hostile(ids, tmp_path, sc)


def test_correct_hash_via_raw_sender_succeeds(ids, tmp_path):
    async def sc(L):
        data = os.urandom(5000)
        tid = await raw_offer(L, len(data), name="ok.bin")
        assert (await next_msg(L)).type == "file_accept"
        await L.sb.send_data(HDR.pack(uuid.UUID(tid).bytes, 0) + data)
        await next_msg(L)
        await L.sb.send(
            "file_complete", {"transfer_id": tid, "size": len(data), "sha256": hashlib.sha256(data).hexdigest().upper()}
        )
        m = await next_msg(L)
        assert m.body["ok"] is True and (L.dl_a / "ok.bin").read_bytes() == data

    hostile(ids, tmp_path, sc)


def test_more_data_than_declared_is_cancelled(ids, tmp_path):
    async def sc(L):
        tid = await raw_offer(L, 100)
        await next_msg(L)
        await L.sb.send_data(HDR.pack(uuid.UUID(tid).bytes, 0) + b"x" * 101)
        m = await next_msg(L)
        assert m.type == "file_cancel" and m.body["reason"] == "protocol_violation"
        assert not L.finals() and not L.partials()

    hostile(ids, tmp_path, sc)


def test_wrong_offset_is_cancelled(ids, tmp_path):
    async def sc(L):
        tid = await raw_offer(L, 1000)
        await next_msg(L)
        await L.sb.send_data(HDR.pack(uuid.UUID(tid).bytes, 500) + b"x" * 10)  # skips ahead
        m = await next_msg(L)
        assert m.type == "file_cancel" and not L.partials()

    hostile(ids, tmp_path, sc)


def test_short_upload_then_complete_is_size_mismatch(ids, tmp_path):
    async def sc(L):
        tid = await raw_offer(L, 1000)
        await next_msg(L)
        await L.sb.send_data(HDR.pack(uuid.UUID(tid).bytes, 0) + b"x" * 10)
        await next_msg(L)
        await L.sb.send(
            "file_complete", {"transfer_id": tid, "size": 1000, "sha256": hashlib.sha256(b"x" * 10).hexdigest()}
        )
        m = await next_msg(L)
        assert m.body["ok"] is False and m.body["error"] == "size_mismatch" and not L.finals() and not L.partials()

    hostile(ids, tmp_path, sc)


def test_invalid_offers_and_stray_data_ignored(ids, tmp_path):
    async def sc(L):
        good = str(uuid.uuid4())
        for body in (
            {"transfer_id": good, "name": "a", "size": -1},
            {"transfer_id": good, "name": "a", "size": 2**60},
            {"transfer_id": good, "name": "x" * 2000, "size": 1},
            {"transfer_id": good, "name": "", "size": 1},
            {"transfer_id": good, "name": "a", "size": True},
            {"transfer_id": good, "name": "a", "size": "5"},
        ):
            await L.sb.send("file_offer", body)
            m = await next_msg(L)
            assert m.type == "file_reject" and m.body["reason"] == "invalid_offer", body
        await L.sb.send("file_offer", {"transfer_id": "../../x", "name": "a", "size": 1})  # bad id: silently ignored
        await L.sb.send_data(HDR.pack(uuid.uuid4().bytes, 0) + b"stray")  # unknown transfer: ignored
        await L.sb.send_data(b"short")  # too short for a header
        await L.sb.send("file_cancel", {"transfer_id": str(uuid.uuid4())})  # unknown cancel
        await L.sb.send("ping", {"t": 1})
        m = await next_msg(L)
        assert m.type == "pong"  # session still alive and nothing leaked
        assert not L.finals() and not L.partials()

    hostile(ids, tmp_path, sc)


def test_duplicate_transfer_id_ignored(ids, tmp_path):
    async def sc(L):
        tid = await raw_offer(L, 10)
        assert (await next_msg(L)).type == "file_accept"
        await raw_offer(L, 10, tid=tid)  # same id again
        await L.sb.send("ping", {"t": 1})
        assert (await next_msg(L)).type == "pong"
        assert len(L.partials()) == 1

    hostile(ids, tmp_path, sc)


def test_state_speed_and_eta():
    st = TransferState("t", "n", 1000, "send")
    assert st.speed == 0.0 and st.eta is None
    st._samples = [(10.0, 0), (12.0, 400)]
    st.bytes_done = 400
    assert st.speed == 200.0 and st.eta == 3.0


def test_chunk_size_validated(ids, tmp_path):
    async def go():
        async with Link(ids, tmp_path) as L:
            for bad in (10, 5 * 1024 * 1024):
                with pytest.raises(ValueError):
                    TransferManager(L.sb, tmp_path, L._yes, chunk_size=bad)

    run(go())
