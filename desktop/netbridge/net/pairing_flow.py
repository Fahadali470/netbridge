"""Pairing over a pairing-mode TLS channel with commit-reveal nonces and a user-compared 6-digit code.

  C -> S  pair_request {stage:init, commit, cert_pem, info}
  S -> C  pair_response {stage:offer, cert_pem, nonce, info}      (C checks cert == TLS cert it saw)
  C -> S  pair_request {stage:reveal, nonce}                      (S checks against commit)
  both compute SAS = f(fp_c, fp_s, nonce_c, nonce_s); each user compares codes
  each side:  confirm (stage:confirm) or decline (stage:reject / cancel)
  a side trusts the peer only after its own user confirmed AND the peer's confirm arrived.
The commit stops an attacker from grinding a nonce to force equal codes on both legs.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import inspect
import logging
import re
from collections.abc import Awaitable, Callable

from cryptography import x509

from netbridge.net.node import APP_VERSION, Node
from netbridge.net.protocol import Message, ProtocolError
from netbridge.net.session import Session, SessionClosed
from netbridge.security.identity import fingerprint_pem
from netbridge.security.pairing import PairingSession, new_nonce
from netbridge.security.tls import client_context, server_context

log = logging.getLogger("netbridge.pairing")
_HEX32 = re.compile(r"^[0-9a-f]{32}$")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
MAX_PEM = 4096

ConfirmCb = Callable[[dict, str], Awaitable[bool]]


class PairingError(Exception):
    pass


class PairingRejected(PairingError):
    pass


def _commit(nonce: str, fp: str) -> str:
    return hashlib.sha256(f"nb-pair-commit|{nonce}|{fp}".encode()).hexdigest()


def _peer_from(body: dict) -> tuple[dict, bytes]:
    pem = body.get("cert_pem")
    if not isinstance(pem, str) or not pem or len(pem) > MAX_PEM:
        raise PairingError("missing or oversized certificate")
    try:
        x509.load_pem_x509_certificate(pem.encode())
        fp = fingerprint_pem(pem)
    except ValueError as e:
        raise PairingError("invalid certificate") from e
    info = {"device_id": fp}
    for k in ("name", "os", "device_type", "app_version"):
        v = body.get(k)
        if not isinstance(v, str) or not v or len(v) > 64:
            raise PairingError(f"invalid field: {k}")
        info[k] = v
    return info, pem.encode()


def _stage(msg, kinds: tuple[str, ...], stage: tuple[str, ...]) -> Message:
    if not isinstance(msg, Message) or msg.type not in kinds:
        raise PairingError("unexpected message during pairing")
    s = msg.body.get("stage")
    if s in ("reject", "cancel"):
        raise PairingRejected("peer declined pairing")
    if s not in stage:
        raise PairingError(f"unexpected stage: {s!r}")
    return msg


class PairingService:
    def __init__(
        self,
        node: Node,
        confirm: ConfirmCb,
        on_paired: Callable[[dict, bytes], Awaitable | None] | None = None,
        ttl: float = 120.0,
    ):
        self.node, self.confirm, self.on_paired, self.ttl = node, confirm, on_paired, ttl
        self._server: asyncio.AbstractServer | None = None
        self._busy = False
        self.port = 0

    def _own_info(self) -> dict:
        n = self.node
        return {
            "cert_pem": n.identity.cert_pem.decode(),
            "name": n.name,
            "os": n.os_name,
            "device_type": n.device_type,
            "app_version": APP_VERSION,
        }

    async def _finish(self, info: dict, pem: bytes) -> None:
        self.node.trust(pem)
        if self.on_paired:
            r = self.on_paired(info, pem)
            if inspect.isawaitable(r):
                await r

    # ---- listener (device showing "pairing mode") --------------------------
    async def start(self, host: str = "0.0.0.0", port: int = 0) -> int:
        ctx = server_context(self.node.identity, pairing=True)
        self._server = await asyncio.start_server(self._accept, host, port, ssl=ctx, ssl_handshake_timeout=10)
        self.port = self._server.sockets[0].getsockname()[1]
        return self.port

    async def stop(self) -> None:
        if self._server:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def _accept(self, reader, writer) -> None:
        if self._busy:  # one pairing at a time
            writer.close()
            return
        self._busy = True
        sess = Session(reader, writer, "", idle_timeout=self.ttl)
        try:
            await asyncio.wait_for(self._serve(sess), self.ttl)
        except (TimeoutError, PairingError, SessionClosed, ProtocolError, ConnectionError, OSError) as e:
            log.warning("pairing (listener) failed: %s", e)
        finally:
            self._busy = False
            await sess.close()

    async def _serve(self, sess: Session) -> None:
        own_fp = self.node.identity.device_id
        msg = _stage(await sess.recv(10), ("pair_request",), ("init",))
        peer_info, peer_pem = _peer_from(msg.body)
        commit = msg.body.get("commit")
        if not isinstance(commit, str) or not _HEX64.match(commit):
            raise PairingError("invalid commit")
        if peer_info["device_id"] == own_fp:
            raise PairingError("cannot pair with self")
        ns = new_nonce()
        await sess.send("pair_response", {"stage": "offer", "nonce": ns, **self._own_info()})
        msg = _stage(await sess.recv(30), ("pair_request",), ("reveal",))
        nc = msg.body.get("nonce")
        if not isinstance(nc, str) or not _HEX32.match(nc):
            raise PairingError("invalid nonce")
        if not hmac.compare_digest(_commit(nc, peer_info["device_id"]), commit):
            raise PairingError("nonce does not match commitment")
        ps = PairingSession(own_fp, peer_info["device_id"], local_nonce=ns, remote_nonce=nc, ttl=self.ttl)
        await self._decide_and_finish(sess, ps, peer_info, peer_pem, "pair_response", "pair_request")

    # ---- initiator --------------------------------------------------------
    async def pair_with(self, host: str, port: int) -> dict:
        """Returns the peer's info dict once both users confirmed the codes."""
        ctx = client_context(self.node.identity, pairing=True)
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port, ssl=ctx, ssl_handshake_timeout=10), 10
        )
        ssl_obj = writer.get_extra_info("ssl_object")
        from netbridge.security.identity import fingerprint_der

        tls_fp = fingerprint_der(ssl_obj.getpeercert(binary_form=True))
        sess = Session(reader, writer, tls_fp, idle_timeout=self.ttl)
        try:
            return await asyncio.wait_for(self._initiate(sess, tls_fp), self.ttl)
        except TimeoutError as e:
            raise PairingError("pairing timed out") from e
        except (SessionClosed, ProtocolError) as e:
            raise PairingError(str(e)) from e
        finally:
            await sess.close()

    async def _initiate(self, sess: Session, tls_fp: str) -> dict:
        own_fp = self.node.identity.device_id
        nc = new_nonce()
        await sess.send("pair_request", {"stage": "init", "commit": _commit(nc, own_fp), **self._own_info()})
        msg = _stage(await sess.recv(10), ("pair_response",), ("offer",))
        peer_info, peer_pem = _peer_from(msg.body)
        if peer_info["device_id"] != tls_fp:
            raise PairingError("certificate in offer does not match the TLS connection")
        ns = msg.body.get("nonce")
        if not isinstance(ns, str) or not _HEX32.match(ns):
            raise PairingError("invalid nonce")
        await sess.send("pair_request", {"stage": "reveal", "nonce": nc})
        ps = PairingSession(own_fp, peer_info["device_id"], local_nonce=nc, remote_nonce=ns, ttl=self.ttl)
        await self._decide_and_finish(sess, ps, peer_info, peer_pem, "pair_request", "pair_response")
        return peer_info

    # ---- shared tail ------------------------------------------------------
    async def _decide_and_finish(
        self, sess, ps: PairingSession, peer_info, peer_pem, send_type: str, recv_type: str
    ) -> None:
        sas = ps.sas()
        ok = await self.confirm(peer_info, sas)
        if not ok:
            await sess.send(send_type, {"stage": "reject"})
            raise PairingRejected("declined locally")
        ps.confirm_local()
        await sess.send(send_type, {"stage": "confirm"})
        _stage(await sess.recv(self.ttl), (recv_type,), ("confirm",))
        ps.confirm_remote()
        if not ps.complete():
            raise PairingError("pairing incomplete")
        await self._finish(peer_info, peer_pem)
