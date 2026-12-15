"""Discovery packet format. Packets are UNAUTHENTICATED hints about where a device might be.
Identity is only ever established by the pinned TLS handshake (net/node.py)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

DISCOVERY_PORT = 47831
MAX_PACKET = 1024
_HEX64 = re.compile(r"^[0-9a-f]{64}$")


class AnnounceError(ValueError):
    pass


@dataclass(frozen=True)
class Announce:
    device_id: str
    name: str
    os: str
    device_type: str
    app_version: str
    port: int
    hostname: str = ""


def encode_announce(a: Announce) -> bytes:
    obj = {
        "nb": 1,
        "t": "announce",
        "device_id": a.device_id,
        "name": a.name,
        "os": a.os,
        "device_type": a.device_type,
        "app_version": a.app_version,
        "port": a.port,
    }
    if a.hostname:
        obj["hostname"] = a.hostname
    return json.dumps(obj, separators=(",", ":")).encode()


def encode_query() -> bytes:
    return b'{"nb":1,"t":"query"}'


def decode_packet(data: bytes) -> tuple[str, Announce | None]:
    """Returns ("query", None) or ("announce", Announce). Raises AnnounceError."""
    if len(data) > MAX_PACKET:
        raise AnnounceError("packet too large")
    try:
        obj = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise AnnounceError("invalid packet") from e
    if not isinstance(obj, dict) or obj.get("nb") != 1:
        raise AnnounceError("not a NetBridge v1 packet")
    if obj.get("t") == "query":
        return "query", None
    if obj.get("t") != "announce":
        raise AnnounceError("unknown packet type")
    return "announce", parse_fields(obj)


def parse_fields(obj: dict) -> Announce:
    did = obj.get("device_id")
    if not isinstance(did, str) or not _HEX64.match(did):
        raise AnnounceError("invalid device_id")
    for k in ("name", "os", "device_type", "app_version"):
        v = obj.get(k)
        if not isinstance(v, str) or not v or len(v) > 64:
            raise AnnounceError(f"invalid {k}")
    port = obj.get("port")
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise AnnounceError("invalid port")
    host = obj.get("hostname", "")
    if not isinstance(host, str) or len(host) > 64 or any(ord(c) < 32 for c in host):
        raise AnnounceError("invalid hostname")
    return Announce(did, obj["name"], obj["os"], obj["device_type"], obj["app_version"], port, host)
