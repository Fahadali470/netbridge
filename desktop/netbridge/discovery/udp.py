"""UDP discovery: periodic announce + query/response. Works with broadcast, multicast or unicast targets."""
from __future__ import annotations

import asyncio
import logging
import socket
import time

from netbridge.security.guards import TokenBucket

from .announce import (Announce, AnnounceError, DISCOVERY_PORT, decode_packet,
                       encode_announce, encode_query)
from .registry import DeviceRegistry

log = logging.getLogger("netbridge.discovery.udp")


class _Proto(asyncio.DatagramProtocol):
    def __init__(self, owner: "UdpDiscovery"):
        self.owner = owner

    def datagram_received(self, data: bytes, addr) -> None:
        self.owner._on_packet(data, addr)


class UdpDiscovery:
    def __init__(self, registry: DeviceRegistry, announce: Announce, listen_port: int = DISCOVERY_PORT,
                 targets: list[tuple[str, int]] | None = None, interval: float = 5.0,
                 listen_host: str = "0.0.0.0"):
        self.registry, self.announce, self.listen_port = registry, announce, listen_port
        self.targets = targets if targets is not None else [("255.255.255.255", DISCOVERY_PORT)]
        self.interval, self.listen_host = interval, listen_host
        self._transport: asyncio.DatagramTransport | None = None
        self._task: asyncio.Task | None = None
        self._buckets: dict[str, TokenBucket] = {}
        self.dropped = 0

    async def start(self) -> int:
        loop = asyncio.get_running_loop()
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.bind((self.listen_host, self.listen_port))
        sock.setblocking(False)
        self._transport, _ = await loop.create_datagram_endpoint(lambda: _Proto(self), sock=sock)
        self.listen_port = sock.getsockname()[1]
        self._task = asyncio.create_task(self._loop())
        return self.listen_port

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
        if self._transport:
            self._transport.close()

    def _send(self, data: bytes, targets) -> None:
        for t in targets:
            try:
                self._transport.sendto(data, t)  # type: ignore[union-attr]
            except OSError as e:
                log.debug("send to %s failed: %s", t, e)

    def refresh(self) -> None:
        """Manual refresh: ask everyone to announce, and announce ourselves."""
        self._send(encode_query(), self.targets)
        self._send(encode_announce(self.announce), self.targets)

    async def _loop(self) -> None:
        while True:
            self._send(encode_announce(self.announce), self.targets)
            self.registry.expire()
            await asyncio.sleep(self.interval)

    def _allow(self, ip: str) -> bool:
        if len(self._buckets) > 1024:
            self._buckets.clear()
        b = self._buckets.setdefault(ip, TokenBucket(rate_per_sec=5, burst=20))
        return b.allow()

    def _on_packet(self, data: bytes, addr) -> None:
        ip = addr[0]
        if not self._allow(ip):
            self.dropped += 1
            return
        try:
            kind, ann = decode_packet(data)
        except AnnounceError as e:
            log.debug("bad packet from %s: %s", ip, e)
            return
        if kind == "query":
            self._send(encode_announce(self.announce), [addr])  # reply directly to the asker
        elif ann is not None:
            self.registry.seen(ann, ip, "udp")
