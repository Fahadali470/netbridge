"""Node: listens for and opens pinned mutual-TLS sessions and performs the hello handshake."""

from __future__ import annotations

import asyncio
import logging
import ssl
from collections.abc import Awaitable, Callable

from netbridge.net.protocol import MIN_SUPPORTED_VERSION, PROTOCOL_VERSION, Message, ProtocolError
from netbridge.net.session import Session, SessionClosed
from netbridge.security.identity import Identity, fingerprint_der, fingerprint_pem
from netbridge.security.guards import PeerRateLimiter
from netbridge.security.tls import client_context, server_context

log = logging.getLogger("netbridge.node")
HANDSHAKE_TIMEOUT = 10.0
from netbridge import __version__ as APP_VERSION  # noqa: E402  (single source of truth)

SessionHandler = Callable[[Session], Awaitable[None]]


class HandshakeError(Exception):
    pass


class Node:
    def __init__(
        self,
        identity: Identity,
        name: str,
        os_name: str = "linux",
        device_type: str = "desktop",
        idle_timeout: float = 30.0,
    ):
        self.identity, self.name, self.os_name, self.device_type = identity, name, os_name, device_type
        self.idle_timeout = idle_timeout
        self._trusted: dict[str, bytes] = {}
        self._blocked: set[str] = set()
        self._server: asyncio.AbstractServer | None = None
        self._server_ctx: ssl.SSLContext | None = None
        self.on_session: SessionHandler | None = None
        self.on_security_alert: Callable[[str, str], None] | None = None
        self.port = 0
        # Callback runs after TLS setup; this bounds accepted app sessions per source IP.
        self._accept_limiter = PeerRateLimiter(rate_per_sec=2.0, burst=8, max_peers=512)

    # ---- trust management -------------------------------------------------
    def trust(self, pem: bytes) -> str:
        fp = fingerprint_pem(pem)
        self._trusted[fp] = pem
        self._blocked.discard(fp)
        if self._server_ctx is not None:  # live server picks up new certs for new handshakes
            self._server_ctx.load_verify_locations(cadata=pem.decode())
        return fp

    def block(self, fp: str) -> None:
        self._blocked.add(fp)

    def is_allowed(self, fp: str) -> bool:
        return fp in self._trusted and fp not in self._blocked

    # ---- hello ------------------------------------------------------------
    def _hello_body(self) -> dict:
        return {
            "device_id": self.identity.device_id,
            "name": self.name,
            "os": self.os_name,
            "device_type": self.device_type,
            "app_version": APP_VERSION,
            "versions": list(range(MIN_SUPPORTED_VERSION, PROTOCOL_VERSION + 1)),
        }

    def _check_hello(self, sess: Session, msg: Message) -> int:
        b = msg.body
        if b.get("device_id") != sess.peer_fp:
            raise HandshakeError("hello device_id does not match TLS certificate")
        versions = b.get("versions")
        if not (
            isinstance(versions, list)
            and versions
            and all(isinstance(v, int) and not isinstance(v, bool) for v in versions)
        ):
            raise HandshakeError("invalid versions list")
        common = set(versions) & set(range(MIN_SUPPORTED_VERSION, PROTOCOL_VERSION + 1))
        if not common:
            raise HandshakeError("no common protocol version")
        for k in ("name", "os", "device_type", "app_version"):
            if not isinstance(b.get(k), str) or len(b[k]) > 128:
                raise HandshakeError(f"invalid field: {k}")
        sess.peer_info = {k: b[k] for k in ("device_id", "name", "os", "device_type", "app_version")}
        return max(common)

    async def _server_handshake(self, sess: Session) -> None:
        msg = await sess.recv(HANDSHAKE_TIMEOUT)
        if not isinstance(msg, Message) or msg.type != "hello":
            raise HandshakeError("first message must be hello")
        try:
            sess.version = self._check_hello(sess, msg)
        except HandshakeError as e:
            await sess.send("error", {"code": "handshake_failed", "message": str(e)})
            raise
        await sess.send("hello_ack", {**self._hello_body(), "version": sess.version})

    async def _client_handshake(self, sess: Session) -> None:
        await sess.send("hello", self._hello_body())
        msg = await sess.recv(HANDSHAKE_TIMEOUT)
        if not isinstance(msg, Message):
            raise HandshakeError("unexpected data during handshake")
        if msg.type == "error":
            raise HandshakeError(f"peer rejected handshake: {msg.body.get('message')}")
        if msg.type != "hello_ack":
            raise HandshakeError("expected hello_ack")
        sess.version = self._check_hello(sess, msg)

    # ---- server -----------------------------------------------------------
    async def start(self, host: str = "0.0.0.0", port: int = 0) -> int:
        self._server_ctx = server_context(self.identity, self._trusted.values())
        self._server = await asyncio.start_server(
            self._accept, host, port, ssl=self._server_ctx, ssl_handshake_timeout=HANDSHAKE_TIMEOUT
        )
        self.port = self._server.sockets[0].getsockname()[1]
        return self.port

    async def stop(self) -> None:
        if self._server:
            self._server.close()
            await self._server.wait_closed()

    async def _accept(self, reader, writer) -> None:
        sess = None
        try:
            peer = writer.get_extra_info("peername")
            peer_ip = str(peer[0]) if isinstance(peer, tuple) and peer else "unknown"
            if not self._accept_limiter.allow(peer_ip):
                log.warning("rate limited incoming connection from %s", peer_ip)
                writer.close()
                return
            fp = _peer_fp(writer)
            if fp is None or not self.is_allowed(fp):
                log.warning("rejected connection from untrusted/blocked device %s", fp)
                if self.on_security_alert is not None:
                    self.on_security_alert(
                        "untrusted_connection",
                        f"Rejected untrusted or blocked device ({(fp or 'no-cert')[:12]})",
                    )
                writer.close()
                return
            sess = Session(reader, writer, fp, self.idle_timeout)
            await self._server_handshake(sess)
            if self.on_session:
                await self.on_session(sess)
        except (HandshakeError, SessionClosed, ProtocolError, ConnectionError, OSError) as e:
            log.warning("incoming session failed: %s", e)
            if isinstance(e, (HandshakeError, ProtocolError)) and self.on_security_alert is not None:
                self.on_security_alert("session_security_error", str(e))
        finally:
            if sess:
                await sess.close()
            else:
                writer.close()

    # ---- client -----------------------------------------------------------
    async def connect(self, host: str, port: int, peer_pem: bytes) -> Session:
        """Open a session to an already-paired device (pinned to peer_pem)."""
        expected = fingerprint_pem(peer_pem)
        if expected in self._blocked:
            raise HandshakeError("device is blocked")
        ctx = client_context(self.identity, [peer_pem])
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port, ssl=ctx, ssl_handshake_timeout=HANDSHAKE_TIMEOUT), HANDSHAKE_TIMEOUT
        )
        fp = _peer_fp(writer)
        sess = Session(reader, writer, fp or "", self.idle_timeout)
        try:
            if fp != expected:
                raise HandshakeError("server certificate does not match pinned device")
            await self._client_handshake(sess)
        except BaseException:
            await sess.close()
            raise
        return sess


def _peer_fp(writer: asyncio.StreamWriter) -> str | None:
    ssl_obj = writer.get_extra_info("ssl_object")
    der = ssl_obj.getpeercert(binary_form=True) if ssl_obj else None
    return fingerprint_der(der) if der else None
