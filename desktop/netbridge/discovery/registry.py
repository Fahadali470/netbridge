"""Registry of discovered devices: dedupes by device_id, tracks address changes and liveness."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field

from .announce import Announce


@dataclass
class Device:
    device_id: str
    name: str
    os: str
    device_type: str
    app_version: str
    ip: str
    port: int
    hostname: str = ""
    online: bool = True
    last_seen: float = 0.0
    sources: set[str] = field(default_factory=set)
    manual: bool = False


Event = tuple[str, Device]  # ("found" | "updated" | "back" | "lost", device)


class DeviceRegistry:
    def __init__(
        self, own_id: str, ttl: float = 15.0, clock: Callable[[], float] = time.monotonic, max_devices: int = 512
    ):
        self.own_id, self.ttl, self._clock = own_id, ttl, clock
        self.max_devices, self.rejected = max_devices, 0
        self._devices: dict[str, Device] = {}
        self.listeners: list[Callable[[str, Device], None]] = []

    def _emit(self, events: list[Event]) -> list[Event]:
        for kind, dev in events:
            for cb in self.listeners:
                cb(kind, dev)
        return events

    def seen(self, ann: Announce, ip: str, source: str = "udp") -> list[Event]:
        if ann.device_id == self.own_id:
            return []
        now = self._clock()
        dev = self._devices.get(ann.device_id)
        if dev is None:
            if len(self._devices) >= self.max_devices:  # bound memory against spoofed floods
                self.rejected += 1
                return []
            dev = Device(
                ann.device_id,
                ann.name,
                ann.os,
                ann.device_type,
                ann.app_version,
                ip,
                ann.port,
                ann.hostname,
                True,
                now,
                {source},
            )
            self._devices[ann.device_id] = dev
            return self._emit([("found", dev)])
        events: list[Event] = []
        changed = (dev.ip, dev.port, dev.name, dev.os, dev.app_version, dev.hostname) != (
            ip,
            ann.port,
            ann.name,
            ann.os,
            ann.app_version,
            ann.hostname,
        )
        was_offline = not dev.online
        dev.ip, dev.port, dev.name, dev.os = ip, ann.port, ann.name, ann.os
        dev.device_type, dev.app_version, dev.hostname = ann.device_type, ann.app_version, ann.hostname
        dev.online, dev.last_seen = True, now
        dev.sources.add(source)
        if was_offline:
            events.append(("back", dev))
        elif changed:
            events.append(("updated", dev))
        return self._emit(events)

    def set_manual(self, device_id: str, ip: str, port: int, name: str = "manual") -> list[Event]:
        """User supplied an address for a device where discovery fails."""
        ann = Announce(device_id, name, "unknown", "unknown", "unknown", port)
        evs = self.seen(ann, ip, "manual")
        dev = self._devices.get(device_id)
        if dev:
            dev.manual = True
            if not evs:  # already known: manual address takes effect
                dev.ip, dev.port = ip, port
        return evs

    def mark_gone(self, device_id: str, source: str) -> list[Event]:
        """A discovery source (e.g. mDNS) reported removal."""
        dev = self._devices.get(device_id)
        if not dev:
            return []
        dev.sources.discard(source)
        return []  # liveness is decided by expire(); a service removal alone is only a hint

    def expire(self) -> list[Event]:
        now, events = self._clock(), []
        for dev in self._devices.values():
            if dev.online and now - dev.last_seen > self.ttl:
                dev.online = False
                events.append(("lost", dev))
        return self._emit(events)

    def touch(self, device_id: str) -> None:
        """Called when an authenticated session proves the device is alive."""
        dev = self._devices.get(device_id)
        if dev:
            dev.last_seen, dev.online = self._clock(), True

    def devices(self) -> list[Device]:
        return sorted(self._devices.values(), key=lambda d: (not d.online, d.name.lower()))

    def get(self, device_id: str) -> Device | None:
        return self._devices.get(device_id)
