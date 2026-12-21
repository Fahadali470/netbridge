import os
import socket
import ssl
import stat
import threading

import pytest

from netbridge.net.protocol import Message
from netbridge.security import identity as idm
from netbridge.security.guards import PeerRateLimiter, ReplayError, ReplayGuard, TokenBucket
from netbridge.security.pairing import PairingExpired, PairingFailed, PairingSession, compute_sas, new_nonce
from netbridge.security.tls import client_context, peer_fingerprint, server_context


@pytest.fixture(scope="module")
def ids(tmp_path_factory):
    d = tmp_path_factory.mktemp("ids")
    return [idm.load_or_create(d / n, n) for n in ("a", "b", "c")]


def test_identity_persist_and_perms(tmp_path, monkeypatch):
    # Explicitly exercise the protected-file fallback; the current host may have a real OS keyring.
    monkeypatch.setattr(idm, "_keyring_get", lambda _cert_path: None)
    monkeypatch.setattr(idm, "_keyring_set", lambda _cert_path, _key_pem: False)
    i1 = idm.load_or_create(tmp_path, "x")
    i2 = idm.load_or_create(tmp_path, "x")
    assert i1.device_id == i2.device_id and len(i1.device_id) == 64
    if os.name == "posix":
        assert stat.S_IMODE((tmp_path / "identity.key").stat().st_mode) == 0o600


def test_identity_uses_keyring_and_keeps_key_out_of_data_dir(tmp_path, monkeypatch):
    stored = {}

    def get(cert_path):
        return stored.get(cert_path.resolve())

    def put(cert_path, key_pem):
        stored[cert_path.resolve()] = key_pem
        return True

    monkeypatch.setattr(idm, "_keyring_get", get)
    monkeypatch.setattr(idm, "_keyring_set", put)
    first = idm.load_or_create(tmp_path, "keyring")
    second = idm.load_or_create(tmp_path, "keyring")
    assert first.device_id == second.device_id
    assert stored[tmp_path.joinpath("identity.crt").resolve()] == first.key_pem
    assert not (tmp_path / "identity.key").exists()


def test_legacy_identity_key_migrates_to_keyring(tmp_path, monkeypatch):
    legacy = idm._generate("legacy")
    (tmp_path / "identity.crt").write_bytes(legacy.cert_pem)
    (tmp_path / "identity.key").write_bytes(legacy.key_pem)
    stored = {}
    monkeypatch.setattr(idm, "_keyring_get", lambda cert_path: stored.get(cert_path.resolve()))

    def put(cert_path, key_pem):
        stored[cert_path.resolve()] = key_pem
        return True

    monkeypatch.setattr(idm, "_keyring_set", put)
    migrated = idm.load_or_create(tmp_path, "legacy")
    assert migrated.device_id == legacy.device_id
    assert stored[(tmp_path / "identity.crt").resolve()] == legacy.key_pem
    assert not (tmp_path / "identity.key").exists()


def test_identities_unique(ids):
    assert len({i.device_id for i in ids}) == 3


def _serve_once(ctx, result):
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]

    def run():
        try:
            conn, _ = srv.accept()
            with ctx.wrap_socket(conn, server_side=True) as s:
                result["peer"] = peer_fingerprint(s)
                s.sendall(s.recv(4))
        except Exception as e:
            result["err"] = e
        finally:
            srv.close()

    t = threading.Thread(target=run)
    t.start()
    return port, t


def _connect(ctx, port):
    with socket.create_connection(("127.0.0.1", port), timeout=5) as raw:
        with ctx.wrap_socket(raw) as s:
            s.sendall(b"ping")
            return s.recv(4), peer_fingerprint(s)


def test_mutual_tls_pinned_ok(ids):
    a, b, _ = ids
    res = {}
    port, t = _serve_once(server_context(a, [b.cert_pem]), res)
    data, srv_fp = _connect(client_context(b, [a.cert_pem]), port)
    t.join()
    assert data == b"ping" and srv_fp == a.device_id and res["peer"] == b.device_id


def test_unknown_client_rejected(ids):
    a, b, c = ids  # server trusts only b; c connects
    res = {}
    port, t = _serve_once(server_context(a, [b.cert_pem]), res)
    with pytest.raises((ssl.SSLError, ConnectionError, OSError)):
        _connect(client_context(c, [a.cert_pem]), port)
    t.join()
    assert "err" in res and "peer" not in res


