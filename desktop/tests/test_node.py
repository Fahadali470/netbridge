import asyncio
import ssl
import struct

import pytest

from netbridge.net.node import Node
from netbridge.net.protocol import Message, encode_message
from netbridge.net.session import Session, SessionClosed
from netbridge.security import identity as idm
from netbridge.security.tls import client_context


@pytest.fixture()
def ids(tmp_path):
    return [idm.load_or_create(tmp_path / n, n) for n in ("a", "b", "c")]


def run(coro):
    return asyncio.run(asyncio.wait_for(coro, 20))


async def pair(ids, idle=30.0):
    a, b, c = ids
    na, nb = Node(a, "A", idle_timeout=idle), Node(b, "B", os_name="windows", idle_timeout=idle)
    na.trust(b.cert_pem)
    nb.trust(a.cert_pem)
    sessions = []
    ev = asyncio.Event()

    async def on_sess(s):
        sessions.append(s)
        ev.set()
        await s.run(lambda *_: asyncio.sleep(0), heartbeat=None)

    na.on_session = on_sess
    port = await na.start("127.0.0.1")
    return na, nb, port, sessions, ev


def test_handshake_and_ping(ids):
    async def go():
        na, nb, port, sessions, ev = await pair(ids)
        cs = await nb.connect("127.0.0.1", port, ids[0].cert_pem)
        await asyncio.wait_for(ev.wait(), 5)
        assert cs.version == 1 and cs.peer_info["name"] == "A" and cs.peer_info["device_id"] == ids[0].device_id
        assert sessions[0].peer_info["os"] == "windows" and sessions[0].peer_info["device_id"] == ids[1].device_id
        got = []

        async def h(s, m):
            got.append(m)

        task = asyncio.create_task(cs.run(h, heartbeat=0.05))
        await asyncio.sleep(0.4)
        assert cs.rtt_ms is not None and cs.rtt_ms < 1000
        await cs.close()
        await task
        await na.stop()

    run(go())


def test_untrusted_device_rejected(ids):
    async def go():
        na, nb, port, sessions, ev = await pair(ids)
        nc = Node(ids[2], "C")
        with pytest.raises((ssl.SSLError, ConnectionError, SessionClosed, OSError)):
            s = await nc.connect("127.0.0.1", port, ids[0].cert_pem)
            await s.recv(3)
        assert not sessions
        await na.stop()

    run(go())


def test_blocked_device_rejected(ids):
    async def go():
        na, nb, port, sessions, ev = await pair(ids)
        na.block(ids[1].device_id)
        with pytest.raises((SessionClosed, ConnectionError, OSError, ssl.SSLError)):
            s = await nb.connect("127.0.0.1", port, ids[0].cert_pem)
            await s.recv(3)
        assert not sessions
        na.trust(ids[1].cert_pem)  # re-trust unblocks
        s = await nb.connect("127.0.0.1", port, ids[0].cert_pem)
        await asyncio.wait_for(ev.wait(), 5)
        await s.close()
        await na.stop()

    run(go())


def test_trust_added_after_start(ids):
    async def go():
        a, b, c = ids
        na = Node(a, "A")
        await_port = await na.start("127.0.0.1")
        nc = Node(c, "C")
        with pytest.raises((ssl.SSLError, ConnectionError, SessionClosed, OSError)):
            s = await nc.connect("127.0.0.1", await_port, a.cert_pem)
            await s.recv(2)
        got = asyncio.Event()

        async def on_sess(s):
            got.set()

        na.on_session = on_sess
        na.trust(c.cert_pem)
        s = await nc.connect("127.0.0.1", await_port, a.cert_pem)
        await asyncio.wait_for(got.wait(), 5)
        await s.close()
        await na.stop()

    run(go())


def test_wrong_pin_rejected(ids):
    async def go():
        na, nb, port, *_ = await pair(ids)
        nb.trust(ids[2].cert_pem)
        with pytest.raises(ssl.SSLError):
            await nb.connect("127.0.0.1", port, ids[2].cert_pem)  # server is A, pinned C
        await na.stop()

    run(go())


