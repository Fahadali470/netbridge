"""mDNS/DNS-SD discovery via python-zeroconf. Service type: _netbridge._tcp.local."""

from __future__ import annotations

import asyncio
import logging
import socket

from zeroconf import ServiceStateChange
from zeroconf.asyncio import AsyncServiceBrowser, AsyncServiceInfo, AsyncZeroconf

from .announce import Announce, AnnounceError, parse_fields
from .registry import DeviceRegistry

SERVICE_TYPE = "_netbridge._tcp.local."
log = logging.getLogger("netbridge.discovery.mdns")


class MdnsDiscovery:
    def __init__(self, registry: DeviceRegistry, announce: Announce, advertise_ip: str | None = None, interfaces=None):
        self.registry, self.announce, self.advertise_ip = registry, announce, advertise_ip
        self._interfaces = interfaces
        self._azc: AsyncZeroconf | None = None
        self._browser: AsyncServiceBrowser | None = None
        self._info: AsyncServiceInfo | None = None
        self._tasks: set[asyncio.Task] = set()

    async def start(self) -> None:
        kwargs = {"interfaces": self._interfaces} if self._interfaces else {}
        self._azc = AsyncZeroconf(**kwargs)
        a = self.announce
        props = {
            "device_id": a.device_id,
            "name": a.name,
            "os": a.os,
            "device_type": a.device_type,
            "app_version": a.app_version,
        }
        if a.hostname:
            props["hostname"] = a.hostname
        ip = self.advertise_ip or "127.0.0.1"
        self._info = AsyncServiceInfo(
            SERVICE_TYPE,
            f"nb-{a.device_id[:12]}.{SERVICE_TYPE}",
            port=a.port,
            addresses=[socket.inet_aton(ip)],
            properties=props,
        )
        await self._azc.async_register_service(self._info)
        self._browser = AsyncServiceBrowser(self._azc.zeroconf, SERVICE_TYPE, handlers=[self._on_change])

    def _on_change(self, zeroconf, service_type, name, state_change) -> None:
        if state_change in (ServiceStateChange.Added, ServiceStateChange.Updated):
            t = asyncio.ensure_future(self._resolve(name))
            self._tasks.add(t)
            t.add_done_callback(self._tasks.discard)

    async def _resolve(self, name: str) -> None:
        assert self._azc
        info = AsyncServiceInfo(SERVICE_TYPE, name)
        if not await info.async_request(self._azc.zeroconf, 3000):
            return
        props = {k.decode(): (v.decode() if v is not None else "") for k, v in info.properties.items()}
        try:
            ann = parse_fields({**props, "port": info.port})
        except AnnounceError as e:
            log.debug("ignoring bad mDNS record %s: %s", name, e)
            return
        addrs = info.parsed_addresses()
        if addrs:
            self.registry.seen(ann, addrs[0], "mdns")

    async def stop(self) -> None:
        if self._browser:
            await self._browser.async_cancel()
        if self._azc and self._info:
            goodbyes = await self._azc.async_unregister_service(self._info)
            await goodbyes
        if self._azc:
            await self._azc.async_close()
