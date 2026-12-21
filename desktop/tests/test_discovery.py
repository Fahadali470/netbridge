import asyncio
import json
import time

import pytest

from netbridge.discovery.announce import Announce, AnnounceError, decode_packet, encode_announce, encode_query
from netbridge.discovery.registry import DeviceRegistry
from netbridge.discovery.udp import UdpDiscovery

A = "a" * 64
B = "b" * 64


def ann(did=B, name="Phone", port=5000, ver="0.1.0"):
    return Announce(did, name, "android", "mobile", ver, port)


def test_packet_roundtrip():
    k, a = decode_packet(encode_announce(ann()))
    assert k == "announce" and a == ann()
    assert decode_packet(encode_query()) == ("query", None)


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"\xff",
        b"nope",
        b"[]",
        b'{"nb":2,"t":"announce"}',
        b'{"nb":1,"t":"zzz"}',
        b"x" * 2000,
        json.dumps(
            {
                "nb": 1,
                "t": "announce",
                "device_id": "short",
                "name": "n",
                "os": "o",
                "device_type": "d",
                "app_version": "1",
                "port": 5,
            }
        ).encode(),
        json.dumps(
            {
                "nb": 1,
                "t": "announce",
                "device_id": B,
                "name": "n",
                "os": "o",
                "device_type": "d",
                "app_version": "1",
                "port": 0,
            }
        ).encode(),
        json.dumps(
            {
                "nb": 1,
                "t": "announce",
                "device_id": B,
                "name": "n",
                "os": "o",
                "device_type": "d",
                "app_version": "1",
                "port": True,
            }
        ).encode(),
        json.dumps(
            {
                "nb": 1,
                "t": "announce",
                "device_id": B,
                "name": "x" * 100,
                "os": "o",
                "device_type": "d",
                "app_version": "1",
                "port": 5,
            }
        ).encode(),
    ],
)
def test_bad_packets(raw):
    with pytest.raises(AnnounceError):
        decode_packet(raw)


def test_registry_dedupe_ip_change_expiry():
    t = [0.0]
    r = DeviceRegistry(A, ttl=10, clock=lambda: t[0])
    events = []
    r.listeners.append(lambda k, d: events.append(k))
    assert [e[0] for e in r.seen(ann(), "10.0.0.5")] == ["found"]
    assert r.seen(ann(), "10.0.0.5", "mdns") == []  # same device via 2nd source: no dup
    assert len(r.devices()) == 1 and r.get(B).sources == {"udp", "mdns"}
    assert [e[0] for e in r.seen(ann(), "10.0.0.9")] == ["updated"]  # IP change
    assert r.get(B).ip == "10.0.0.9"
    t[0] = 5
    assert r.expire() == []
    t[0] = 20
    assert [e[0] for e in r.expire()] == ["lost"] and not r.get(B).online
    assert r.expire() == []  # not reported twice
    assert [e[0] for e in r.seen(ann(), "10.0.0.9")] == ["back"]
    assert events == ["found", "updated", "lost", "back"]


def test_registry_ignores_self_and_touch_and_manual():
    t = [0.0]
    r = DeviceRegistry(A, ttl=10, clock=lambda: t[0])
    assert r.seen(ann(did=A), "1.1.1.1") == [] and r.devices() == []
    r.set_manual(B, "192.168.1.50", 47000)
    assert r.get(B).manual and r.get(B).ip == "192.168.1.50"
    r.seen(ann(), "10.0.0.9")  # discovery refines it
    r.set_manual(B, "192.168.1.60", 47001)  # user override of known device
    assert (r.get(B).ip, r.get(B).port) == ("192.168.1.60", 47001)
    t[0] = 9
    r.touch(B)
    t[0] = 15
    assert r.expire() == []  # touch extended liveness


