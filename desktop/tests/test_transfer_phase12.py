import asyncio
import hashlib
import os
import time
import uuid

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from netbridge.db.database import Database
from netbridge.db.settings import SettingsStore
from netbridge.db.transfers import TransferStore
from netbridge.net.node import Node
from netbridge.security import identity as idm
from netbridge.transfer.engine import TransferError, TransferManager, TransferRejected
from netbridge.transfer.queue import TransferQueue
from test_transfer import Link, mkfile, run, sha


@pytest.fixture()
def ids(tmp_path):
    return [idm.load_or_create(tmp_path / "id" / n, n) for n in ("a", "b")]


def test_configurable_chunk_size_and_settings(tmp_path, ids):
    db = Database(tmp_path / "nb.db")
    sstore = SettingsStore(db)
    assert sstore.chunk_size() == 256 * 1024
    assert sstore.set_chunk_size(64 * 1024) == 64 * 1024
    assert sstore.chunk_size() == 64 * 1024
    assert sstore.set_bandwidth_limit_bps(512 * 1024) == 512 * 1024
    assert sstore.bandwidth_limit_bps() == 512 * 1024
    sstore.set_skip_duplicates(True)
    assert sstore.skip_duplicates() is True
    assert sstore.set_max_retries(3) == 3
    assert sstore.max_retries() == 3
    with pytest.raises(ValueError):
        sstore.set_chunk_size(512)
    db.close()

    async def go():
        src = mkfile(tmp_path / "chunked.bin", 200_000)
        async with Link(ids, tmp_path, kw_b={"chunk_size": 16 * 1024}) as L:
            L.mb.set_chunk_size(32 * 1024)
            assert L.mb.chunk_size == 32 * 1024
            st = await L.mb.send_file(src)
            assert st.state == "done" and sha(L.dl_a / "chunked.bin") == sha(src)
            with pytest.raises(ValueError):
                L.mb.set_chunk_size(99)

    run(go())


def test_bandwidth_limit_enforced_and_cancelable(ids, tmp_path):
    async def go():
        src = mkfile(tmp_path / "bw.bin", 384 * 1024)
        async with Link(
            ids,
            tmp_path,
            kw_b={"chunk_size": 32 * 1024, "bandwidth_limit_bps": 256 * 1024},
        ) as L:
            t0 = time.monotonic()
            st = await L.mb.send_file(src)
            elapsed = time.monotonic() - t0
            assert st.state == "done" and sha(L.dl_a / "bw.bin") == sha(src)
            assert elapsed >= 1.1, f"expected pacing >= 1.1s at 256 KiB/s, got {elapsed:.2f}s"

            # Dynamic limit change + responsive cancel while throttled
            L.mb.set_bandwidth_limit(64 * 1024)
            big = mkfile(tmp_path / "bw2.bin", 512 * 1024)
            send_t = asyncio.create_task(L.mb.send_file(big))
            await asyncio.sleep(0.15)
            tid = next(iter(L.mb._out))
            t_cancel = time.monotonic()
            assert await L.mb.cancel(tid)
            with pytest.raises(Exception):
                await send_t
            assert time.monotonic() - t_cancel < 1.0

    run(go())


def test_transfer_prioritization_dynamic_reordering(ids, tmp_path):
    async def go():
        files = [mkfile(tmp_path / f"p{i}.bin", 64 * 1024, seed=b"p%d" % i) for i in range(4)]
        order: list[str] = []

        async with Link(ids, tmp_path, kw_b={"chunk_size": 32 * 1024}) as L:
            orig_send = L.mb.send_file

            async def track(path, *a, **kw):
                order.append(path.name)
                return await orig_send(path, *a, **kw)

            L.mb.send_file = track  # type: ignore[method-assign]
            q = TransferQueue(L.mb, max_concurrent=1)
            i0 = q.enqueue(files[0], priority=0)
            await asyncio.sleep(0)  # let worker pick up p0.bin
            i1 = q.enqueue(files[1], priority=1)
            i2 = q.enqueue(files[2], priority=5)
            i3 = q.enqueue(files[3], priority=2)
            assert q.set_priority(i1.transfer_id, 20)  # dynamically promote i1 above i2 and i3
            assert not q.set_priority(i0.transfer_id, 99)  # active transfer cannot be reordered
            res = await q.wait_all()
            assert all(s.state == "done" for s in res)
            assert order == ["p0.bin", "p1.bin", "p2.bin", "p3.bin"]

    run(go())


