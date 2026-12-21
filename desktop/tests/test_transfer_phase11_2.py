import asyncio
import hashlib
import os
import uuid
from pathlib import Path

import pytest

from netbridge.db.database import Database
from netbridge.db.transfers import TransferStore
from netbridge.security import identity as idm
from netbridge.transfer.engine import PARTIAL_DIR, TransferCancelled, TransferError, TransferManager, TransferRejected
from netbridge.transfer.queue import TransferQueue
from test_transfer import Link, mkfile, next_msg, run, sha


@pytest.fixture()
def ids(tmp_path):
    return [idm.load_or_create(tmp_path / "id" / n, n) for n in ("a", "b")]


def test_folder_send_preserves_structure_and_avoids_overwrite(ids, tmp_path):
    async def go():
        src_dir = tmp_path / "ProjectDocs"
        (src_dir / "sub" / "deep").mkdir(parents=True)
        f1 = mkfile(src_dir / "readme.md", 1200, seed=b"f1")
        f2 = mkfile(src_dir / "sub" / "notes.txt", 40_000, seed=b"f2")
        f3 = mkfile(src_dir / "sub" / "deep" / "data.bin", 90_000, seed=b"f3")
        outside = mkfile(tmp_path / "outside.txt", 500, seed=b"out")
        os.symlink(outside, src_dir / "link.txt")  # symlinks are skipped

        async with Link(ids, tmp_path, kw_b={"chunk_size": 16 * 1024}) as L:
            states = await L.mb.send_folder(src_dir, max_concurrent=2)
            assert len(states) == 3 and all(s.state == "done" for s in states)
            assert sha(L.dl_a / "ProjectDocs" / "readme.md") == sha(f1)
            assert sha(L.dl_a / "ProjectDocs" / "sub" / "notes.txt") == sha(f2)
            assert sha(L.dl_a / "ProjectDocs" / "sub" / "deep" / "data.bin") == sha(f3)
            assert not (L.dl_a / "ProjectDocs" / "link.txt").exists()

            # Send same folder again: existing files are never overwritten
            await L.mb.send_folder(src_dir)
            assert (L.dl_a / "ProjectDocs" / "readme (1).md").exists()
            assert sha(L.dl_a / "ProjectDocs" / "readme (1).md") == sha(f1)

    run(go())


def test_hostile_rel_path_rejected(ids, tmp_path):
    async def go():
        async with Link(ids, tmp_path) as L:
            L.task_b.cancel()
            await asyncio.gather(L.task_b, return_exceptions=True)
            for bad_rel in ("../../etc/passwd", "/abs/evil.txt", "C:\\Windows\\evil.dll", "a/./b.txt"):
                tid = str(uuid.uuid4())
                await L.sb.send(
                    "file_offer",
                    {"transfer_id": tid, "name": "evil.txt", "rel_path": bad_rel, "size": 10},
                )
                m = await next_msg(L)
                assert m.type == "file_reject" and m.body["reason"] == "invalid_offer"
            assert not L.finals()

    run(go())


def test_in_session_pause_and_resume(ids, tmp_path):
    async def go():
        src = mkfile(tmp_path / "paused.bin", 2 * 1024 * 1024)
        paused_once = asyncio.Event()
        tid_holder: dict[str, str] = {}

        def cb(st):
            if st.state == "active" and st.bytes_done >= 128 * 1024 and "tid" not in tid_holder:
                tid_holder["tid"] = st.transfer_id
                assert L_ref[0].mb.pause(st.transfer_id)
                paused_once.set()

        L_ref: list[Link] = []
        async with Link(ids, tmp_path, kw_b={"chunk_size": 32 * 1024, "window_chunks": 2, "offer_timeout": 2.0}) as L:
            L_ref.append(L)
            L.mb.on_update = cb
            send_task = asyncio.create_task(L.mb.send_file(src))
            await asyncio.wait_for(paused_once.wait(), 10)
            tid = tid_holder["tid"]
            snap = L.mb._out[tid].st.bytes_done
            await asyncio.sleep(0.25)
            assert L.mb._out[tid].st.state == "paused"
            assert L.mb._out[tid].st.bytes_done == snap  # no bytes sent while paused
            assert L.mb.resume(tid)
            st = await send_task
            assert st.state == "done" and sha(L.dl_a / "paused.bin") == sha(src)

    run(go())


