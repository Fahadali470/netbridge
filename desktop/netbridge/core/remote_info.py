"""Authenticated, permission-gated remote device information & peer notification handlers.

Explicitly limited to read-only status metadata (battery, storage, OS, name, app version,
connectivity) and user notifications. Arbitrary shell execution and remote control are never supported.
"""

from __future__ import annotations

import platform
import re
import shutil
import sys
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from netbridge import __version__
from netbridge.net.protocol import PROTOCOL_VERSION

INFO_FIELDS = ("battery", "storage", "os", "name", "app_version", "connectivity")
_INFO_SET = frozenset(INFO_FIELDS)
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_URGENCIES = frozenset({"low", "normal", "critical"})
_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


class RemoteInfoError(Exception):
    pass


def collect_battery_info() -> dict[str, Any]:
    """Read battery percentage and charging status from /sys/class/power_supply on Linux when present."""
    if sys.platform.startswith("linux"):
        ps_dir = Path("/sys/class/power_supply")
        if ps_dir.is_dir():
            for dev in sorted(ps_dir.iterdir()):
                try:
                    typ = (dev / "type").read_text(encoding="utf-8").strip()
                    if typ != "Battery":
                        continue
                    cap_raw = (dev / "capacity").read_text(encoding="utf-8").strip()
                    status = (dev / "status").read_text(encoding="utf-8").strip()
                    return {
                        "available": True,
                        "percent": max(0, min(100, int(cap_raw))),
                        "status": status.lower(),
                        "charging": status.lower() in ("charging", "full"),
                    }
                except (OSError, ValueError):
                    continue
    return {"available": False}


def collect_storage_info(path: Path) -> dict[str, Any]:
    target = path if path.exists() else path.parent
    try:
        u = shutil.disk_usage(target)
        return {"total_bytes": u.total, "used_bytes": u.used, "free_bytes": u.free}
    except OSError:
        return {"total_bytes": 0, "used_bytes": 0, "free_bytes": 0}


def collect_local_info(
    fields: list[str] | tuple[str, ...],
    *,
    device_name: str,
    storage_dir: Path,
    network_snapshot: dict[str, Any],
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for f in fields:
        if f == "battery":
            out["battery"] = collect_battery_info()
        elif f == "storage":
            out["storage"] = collect_storage_info(storage_dir)
        elif f == "os":
            out["os"] = {
                "system": platform.system().lower(),
                "release": platform.release(),
                "machine": platform.machine(),
                "platform": platform.platform(),
            }
        elif f == "name":
            out["name"] = device_name
        elif f == "app_version":
            out["app_version"] = __version__
            out["protocol_version"] = PROTOCOL_VERSION
        elif f == "connectivity":
            out["connectivity"] = {
                "hostname": network_snapshot.get("hostname", ""),
                "primary_ip": network_snapshot.get("primary_ip", ""),
                "local_up": bool(network_snapshot.get("local_up", False)),
                "internet_up": network_snapshot.get("internet_up"),
                "network_state": network_snapshot.get("network_state", "unknown"),
            }
    return out


def build_info_request(fields: list[str] | tuple[str, ...] | None = None) -> dict[str, Any]:
    req_fields = list(INFO_FIELDS) if fields is None else list(fields)
    if not req_fields or any(f not in _INFO_SET for f in req_fields):
        raise RemoteInfoError("unsupported info field requested")
    return {"request_id": str(uuid.uuid4()), "fields": req_fields}


def build_notify_payload(title: str, body: str, urgency: str = "normal") -> dict[str, Any]:
    t = _CTRL.sub("", title.strip())
    b = _CTRL.sub("", body.strip())
    if not t or len(t) > 128:
        raise RemoteInfoError("notification title must be 1..128 characters")
    if not b or len(b) > 512:
        raise RemoteInfoError("notification body must be 1..512 characters")
    urg = urgency if urgency in _URGENCIES else "normal"
    return {"notify_id": str(uuid.uuid4()), "title": t, "body": b, "urgency": urg}


def process_info_request(
    body: dict[str, Any],
    *,
    allowed: bool,
    sharing_prefs: dict[str, bool],
    device_name: str,
    storage_dir: Path,
    network_snapshot: dict[str, Any],
    collector: Callable[..., dict[str, Any]] = collect_local_info,
) -> dict[str, Any]:
    """Validate, authorize, and build an info_response payload (strictly read-only)."""
    req_id = body.get("request_id")
    if not isinstance(req_id, str) or not _UUID.match(req_id):
        return {"request_id": str(req_id or ""), "ok": False, "error": "invalid_request"}

    if not allowed:
        return {"request_id": req_id, "ok": False, "error": "not_permitted"}

    raw_fields = body.get("fields")
    if (
        not isinstance(raw_fields, list)
        or not raw_fields
        or len(raw_fields) > 16
        or not all(isinstance(f, str) for f in raw_fields)
    ):
        return {"request_id": req_id, "ok": False, "error": "invalid_request"}

    # Strict allowlist: reject any non-allowlisted or remote-control/shell-like fields
    extra_keys = set(body.keys()) - {"request_id", "fields"}
    if extra_keys or any(f not in _INFO_SET for f in raw_fields):
        return {"request_id": req_id, "ok": False, "error": "unsupported_field"}

    permitted_fields: list[str] = []
    denied_fields: list[str] = []
    seen: set[str] = set()
    for f in raw_fields:
        if f in seen:
            continue
        seen.add(f)
        if sharing_prefs.get(f, False):
            permitted_fields.append(f)
        else:
            denied_fields.append(f)

    if not permitted_fields:
        return {"request_id": req_id, "ok": False, "denied_fields": denied_fields, "error": "sharing_disabled"}

    info = collector(
        permitted_fields,
        device_name=device_name,
        storage_dir=storage_dir,
        network_snapshot=network_snapshot,
    )
    resp: dict[str, Any] = {"request_id": req_id, "ok": True, "info": info}
    if denied_fields:
        resp["denied_fields"] = denied_fields
    return resp


def validate_incoming_notify(body: dict[str, Any], *, allowed: bool) -> dict[str, str] | None:
    if not allowed:
        return None
    nid = body.get("notify_id")
    title = body.get("title")
    text = body.get("body")
    urgency = body.get("urgency", "normal")
    if not (
        isinstance(nid, str)
        and _UUID.match(nid)
        and isinstance(title, str)
        and 0 < len(title.strip()) <= 128
        and isinstance(text, str)
        and 0 < len(text.strip()) <= 512
        and isinstance(urgency, str)
        and urgency in _URGENCIES
    ):
        return None
    return {
        "notify_id": nid,
        "title": _CTRL.sub("", title.strip()),
        "body": _CTRL.sub("", text.strip()),
        "urgency": urgency,
    }