def test_client_without_cert_rejected(ids):
    a, b, _ = ids
    res = {}
    port, t = _serve_once(server_context(a, [b.cert_pem]), res)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    with pytest.raises((ssl.SSLError, ConnectionError, OSError)):
        _connect(ctx, port)
    t.join()
    assert "peer" not in res


def test_wrong_server_pin_rejected(ids):
    a, b, c = ids  # client pins c but server is a
    res = {}
    port, t = _serve_once(server_context(a, [b.cert_pem]), res)
    with pytest.raises(ssl.SSLError):
        _connect(client_context(b, [c.cert_pem]), port)
    t.join()


def test_pairing_mode_exposes_client_fp_only_via_app_layer(ids):
    a, b, _ = ids
    res = {}
    port, t = _serve_once(server_context(a, pairing=True), res)
    data, srv_fp = _connect(client_context(b, pairing=True), port)
    t.join()
    assert data == b"ping" and srv_fp == a.device_id and res["peer"] is None


def test_tls12_refused(ids):
    a, b, _ = ids
    res = {}
    port, t = _serve_once(server_context(a, [b.cert_pem]), res)
    ctx = client_context(b, [a.cert_pem])
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.maximum_version = ssl.TLSVersion.TLSv1_2
    with pytest.raises(ssl.SSLError):
        _connect(ctx, port)
    t.join()


def test_sas_symmetric_and_mitm_differs(ids):
    a, b, m = ids
    na, nb = new_nonce(), new_nonce()
    assert compute_sas(a.device_id, b.device_id, na, nb) == compute_sas(b.device_id, a.device_id, nb, na)
    # MITM: A thinks it talks to M, B thinks it talks to M
    assert compute_sas(a.device_id, m.device_id, na, nb) != compute_sas(m.device_id, b.device_id, na, nb)
    assert len(compute_sas(a.device_id, b.device_id, na, nb)) == 6


def test_pairing_flow_and_expiry(ids):
    a, b, _ = ids
    t = [0.0]
    sa = PairingSession(a.device_id, b.device_id, _clock=lambda: t[0], created=0.0)
    sa.remote_nonce = "n"
    assert not sa.complete()
    sa.confirm_local(sa.sas())
    sa.confirm_remote()
    assert sa.complete()
    with pytest.raises(PairingFailed):
        PairingSession(a.device_id, b.device_id, remote_nonce="n").confirm_local("000000x")
    t[0] = 500.0
    with pytest.raises(PairingExpired):
        sa.confirm_remote()
    with pytest.raises(PairingExpired):
        sa.complete()


def _m(seq, id_="i", ts=1000):
    return Message("ping", seq=seq, id=id_, ts=ts)


def test_replay_guard():
    g = ReplayGuard(now_ms=lambda: 1000)
    g.check(_m(0, "a"))
    g.check(_m(1, "b"))
    with pytest.raises(ReplayError):
        g.check(_m(1, "c"))  # seq not increasing
    with pytest.raises(ReplayError):
        g.check(_m(0, "a"))  # replay of first
    with pytest.raises(ReplayError):
        g.check(_m(5, "d", ts=1000 + 120_000))  # too far in future
    with pytest.raises(ReplayError):
        g.check(_m(6, "e", ts=1000 - 120_000))  # too old
    g.check(_m(7, "f"))


def test_replay_duplicate_id_with_new_seq():
    g = ReplayGuard(now_ms=lambda: 1000)
    g.check(_m(0, "a"))
    with pytest.raises(ReplayError):
        g.check(_m(1, "a"))


def test_token_bucket():
    t = [0.0]
    b = TokenBucket(rate_per_sec=1, burst=2, clock=lambda: t[0])
    assert b.allow() and b.allow() and not b.allow()
    t[0] = 1.0
    assert b.allow() and not b.allow()


def test_peer_rate_limiter_is_per_ip_and_bounded():
    now = [0.0]
    limiter = PeerRateLimiter(rate_per_sec=1, burst=2, max_peers=2, clock=lambda: now[0])
    assert limiter.allow("192.0.2.1")
    assert limiter.allow("192.0.2.1")
    assert not limiter.allow("192.0.2.1")
    assert limiter.allow("192.0.2.2")
    assert limiter.allow("192.0.2.3")  # oldest bucket is evicted at the configured bound
    now[0] = 1.0
    assert limiter.allow("192.0.2.3")
