import asyncio

from netbridge.discovery.announce import Announce
from netbridge.discovery.mdns import MdnsDiscovery
from netbridge.discovery.registry import DeviceRegistry

A, B = "a" * 64, "b" * 64


def test_mdns_two_instances_discover_each_other():
    async def go():
        ra, rb = DeviceRegistry(A), DeviceRegistry(B)
        ma = MdnsDiscovery(
            ra,
            Announce(A, "Laptop", "linux", "desktop", "0.1.0", 6000),
            advertise_ip="127.0.0.1",
            interfaces=["127.0.0.1"],
        )
        mb = MdnsDiscovery(
            rb,
            Announce(B, "Phone", "android", "mobile", "0.1.0", 6001),
            advertise_ip="127.0.0.1",
            interfaces=["127.0.0.1"],
        )
        await ma.start()
        await mb.start()
        for _ in range(100):
            if ra.get(B) and rb.get(A):
                break
            await asyncio.sleep(0.1)
        try:
            assert ra.get(B) and ra.get(B).port == 6001 and ra.get(B).name == "Phone" and "mdns" in ra.get(B).sources
            assert rb.get(A) and rb.get(A).os == "linux"
            assert ra.get(A) is None  # own advertisement ignored
        finally:
            await ma.stop()
            await mb.stop()

    asyncio.run(asyncio.wait_for(go(), 30))