def test_retry_and_interrupted_recovery(ids, tmp_path):
    async def go():
        src = mkfile(tmp_path / "retry.bin", 400_000)
        db = Database(tmp_path / "retry.db")
        tstore = TransferStore(db)
        attempts = {"n": 0}

        async with Link(ids, tmp_path, kw_b={"chunk_size": 32 * 1024, "store": tstore}) as L:
            orig_send = L.mb.send_file

            async def flaky(path, *a, **kw):
                attempts["n"] += 1
                if attempts["n"] == 1:
                    raise TransferError("transient drop")
                return await orig_send(path, *a, **kw)

            L.mb.send_file = flaky  # type: ignore[method-assign]
            q = TransferQueue(L.mb, max_concurrent=1, max_retries=2, retry_delay=0.02)
            q.enqueue(src, resumable=True)
            res = await q.wait_all()
            assert attempts["n"] == 2 and res[0].state == "done"
            assert sha(L.dl_a / "retry.bin") == sha(src)

            # Permanent rejections are NOT retried
            attempts["n"] = 0

            async def rejected(path, *a, **kw):
                attempts["n"] += 1
                raise TransferRejected("declined")

            L.mb.send_file = rejected  # type: ignore[method-assign]
            q2 = TransferQueue(L.mb, max_concurrent=1, max_retries=3, retry_delay=0.01)
            q2.enqueue(src)
            with pytest.raises(TransferRejected, match="declined"):
                await q2.wait_all()
            assert attempts["n"] == 1

        # Cross-session interrupted-transfer recovery via TransferStore.resumable_pending()
        dl_a, dl_b = tmp_path / "dl_rec_a", tmp_path / "dl_rec_b"
        a, b = ids[0], ids[1]
        na, nb = Node(a, "A"), Node(b, "B")
        na.trust(b.cert_pem)
        nb.trust(a.cert_pem)
        ready = asyncio.Event()
        dropped = asyncio.Event()

        async def yes(_info):
            return True

        async def on_s1(s):
            ma = TransferManager(s, dl_a, yes)
            ready.set()
            try:
                await s.run(ma.on_message, ma.on_data, heartbeat=None)
            finally:
                ma.abort_all()

        na.on_session = on_s1
        port1 = await na.start("127.0.0.1")
        sb1 = await nb.connect("127.0.0.1", port1, a.cert_pem)

        def drop_cb(st):
            if st.state == "active" and st.bytes_done >= 128 * 1024 and not dropped.is_set():
                dropped.set()
                asyncio.get_running_loop().create_task(sb1.close())

        mb1 = TransferManager(sb1, dl_b, yes, chunk_size=32 * 1024, window_chunks=2, on_update=drop_cb, store=tstore)

        async def run_b1():
            try:
                await sb1.run(mb1.on_message, mb1.on_data, heartbeat=None)
            finally:
                mb1.abort_all()

        tb1 = asyncio.create_task(run_b1())
        await asyncio.wait_for(ready.wait(), 5)
        with pytest.raises(TransferError):
            await mb1.send_file(src, resumable=True)
        await asyncio.gather(tb1, return_exceptions=True)
        await na.stop()

        pending = tstore.resumable_pending(a.device_id)
        assert len(pending) == 1

        na2 = Node(a, "A")
        na2.trust(b.cert_pem)
        ready2 = asyncio.Event()

        async def on_s2(s):
            ma2 = TransferManager(s, dl_a, yes)
            ready2.set()
            try:
                await s.run(ma2.on_message, ma2.on_data, heartbeat=None)
            finally:
                ma2.abort_all()

        na2.on_session = on_s2
        port2 = await na2.start("127.0.0.1")
        sb2 = await nb.connect("127.0.0.1", port2, a.cert_pem)
        mb2 = TransferManager(sb2, dl_b, yes, chunk_size=32 * 1024, store=tstore)
        tb2 = asyncio.create_task(sb2.run(mb2.on_message, mb2.on_data, heartbeat=None))
        await asyncio.wait_for(ready2.wait(), 5)
        q_rec = TransferQueue(mb2, max_concurrent=1)
        recovered = q_rec.recover_interrupted(tstore)
        assert len(recovered) == 1
        rec_states = await q_rec.wait_all()
        assert rec_states[0].state == "done" and sha(dl_a / "retry.bin") == sha(src)
        assert tstore.resumable_pending(a.device_id) == []
        await sb2.close()
        await asyncio.gather(tb2, return_exceptions=True)
        await na2.stop()
        db.close()

    run(go())