def test_resumable_disconnect_and_resume_on_new_session(ids, tmp_path):
    async def go():
        src = mkfile(tmp_path / "big_resume.bin", 3 * 1024 * 1024 + 333)
        tid = str(uuid.uuid4())
        dropped = asyncio.Event()
        dl_a = tmp_path / "dl_a"
        dl_b = tmp_path / "dl_b"
        a, b = ids[0], ids[1]

        # First session: drops mid-transfer with resumable=True
        from netbridge.net.node import Node

        na, nb = Node(a, "A"), Node(b, "B")
        na.trust(b.cert_pem)
        nb.trust(a.cert_pem)
        ready = asyncio.Event()
        holder: dict[str, object] = {}

        async def yes(_info):
            return True

        async def on_sess_1(s):
            ma = TransferManager(s, dl_a, yes)
            holder["ma"] = ma
            ready.set()
            try:
                await s.run(ma.on_message, ma.on_data, heartbeat=None)
            finally:
                ma.abort_all()

        na.on_session = on_sess_1
        port = await na.start("127.0.0.1")
        sb = await nb.connect("127.0.0.1", port, a.cert_pem)

        def on_up(st):
            if st.state == "active" and st.bytes_done >= 512 * 1024 and not dropped.is_set():
                dropped.set()
                asyncio.get_running_loop().create_task(sb.close())

        mb = TransferManager(sb, dl_b, yes, chunk_size=32 * 1024, window_chunks=2, on_update=on_up)

        async def run_b():
            try:
                await sb.run(mb.on_message, mb.on_data, heartbeat=None)
            finally:
                mb.abort_all()

        tb = asyncio.create_task(run_b())
        await asyncio.wait_for(ready.wait(), 5)
        with pytest.raises(TransferError):
            await mb.send_file(src, resumable=True, transfer_id=tid)
        await asyncio.gather(tb, return_exceptions=True)
        await na.stop()

        part_file = dl_a / PARTIAL_DIR / f"{tid}.part"
        meta_file = dl_a / PARTIAL_DIR / f"{tid}.meta.json"
        assert part_file.is_file() and meta_file.is_file()
        saved_offset = part_file.stat().st_size
        assert 0 < saved_offset < src.stat().st_size

        # Second session: resume from saved_offset
        ready2 = asyncio.Event()
        na2 = Node(a, "A")
        na2.trust(b.cert_pem)
        resume_infos: list[dict] = []

        async def on_sess_2(s):
            async def decide2(info):
                resume_infos.append(info)
                return True

            ma2 = TransferManager(s, dl_a, decide2)
            ready2.set()
            try:
                await s.run(ma2.on_message, ma2.on_data, heartbeat=None)
            finally:
                ma2.abort_all()

        na2.on_session = on_sess_2
        port2 = await na2.start("127.0.0.1")
        sb2 = await nb.connect("127.0.0.1", port2, a.cert_pem)
        mb2 = TransferManager(sb2, dl_b, yes, chunk_size=32 * 1024)
        tb2 = asyncio.create_task(sb2.run(mb2.on_message, mb2.on_data, heartbeat=None))
        await asyncio.wait_for(ready2.wait(), 5)

        st = await mb2.resume_file(src, tid)
        assert st.state == "done"
        assert resume_infos and resume_infos[0]["resume"] is True and resume_infos[0]["offset"] == saved_offset
        assert sha(dl_a / "big_resume.bin") == sha(src)
        assert not part_file.exists() and not meta_file.exists()

        await sb2.close()
        await asyncio.gather(tb2, return_exceptions=True)
        await na2.stop()

    run(go())