def test_udp_discovery_between_two_instances_and_query_refresh():
    async def go():
        ra, rb = DeviceRegistry(A, ttl=3), DeviceRegistry(B, ttl=3)
        da = UdpDiscovery(ra, ann(A, "Laptop", 6000), listen_port=0, targets=[], interval=0.2, listen_host="127.0.0.1")
        db = UdpDiscovery(rb, ann(B, "Phone", 6001), listen_port=0, targets=[], interval=0.2, listen_host="127.0.0.1")
        pa, pb = await da.start(), await db.start()
        da.targets, db.targets = [("127.0.0.1", pb)], [("127.0.0.1", pa)]
        await asyncio.sleep(0.6)
        assert ra.get(B) and ra.get(B).name == "Phone" and ra.get(B).port == 6001 and ra.get(B).ip == "127.0.0.1"
        assert rb.get(A) and rb.get(A).name == "Laptop"
        # refresh: C is a silent third party that only answers queries
        await db.stop()
        rc = DeviceRegistry("c" * 64, ttl=3)
        dc = UdpDiscovery(
            rc, ann("c" * 64, "Tablet", 6002), listen_port=0, targets=[], interval=999, listen_host="127.0.0.1"
        )
        pc = await dc.start()
        da.targets = [("127.0.0.1", pc)]
        da._task.cancel()  # stop periodic announce; rely on query reply
        await asyncio.sleep(0.05)
        da.refresh()
        await asyncio.sleep(0.3)
        assert ra.get("c" * 64) and ra.get("c" * 64).name == "Tablet"  # reply to query reached A
        await da.stop()
        await dc.stop()

    asyncio.run(asyncio.wait_for(go(), 15))


def test_udp_loopback_discovery_latency_is_measured():
    async def go():
        receiver = DeviceRegistry(A)
        sender = UdpDiscovery(
            receiver, ann(B), listen_port=0, targets=[], interval=0.1, listen_host="127.0.0.1"
        )
        listen_port = await sender.start()
        announcer = UdpDiscovery(
            DeviceRegistry(B), ann(B), listen_port=0, targets=[("127.0.0.1", listen_port)], interval=0.1,
            listen_host="127.0.0.1",
        )
        started = time.monotonic()
        await announcer.start()
        try:
            deadline = started + 3.0
            while receiver.get(B) is None and time.monotonic() < deadline:
                await asyncio.sleep(0.005)
            assert receiver.get(B) is not None
            elapsed_ms = (time.monotonic() - started) * 1000
            assert elapsed_ms < 1000, f"loopback discovery took {elapsed_ms:.1f} ms"
        finally:
            await sender.stop()
            await announcer.stop()

    asyncio.run(asyncio.wait_for(go(), 5))


def test_udp_flood_rate_limited_and_garbage_ignored():
    async def go():
        r = DeviceRegistry(A)
        d = UdpDiscovery(r, ann(A), listen_port=0, targets=[], interval=999, listen_host="127.0.0.1")
        port = await d.start()
        loop = asyncio.get_running_loop()
        tr, _ = await loop.create_datagram_endpoint(asyncio.DatagramProtocol, remote_addr=("127.0.0.1", port))
        for _ in range(200):
            tr.sendto(b"garbage")
        tr.sendto(encode_announce(ann()))
        await asyncio.sleep(0.3)
        assert d.dropped > 100
        tr.close()
        await d.stop()

    asyncio.run(asyncio.wait_for(go(), 10))


def test_hostname_roundtrip_optional_and_validated():
    a = Announce(B, "Phone", "android", "mobile", "0.1.0", 5000, "pixel-7")
    assert decode_packet(encode_announce(a))[1].hostname == "pixel-7"
    assert decode_packet(encode_announce(ann()))[1].hostname == ""  # older senders omit it
    base = json.loads(encode_announce(ann()))
    for bad in ("x" * 65, "a\nb", 5):
        with pytest.raises(AnnounceError):
            decode_packet(json.dumps({**base, "hostname": bad}).encode())
    r = DeviceRegistry(A)
    r.seen(a, "10.0.0.2")
    assert r.get(B).hostname == "pixel-7"
    assert [e[0] for e in r.seen(Announce(B, "Phone", "android", "mobile", "0.1.0", 5000, "renamed"), "10.0.0.2")] == [
        "updated"
    ]


def test_registry_is_bounded_against_flood():
    r = DeviceRegistry(A, max_devices=3)
    for i in range(10):
        r.seen(ann(did=f"{i:064x}"), "10.0.0.1")
    assert len(r.devices()) == 3 and r.rejected == 7
    # known devices still update at the cap
    assert r.seen(ann(did=f"{0:064x}", name="New"), "10.0.0.2") != [] and r.get(f"{0:064x}").name == "New"
