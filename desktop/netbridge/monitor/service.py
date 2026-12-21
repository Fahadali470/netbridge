"""Real-time network & peer connectivity monitor."""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from .probes import (
    LocalNetworkSnapshot,
    classify_network_state,
    classify_peer_state,
    default_internet_probe,
    inspect_local_network,
    probe_tcp,
)

LocalInspector = Callable[[], LocalNetworkSnapshot]
InternetProbe = Callable[[], Awaitable[bool]]
PeerProbe = Callable[[str, int], Awaitable[str]]


@dataclass
class NetworkEvent:
    ts: int
    event: str
    device_id: str = ""
    detail: str = ""


@dataclass
class PeerMetrics:
    device_id: str
    status: str = "offline"  # connected | discovered | app_unavailable | device_unreachable | offline
    last_rtt_ms: float | None = None
    rtt_samples: deque[float] = field(default_factory=lambda: deque(maxlen=60))
    connect_count: int = 0
    disconnect_count: int = 0
    last_connected_at: int | None = None
    last_disconnected_at: int | None = None
    last_seen_at: int | None = None
    last_ip: str = ""
    last_port: int = 0
    active_transfers: int = 0
    bytes_transferred: int = 0
    ever_connected: bool = False

    @property
    def avg_rtt_ms(self) -> float | None:
        if not self.rtt_samples:
            return None
        return sum(self.rtt_samples) / len(self.rtt_samples)

    @property
    def min_rtt_ms(self) -> float | None:
        return min(self.rtt_samples) if self.rtt_samples else None

    @property
    def max_rtt_ms(self) -> float | None:
        return max(self.rtt_samples) if self.rtt_samples else None