def test_resume_rejects_modified_source_and_unknown_id(ids, tmp_path):
    async def go():
        src = mkfile(tmp_path / "mod.bin", 1024 * 1024)
        tid = str(uuid.uuid4())
        async with Link(ids, tmp_path, kw_b={"chunk_size": 32 * 1024}) as L:
            # Unknown resume id
            with pytest.raises(TransferRejected, match="resume_unavailable"):
                await L.mb.resume_file(src, str(uuid.uuid4()))

            # Create partial on receiver via raw protocol then test modified source
            part_dir = L.dl_a / PARTIAL_DIR
            part_dir.mkdir(parents=True, exist_ok=True)
            (part_dir / f"{tid}.part").write_bytes(b"DIFFERENT_BYTES" * 100)
            import json

            (part_dir / f"{tid}.meta.json").write_text(
                json.dumps(
                    {
                        "transfer_id": tid,
                        "peer_id": ids[1].device_id,
                        "name": "mod.bin",
                        "rel_path": "",
                        "size": src.stat().st_size,
                    }
                )
            )
            with pytest.raises(TransferError, match="local file changed"):
                await L.mb.resume_file(src, tid)

            # Wrong peer trying to resume a partial belonging to another peer
            tid2 = str(uuid.uuid4())
            other = idm.load_or_create(tmp_path / "id" / "c", "c")
            (part_dir / f"{tid2}.part").write_bytes(b"SOMETHING" * 100)
            (part_dir / f"{tid2}.meta.json").write_text(
                json.dumps(
                    {
                        "transfer_id": tid2,
                        "peer_id": other.device_id,
                        "name": "mod.bin",
                        "rel_path": "",
                        "size": src.stat().st_size,
                    }
                )
            )
            with pytest.raises(TransferRejected, match="resume_mismatch"):
                await L.mb.resume_file(src, tid2)

    run(go())


def test_transfer_queue_concurrency_priority_and_controls(ids, tmp_path):
    async def go():
        files = [mkfile(tmp_path / f"q{i}.bin", 200_000, seed=b"q%d" % i) for i in range(4)]
        db = Database(tmp_path / "hist.db")
        tstore = TransferStore(db)
        active_peaks: list[int] = []
        started_order: list[str] = []

        async with Link(ids, tmp_path, kw_b={"chunk_size": 32 * 1024, "store": tstore}) as L:
            orig_send = L.mb.send_file
            current_active = 0

            async def tracked_send(path, *a, **kw):
                nonlocal current_active
                current_active += 1
                active_peaks.append(current_active)
                started_order.append(Path(path).name)
                try:
                    return await orig_send(path, *a, **kw)
                finally:
                    current_active -= 1

            L.mb.send_file = tracked_send  # type: ignore[method-assign]
            q = TransferQueue(L.mb, max_concurrent=2)
            i0 = q.enqueue(files[0], priority=0)
            i1 = q.enqueue(files[1], priority=0)
            i2 = q.enqueue(files[2], priority=1)
            i3 = q.enqueue(files[3], priority=10)
            assert q.pause(i1.transfer_id)
            assert await q.cancel(i2.transfer_id, "user_skip")
            assert q.status()["paused"] == 1 and q.status()["cancelled"] == 1

            # Resume i1 after a brief yield so i0 and i3 run first
            await asyncio.sleep(0.05)
            assert q.resume(i1.transfer_id)

            results = await q.wait_all(return_exceptions=True)
            assert results[0].state == "done" and results[1].state == "done" and results[3].state == "done"
            assert isinstance(results[2], TransferCancelled)
            assert max(active_peaks) <= 2
            assert started_order[:2] == ["q0.bin", "q3.bin"] or set(started_order[:2]) == {"q0.bin", "q3.bin"}

            # Verify DB persistence
            rows = tstore.list()
            by_id = {r["transfer_id"]: r for r in rows}
            assert by_id[i0.transfer_id]["state"] == "done"
            assert by_id[i2.transfer_id]["state"] == "cancelled"
            assert by_id[i3.transfer_id]["file_type"] == "Executable"
        db.close()

    run(go())