def test_duplicate_file_detection_and_stats(ids, tmp_path):
    async def go():
        src = mkfile(tmp_path / "dup.bin", 256 * 1024, seed=b"dup")
        src_copy = mkfile(tmp_path / "dup_renamed.bin", 256 * 1024, seed=b"dup")
        db_a = Database(tmp_path / "a.db")
        db_b = Database(tmp_path / "b.db")
        store_a = TransferStore(db_a)
        store_b = TransferStore(db_b)

        async with Link(
            ids,
            tmp_path,
            kw_a={"store": store_a, "skip_duplicates": True},
            kw_b={"chunk_size": 32 * 1024, "store": store_b, "skip_duplicates": True},
        ) as L:
            st1 = await L.mb.send_file(src)
            assert st1.state == "done"
            assert st1.sha256 == hashlib.sha256(src.read_bytes()).hexdigest()

            # Sender-side duplicate detection skips identical content even under another filename
            st2 = await L.mb.send_file(src_copy)
            assert st2.state == "duplicate_skipped"
            assert L.finals("a") == ["dup.bin"]

            # Receiver-side duplicate detection when sender store is bypassed
            store_b.clear()
            st3 = await L.mb.send_file(src_copy)
            assert st3.state == "duplicate_skipped"
            assert L.finals("a") == ["dup.bin"]

            stats_a = store_a.stats()
            stats_b = store_b.stats()
            assert stats_a["completed_count"] == 1 and stats_a["duplicate_count"] == 1
            assert stats_a["bytes_received"] == 256 * 1024
            assert stats_b["completed_count"] == 0 and stats_b["duplicate_count"] == 1
            assert stats_a["avg_speed_bps"] >= 0.0

        db_a.close()
        db_b.close()

    run(go())


def test_settings_and_transfer_stats_ui_phase12(tmp_path):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from netbridge.core.service import DesktopService
    from netbridge.ui.app import MainWindow, load_info

    app = QApplication.instance() or QApplication([])
    assert app is not None

    svc = DesktopService(tmp_path / "ui_data", "Host", enable_network=False)
    svc.start()
    info = load_info(tmp_path / "ui_data", "Host")
    win = MainWindow(info, service=svc, enable_tray=False, enable_notifications=False)
    try:
        win.switch_page(6)
        sp = win.settings_page
        sp.chunk_combo.setCurrentIndex(2)  # 1 MiB
        sp.bw_combo.setCurrentIndex(1)  # 512 KiB/s
        sp.dedup_cb.setChecked(True)
        sp.retries_combo.setCurrentIndex(3)
        assert svc.settings.chunk_size() == 1024 * 1024
        assert svc.settings.bandwidth_limit_bps() == 512 * 1024
        assert svc.settings.skip_duplicates() is True
        assert svc.settings.max_retries() == 3

        win.switch_page(2)
        assert "Stats:" in win.transfer_page.stats_label.text()
        assert win.transfer_page.priority_combo.count() == 3
    finally:
        win.close()
        svc.stop()