class NetworkMonitor:
    """Tracks LAN/internet status, IP changes, per-peer RTT/state transitions, and transfer activity."""

    def __init__(
        self,
        *,
        local_inspector: LocalInspector = inspect_local_network,
        internet_probe: InternetProbe = default_internet_probe,
        peer_probe: PeerProbe = probe_tcp,
        check_internet_by_default: bool = False,
        max_events: int = 300,
    ):
        self._local_inspector = local_inspector
        self._internet_probe = internet_probe
        self._peer_probe = peer_probe
        self.check_internet_by_default = check_internet_by_default
        self.paused = False

        self._lock = threading.RLock()
        self._snapshot: LocalNetworkSnapshot = local_inspector()
        self._internet_up: bool | None = None
        self._network_state: str = classify_network_state(self._snapshot.local_up, None)
        self._peers: dict[str, PeerMetrics] = {}
        self._events: deque[NetworkEvent] = deque(maxlen=max(10, max_events))
        self.listeners: list[Callable[[NetworkEvent], None]] = []

    def _emit(self, event: str, device_id: str = "", detail: str = "") -> NetworkEvent:
        ev = NetworkEvent(ts=int(time.time()), event=event, device_id=device_id, detail=detail)
        with self._lock:
            self._events.appendleft(ev)
        for cb in list(self.listeners):
            cb(ev)
        return ev

    def _peer(self, fp: str) -> PeerMetrics:
        pm = self._peers.get(fp)
        if pm is None:
            pm = PeerMetrics(device_id=fp)
            self._peers[fp] = pm
        return pm

    def pause(self) -> None:
        self.paused = True

    def resume(self) -> None:
        self.paused = False

    # ---- peer events -------------------------------------------------------
    def on_peer_connected(self, fp: str, ip: str = "", port: int = 0) -> None:
        with self._lock:
            pm = self._peer(fp)
            reconnected = pm.ever_connected and pm.status != "connected"
            pm.ever_connected = True
            pm.status = "connected"
            pm.connect_count += 1
            pm.last_connected_at = int(time.time())
            pm.last_seen_at = pm.last_connected_at
            if ip:
                pm.last_ip = ip
            if port:
                pm.last_port = port
        self._emit("peer_reconnected" if reconnected else "peer_connected", fp, ip)

    def on_peer_disconnected(self, fp: str, reason: str = "") -> None:
        with self._lock:
            pm = self._peer(fp)
            pm.status = "offline"
            pm.disconnect_count += 1
            pm.last_disconnected_at = int(time.time())
        self._emit("peer_disconnected", fp, reason)

    def on_peer_rtt(self, fp: str, rtt_ms: float) -> None:
        with self._lock:
            pm = self._peer(fp)
            pm.last_rtt_ms = float(rtt_ms)
            pm.rtt_samples.append(float(rtt_ms))
            pm.last_seen_at = int(time.time())

    def on_discovery_event(self, kind: str, fp: str, ip: str = "", port: int = 0) -> None:
        with self._lock:
            pm = self._peer(fp)
            if ip:
                if pm.last_ip and pm.last_ip != ip:
                    self._emit("peer_ip_changed", fp, f"{pm.last_ip} -> {ip}")
                pm.last_ip = ip
            if port:
                pm.last_port = port
            if kind in ("found", "updated", "back"):
                pm.last_seen_at = int(time.time())
                if pm.status != "connected":
                    pm.status = "discovered"
            elif kind == "lost" and pm.status != "connected":
                pm.status = "offline"

    def on_transfer_activity(self, fp: str, active_count: int, bytes_delta: int = 0) -> None:
        if not fp:
            return
        with self._lock:
            pm = self._peer(fp)
            pm.active_transfers = max(0, int(active_count))
            if bytes_delta > 0:
                pm.bytes_transferred += int(bytes_delta)

    # ---- connectivity checks -----------------------------------------------
    async def check_now(
        self,
        *,
        check_internet: bool | None = None,
        peer_targets: dict[str, tuple[str, int]] | None = None,
    ) -> dict[str, object]:
        snap = self._local_inspector()
        do_inet = self.check_internet_by_default if check_internet is None else check_internet
        inet: bool | None = None
        if snap.local_up and do_inet:
            inet = await self._internet_probe()
        elif not snap.local_up:
            inet = False

        new_state = classify_network_state(snap.local_up, inet)
        events_to_emit: list[tuple[str, str, str]] = []
        with self._lock:
            old_snap = self._snapshot
            old_state = self._network_state
            self._snapshot = snap
            self._internet_up = inet
            self._network_state = new_state
            if snap.primary_ip != old_snap.primary_ip:
                events_to_emit.append(("ip_changed", "", f"{old_snap.primary_ip} -> {snap.primary_ip}"))
            if new_state != old_state:
                events_to_emit.append((new_state, "", snap.primary_ip))

        for ev_name, dev_id, detail in events_to_emit:
            self._emit(ev_name, dev_id, detail)

        if peer_targets:
            for fp, (host, port) in peer_targets.items():
                with self._lock:
                    pm = self._peer(fp)
                    already_connected = pm.status == "connected"
                if already_connected:
                    continue
                probe_res = await self._peer_probe(host, port)
                peer_st = classify_peer_state(
                    connected=False,
                    discovered_online=(probe_res == "reachable"),
                    tcp_probe=probe_res,
                )
                with self._lock:
                    pm = self._peer(fp)
                    prev = pm.status
                    pm.status = peer_st
                    pm.last_ip = host
                    pm.last_port = port
                if peer_st != prev and peer_st in ("app_unavailable", "device_unreachable"):
                    self._emit(f"peer_{peer_st}", fp, f"{host}:{port}")

        return self.snapshot()

    def snapshot(self) -> dict[str, object]:
        with self._lock:
            return {
                "hostname": self._snapshot.hostname,
                "primary_ip": self._snapshot.primary_ip,
                "addresses": list(self._snapshot.addresses),
                "local_up": self._snapshot.local_up,
                "has_default_route": self._snapshot.has_default_route,
                "internet_up": self._internet_up,
                "network_state": self._network_state,
                "paused": self.paused,
            }

    def peer_metrics(self, fp: str) -> PeerMetrics | None:
        with self._lock:
            return self._peers.get(fp)

    def all_peer_metrics(self) -> dict[str, PeerMetrics]:
        with self._lock:
            return dict(self._peers)

    def events(self, limit: int = 100) -> list[NetworkEvent]:
        with self._lock:
            return list(self._events)[: max(1, min(limit, 500))]

    def stats(self) -> dict[str, object]:
        with self._lock:
            peers = list(self._peers.values())
            rtts = [p.last_rtt_ms for p in peers if p.last_rtt_ms is not None]
            return {
                "network_state": self._network_state,
                "local_up": self._snapshot.local_up,
                "internet_up": self._internet_up,
                "connected_peers": sum(1 for p in peers if p.status == "connected"),
                "discovered_peers": sum(1 for p in peers if p.status == "discovered"),
                "unreachable_peers": sum(1 for p in peers if p.status in ("device_unreachable", "app_unavailable")),
                "total_connects": sum(p.connect_count for p in peers),
                "total_disconnects": sum(p.disconnect_count for p in peers),
                "avg_rtt_ms": (sum(rtts) / len(rtts)) if rtts else None,
                "active_transfers": sum(p.active_transfers for p in peers),
                "bytes_transferred": sum(p.bytes_transferred for p in peers),
            }
