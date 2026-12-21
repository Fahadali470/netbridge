"""Local interface inspection and connectivity probes (LAN vs internet vs peer reachability)."""

from __future__ import annotations

import asyncio
import ipaddress
import os
import socket
import subprocess
import sys
from dataclasses import dataclass


@dataclass(frozen=True)
class LocalNetworkSnapshot:
    hostname: str
    primary_ip: str
    addresses: tuple[str, ...]
    local_up: bool
    has_default_route: bool


def _primary_lan_ip() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return str(s.getsockname()[0])
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def _linux_default_route() -> bool:
    route_file = "/proc/net/route"
    if not os.path.exists(route_file):
        return False
    try:
        with open(route_file, encoding="utf-8") as fh:
            for line in fh.readlines()[1:]:
                cols = line.strip().split()
                if len(cols) >= 4 and cols[1] == "00000000" and int(cols[3], 16) & 0x2:
                    return True
    except OSError:
        return False
    return False


def _linux_ipv4_addrs() -> list[str]:
    addrs: list[str] = []
    try:
        proc = subprocess.run(["ip", "-o", "-4", "addr", "show", "up"], capture_output=True, text=True, timeout=2, check=False)
        if proc.returncode == 0:
            for line in proc.stdout.splitlines():
                parts = line.split()
                if "inet" in parts:
                    idx = parts.index("inet")
                    if idx + 1 < len(parts):
                        ip = parts[idx + 1].split("/")[0]
                        if not ipaddress.ip_address(ip).is_loopback:
                            addrs.append(ip)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return addrs


def inspect_local_network() -> LocalNetworkSnapshot:
    hostname = socket.gethostname()
    primary = _primary_lan_ip()
    found: list[str] = []
    if primary and not ipaddress.ip_address(primary).is_loopback:
        found.append(primary)
    if sys.platform.startswith("linux"):
        for ip in _linux_ipv4_addrs():
            if ip not in found:
                found.append(ip)
        has_route = _linux_default_route()
    else:
        has_route = bool(found)
    if not found:
        try:
            for info in socket.getaddrinfo(hostname, None, family=socket.AF_INET):
                ip = str(info[4][0])
                if not ipaddress.ip_address(ip).is_loopback and ip not in found:
                    found.append(ip)
        except OSError:
            pass
    local_up = bool(found)
    return LocalNetworkSnapshot(
        hostname=hostname,
        primary_ip=primary,
        addresses=tuple(found),
        local_up=local_up,
        has_default_route=has_route,
    )


async def probe_tcp(host: str, port: int, timeout: float = 1.5) -> str:
    """Probe a peer endpoint without sending application data.

    Returns:
        'reachable' if TCP connect succeeded,
        'refused' if the host answered RST (device reachable, NetBridge app not listening),
        'unreachable' on timeout or network/host unreachable errors.
    """
    try:
        _r, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout=timeout)
        writer.close()
        try:
            await writer.wait_closed()
        except OSError:
            pass
        return "reachable"
    except ConnectionRefusedError:
        return "refused"
    except (TimeoutError, OSError):
        return "unreachable"


async def default_internet_probe(timeout: float = 2.0) -> bool:
    """Opt-in/diagnostic internet reachability check (connect+close only, zero payload sent)."""
    for host, port in (("1.1.1.1", 443), ("8.8.8.8", 53)):
        res = await probe_tcp(host, port, timeout=timeout)
        if res in ("reachable", "refused"):
            return True
    return False


def classify_network_state(local_up: bool, internet_up: bool | None) -> str:
    """Distinguish offline vs internet-up vs local-only vs local-up-unchecked."""
    if not local_up:
        return "network_down"
    if internet_up is True:
        return "internet_up"
    if internet_up is False:
        return "local_only"
    return "local_network_up"


def classify_peer_state(
    *,
    connected: bool,
    discovered_online: bool,
    tcp_probe: str | None = None,
) -> str:
    """Distinguish connected vs discovered vs app_unavailable vs device_unreachable vs offline."""
    if connected:
        return "connected"
    if discovered_online:
        return "discovered"
    if tcp_probe == "refused":
        return "app_unavailable"
    if tcp_probe == "unreachable":
        return "device_unreachable"
    if tcp_probe == "reachable":
        return "discovered"
    return "offline"
