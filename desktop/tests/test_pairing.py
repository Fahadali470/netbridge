import asyncio
import json
import os
import stat

import pytest

from netbridge.net.node import Node
from netbridge.net.pairing_flow import PairingError, PairingRejected, PairingService, _commit
from netbridge.net.session import Session, SessionClosed
from netbridge.security import identity as idm
from netbridge.security.identity import fingerprint_der
from netbridge.security.pairing import new_nonce
from netbridge.security.tls import client_context, server_context
from netbridge.security.trust import TrustStore, TrustStoreError


@pytest.fixture()
def ids(tmp_path):
    return [idm.load_or_create(tmp_path / n, n) for n in ("a", "b", "c")]


def run(coro, t=30):
    return asyncio.run(asyncio.wait_for(coro, t))


def mk(ident, name, answer=True, ttl=5.0, gate=None):
    node = Node(ident, name)
    seen = {"sas": None, "info": None, "paired": []}

    async def confirm(info, sas):
        seen["sas"], seen["info"] = sas, info
        if gate:
            await gate.wait()
        return answer

    svc = PairingService(node, confirm, on_paired=lambda i, p: seen["paired"].append(i), ttl=ttl)
    return node, svc, seen


def test_pairing_success_then_mutual_tls(ids):
    async def go():
        (na, sa, ra), (nb, sb, rb) = mk(ids[0], "A"), mk(ids[1], "B")
        port = await sa.start("127.0.0.1")
        info = await sb.pair_with("127.0.0.1", port)
        await asyncio.sleep(0.1)
        assert info["device_id"] == ids[0].device_id and info["name"] == "A"
        assert ra["sas"] == rb["sas"] and len(ra["sas"]) == 6
        assert ra["info"]["device_id"] == ids[1].device_id
        assert len(ra["paired"]) == 1 and len(rb["paired"]) == 1
        assert na.is_allowed(ids[1].device_id) and nb.is_allowed(ids[0].device_id)
        await sa.stop()
        # now a normal pinned session works, using the live listener that learned the new cert
        got = asyncio.Event()

        async def on_sess(s):
            got.set()

        na.on_session = on_sess
        p2 = await na.start("127.0.0.1")
        s = await nb.connect("127.0.0.1", p2, ids[0].cert_pem)
        await asyncio.wait_for(got.wait(), 5)
        await s.close()
        await na.stop()

    run(go())


def test_listener_user_declines(ids):
    async def go():
        (na, sa, ra), (nb, sb, rb) = mk(ids[0], "A", answer=False), mk(ids[1], "B")
        port = await sa.start("127.0.0.1")
        with pytest.raises(PairingRejected):
            await sb.pair_with("127.0.0.1", port)
        assert not na.is_allowed(ids[1].device_id) and not nb.is_allowed(ids[0].device_id)
        assert not ra["paired"] and not rb["paired"]
        await sa.stop()

    run(go())


def test_initiator_user_declines(ids):
    async def go():
        (na, sa, _ra), (nb, sb, _rb) = mk(ids[0], "A"), mk(ids[1], "B", answer=False)
        port = await sa.start("127.0.0.1")
        with pytest.raises(PairingRejected):
            await sb.pair_with("127.0.0.1", port)
        await asyncio.sleep(0.2)
        assert not na.is_allowed(ids[1].device_id) and not nb.is_allowed(ids[0].device_id)
        await sa.stop()

    run(go())


async def raw_pairing_client(ident, port):
    ctx = client_context(ident, pairing=True)
    r, w = await asyncio.open_connection("127.0.0.1", port, ssl=ctx)
    fp = fingerprint_der(w.get_extra_info("ssl_object").getpeercert(True))
    return Session(r, w, fp, idle_timeout=3)


def _init_body(ident, nonce, name="evil"):
    return {
        "stage": "init",
        "commit": _commit(nonce, ident.device_id),
        "cert_pem": ident.cert_pem.decode(),
        "name": name,
        "os": "x",
        "device_type": "x",
        "app_version": "1",
    }


def test_reveal_not_matching_commit_rejected(ids):
    async def go():
        (na, sa, ra) = mk(ids[0], "A")
        port = await sa.start("127.0.0.1")
        s = await raw_pairing_client(ids[1], port)
        await s.send("pair_request", _init_body(ids[1], new_nonce()))
        offer = await s.recv(3)
        assert offer.body["stage"] == "offer"
        await s.send("pair_request", {"stage": "reveal", "nonce": new_nonce()})  # different nonce
        with pytest.raises(SessionClosed):
            await s.recv(3)
        assert ra["sas"] is None and not na.is_allowed(ids[1].device_id)
        await sa.stop()

    run(go())


def test_bad_certificates_and_fields_rejected(ids):
    async def go():
        (na, sa, ra) = mk(ids[0], "A")
        port = await sa.start("127.0.0.1")
        n = new_nonce()
        bad = [
            {**_init_body(ids[1], n), "cert_pem": "not a cert"},
            {**_init_body(ids[1], n), "cert_pem": "x" * 5000},
            {**_init_body(ids[1], n), "name": "x" * 100},
            {**_init_body(ids[1], n), "commit": "zz"},
            _init_body(ids[0], n),  # claims to be the listener itself
        ]
        for body in bad:
            s = await raw_pairing_client(ids[1], port)
            await s.send("pair_request", body)
            with pytest.raises(SessionClosed):
                await s.recv(3)
            await s.close()
            await asyncio.sleep(0.05)
        assert ra["sas"] is None
        await sa.stop()

    run(go())