async def raw_client(ids_, port, who=1):
    me, srv = ids_[who], ids_[0]
    ctx = client_context(me, [srv.cert_pem])
    r, w = await asyncio.open_connection("127.0.0.1", port, ssl=ctx)
    der = w.get_extra_info("ssl_object").getpeercert(True)
    from netbridge.security.identity import fingerprint_der

    return Session(r, w, fingerprint_der(der), idle_timeout=3)


def test_spoofed_hello_device_id_rejected(ids):
    async def go():
        na, nb, port, sessions, ev = await pair(ids)
        s = await raw_client(ids, port)
        await s.send(
            "hello",
            {
                "device_id": ids[2].device_id,
                "name": "x",
                "os": "x",
                "device_type": "x",
                "app_version": "1",
                "versions": [1],
            },
        )
        m = await s.recv(3)
        assert m.type == "error" and not sessions
        await s.close()
        await na.stop()

    run(go())


def test_version_mismatch_rejected(ids):
    async def go():
        na, nb, port, sessions, ev = await pair(ids)
        s = await raw_client(ids, port)
        await s.send(
            "hello",
            {
                "device_id": ids[1].device_id,
                "name": "x",
                "os": "x",
                "device_type": "x",
                "app_version": "1",
                "versions": [99],
            },
        )
        m = await s.recv(3)
        assert m.type == "error" and "version" in m.body["message"] and not sessions
        await s.close()
        await na.stop()

    run(go())


def test_first_message_must_be_hello(ids):
    async def go():
        na, nb, port, sessions, ev = await pair(ids)
        s = await raw_client(ids, port)
        await s.send("file_offer", {})
        with pytest.raises(SessionClosed):
            await s.recv(3)
        assert not sessions
        await na.stop()

    run(go())


def test_replayed_frame_closes_session(ids):
    async def go():
        na, nb, port, sessions, ev = await pair(ids)
        cs = await nb.connect("127.0.0.1", port, ids[0].cert_pem)
        await asyncio.wait_for(ev.wait(), 5)
        frame = encode_message(Message("notify", {"t": 1}, seq=cs._seq))
        cs.writer.write(frame)
        cs.writer.write(frame)  # same id and seq twice
        await cs.writer.drain()
        await asyncio.sleep(0.3)
        assert sessions[0].closed
        await na.stop()

    run(go())


def test_garbage_frame_closes_session(ids):
    async def go():
        na, nb, port, sessions, ev = await pair(ids)
        cs = await nb.connect("127.0.0.1", port, ids[0].cert_pem)
        await asyncio.wait_for(ev.wait(), 5)
        cs.writer.write(struct.pack(">IB", 2_000_000_000, 0))
        await cs.writer.drain()
        await asyncio.sleep(0.3)
        assert sessions[0].closed
        await na.stop()

    run(go())


def test_idle_timeout(ids):
    async def go():
        na, nb, port, sessions, ev = await pair(ids, idle=0.3)
        cs = await nb.connect("127.0.0.1", port, ids[0].cert_pem)
        await asyncio.wait_for(ev.wait(), 5)
        await asyncio.sleep(0.8)
        assert sessions[0].closed
        await cs.close()
        await na.stop()

    run(go())


def test_data_frames_and_concurrent_sends(ids):
    async def go():
        a, b, _ = ids
        na, nb = Node(a, "A"), Node(b, "B")
        na.trust(b.cert_pem)
        nb.trust(a.cert_pem)
        msgs, datas, done = [], [], asyncio.Event()

        async def on_sess(s):
            async def hm(_, m):
                msgs.append(m)

            async def hd(_, d):
                datas.append(d)
                if len(datas) == 20:
                    done.set()

            await s.run(hm, hd, heartbeat=None)

        na.on_session = on_sess
        port = await na.start("127.0.0.1")
        cs = await nb.connect("127.0.0.1", port, a.cert_pem)
        await asyncio.gather(
            *[cs.send("notify", {"i": i}) for i in range(20)], *[cs.send_data(bytes([i]) * 1000) for i in range(20)]
        )
        await asyncio.wait_for(done.wait(), 5)
        await asyncio.sleep(0.1)
        assert len(msgs) == 20 and sorted(m.seq for m in msgs) == sorted({m.seq for m in msgs})
        assert {len(d) for d in datas} == {1000}
        await cs.close()
        await na.stop()

    run(go())