def test_wrong_first_message_rejected(ids):
    async def go():
        (na, sa, ra) = mk(ids[0], "A")
        port = await sa.start("127.0.0.1")
        s = await raw_pairing_client(ids[1], port)
        await s.send("file_offer", {})
        with pytest.raises(SessionClosed):
            await s.recv(3)
        await sa.stop()

    run(go())


def test_offer_cert_must_match_tls_cert(ids):
    """A server that terminates TLS with one cert but offers another is rejected by the client."""

    async def go():
        nb, sb, rb = mk(ids[1], "B")
        ctx = server_context(ids[2], pairing=True)  # TLS cert = C

        async def handler(r, w):
            s = Session(r, w, "", 3)
            try:
                await s.recv(3)
                await s.send(
                    "pair_response",
                    {
                        "stage": "offer",
                        "nonce": new_nonce(),
                        "cert_pem": ids[0].cert_pem.decode(),  # offers A's cert
                        "name": "A",
                        "os": "x",
                        "device_type": "x",
                        "app_version": "1",
                    },
                )
                await s.recv(3)
            except Exception:
                pass
            finally:
                await s.close()

        srv = await asyncio.start_server(handler, "127.0.0.1", 0, ssl=ctx)
        port = srv.sockets[0].getsockname()[1]
        with pytest.raises(PairingError, match="TLS"):
            await sb.pair_with("127.0.0.1", port)
        assert rb["sas"] is None and not nb.is_allowed(ids[0].device_id)
        srv.close()
        await srv.wait_closed()

    run(go())


def test_self_pairing_rejected(ids):
    async def go():
        na, sa, ra = mk(ids[0], "A")
        port = await sa.start("127.0.0.1")
        with pytest.raises(PairingError):
            await sa.pair_with("127.0.0.1", port)
        await sa.stop()

    run(go())


def test_stalled_peer_times_out_and_listener_recovers(ids):
    async def go():
        (na, sa, ra) = mk(ids[0], "A", ttl=0.5)
        port = await sa.start("127.0.0.1")
        s = await raw_pairing_client(ids[1], port)  # connects, says nothing
        await asyncio.sleep(1.0)
        assert not sa._busy
        await s.close()
        nb, sb, rb = mk(ids[1], "B")
        await sb.pair_with("127.0.0.1", port)
        assert na.is_allowed(ids[1].device_id)
        await sa.stop()

    run(go())


def test_only_one_pairing_at_a_time(ids):
    async def go():
        gate = asyncio.Event()
        (na, sa, ra) = mk(ids[0], "A", gate=gate)
        port = await sa.start("127.0.0.1")
        nb, sb, rb = mk(ids[1], "B")
        t1 = asyncio.create_task(sb.pair_with("127.0.0.1", port))
        for _ in range(50):
            if ra["sas"]:
                break
            await asyncio.sleep(0.05)
        nc, sc, rc = mk(ids[2], "C")
        with pytest.raises(PairingError):
            await sc.pair_with("127.0.0.1", port)  # listener busy, closes
        gate.set()
        await t1
        assert na.is_allowed(ids[1].device_id) and not na.is_allowed(ids[2].device_id)
        await sa.stop()

    run(go())


def test_mitm_relay_yields_different_codes(ids):
    """A pairs with attacker M, M pairs with B. The users compare codes and see a mismatch."""

    async def go():
        a, b, m = ids
        (nM1, sM1, rM1) = mk(m, "M-for-A")
        (nM2, sM2, rM2) = mk(m, "M-for-B")
        (nB, sB, rB) = mk(b, "B")
        (nA, sA, rA) = mk(a, "A")
        pM, pB = await sM1.start("127.0.0.1"), await sB.start("127.0.0.1")
        # attacker leg 2 runs as initiator against B, leg 1 is A initiating against M
        await asyncio.gather(sA.pair_with("127.0.0.1", pM), sM2.pair_with("127.0.0.1", pB))
        assert rA["sas"] == rM1["sas"] and rM2["sas"] == rB["sas"]
        assert rA["sas"] != rB["sas"]  # what the humans on A and B compare
        await sM1.stop()
        await sB.stop()

    run(go())


def test_trust_store(tmp_path, ids):
    p = tmp_path / "t" / "trust.json"
    ts = TrustStore(p)
    fp = ts.add({"name": "Phone", "os": "android", "device_type": "mobile"}, ids[1].cert_pem)
    assert fp == ids[1].device_id
    if os.name == "posix":
        assert stat.S_IMODE(p.stat().st_mode) == 0o600
    ts2 = TrustStore(p)
    assert ts2.get(fp)["name"] == "Phone" and ts2.pem(fp) == ids[1].cert_pem
    ts2.set_blocked(fp, True)
    node = Node(ids[0], "A")
    TrustStore(p).apply_to(node)
    assert not node.is_allowed(fp)  # blocked persisted
    ts2.set_blocked(fp, False)
    TrustStore(p).apply_to(node)
    assert node.is_allowed(fp)
    assert ts2.remove(fp) and not ts2.remove(fp) and TrustStore(p).list() == {}


def test_trust_store_tamper_and_corruption(tmp_path, ids):
    p = tmp_path / "trust.json"
    ts = TrustStore(p)
    fp = ts.add({"name": "x"}, ids[1].cert_pem)
    data = json.loads(p.read_text())
    data["devices"][fp]["pem"] = ids[2].cert_pem.decode()  # swap in another cert under the same id
    p.write_text(json.dumps(data))
    with pytest.raises(TrustStoreError):
        TrustStore(p)
    p.write_text("{not json")
    with pytest.raises(TrustStoreError):
        TrustStore(p)
