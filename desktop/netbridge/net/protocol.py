"""NetBridge wire protocol v1: framing, envelope, validation.

Frame layout (big-endian):
    4 bytes  payload length N (kind byte + body), N <= MAX_FRAME
    1 byte   kind: 0 = JSON control message, 1 = binary data chunk
    N-1 bytes body
Control body is UTF-8 JSON: {"v","type","id","ts","seq","body"}.
"""

from __future__ import annotations

import json
import struct
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

PROTOCOL_VERSION = 1
MIN_SUPPORTED_VERSION = 1
MAX_CONTROL_FRAME = 1 * 1024 * 1024  # 1 MiB for JSON control messages
MAX_DATA_FRAME = 8 * 1024 * 1024 + 1  # kind byte + up to 8 MiB chunk
KIND_CONTROL = 0
KIND_DATA = 1

MESSAGE_TYPES = frozenset(
    {
        "hello",
        "hello_ack",
        "ping",
        "pong",
        "error",
        "pair_request",
        "pair_response",
        "file_offer",
        "file_accept",
        "file_reject",
        "file_chunk_ack",
        "file_complete",
        "file_cancel",
        "file_resume",
        "clipboard_push",
        "info_request",
        "info_response",
        "notify",
    }
)


class ProtocolError(Exception):
    """Raised for any malformed or disallowed wire data."""


@dataclass
class Message:
    type: str
    body: dict[str, Any] = field(default_factory=dict)
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    ts: int = field(default_factory=lambda: int(time.time() * 1000))
    seq: int = 0
    v: int = PROTOCOL_VERSION


def encode_message(msg: Message) -> bytes:
    if msg.type not in MESSAGE_TYPES:
        raise ProtocolError(f"unknown message type: {msg.type!r}")
    obj = {"v": msg.v, "type": msg.type, "id": msg.id, "ts": msg.ts, "seq": msg.seq, "body": msg.body}
    raw = json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if len(raw) + 1 > MAX_CONTROL_FRAME:
        raise ProtocolError("control message too large")
    return struct.pack(">IB", len(raw) + 1, KIND_CONTROL) + raw


def encode_data(chunk: bytes) -> bytes:
    if len(chunk) + 1 > MAX_DATA_FRAME:
        raise ProtocolError("data chunk too large")
    return struct.pack(">IB", len(chunk) + 1, KIND_DATA) + chunk


def decode_control(payload: bytes) -> Message:
    try:
        obj = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise ProtocolError(f"invalid JSON: {e}") from e
    if not isinstance(obj, dict):
        raise ProtocolError("message must be a JSON object")
    for key, typ in (("v", int), ("type", str), ("id", str), ("ts", int), ("seq", int), ("body", dict)):
        val = obj.get(key)
        if isinstance(val, bool) or not isinstance(val, typ):
            raise ProtocolError(f"missing or invalid field: {key}")
    if obj["v"] < MIN_SUPPORTED_VERSION or obj["v"] > PROTOCOL_VERSION:
        raise ProtocolError(f"unsupported protocol version: {obj['v']}")
    if obj["type"] not in MESSAGE_TYPES:
        raise ProtocolError(f"unknown message type: {obj['type']!r}")
    if obj["seq"] < 0:
        raise ProtocolError("seq must be >= 0")
    return Message(type=obj["type"], body=obj["body"], id=obj["id"], ts=obj["ts"], seq=obj["seq"], v=obj["v"])


class FrameReader:
    """Incremental decoder. feed() bytes, get back (kind, payload) frames."""

    def __init__(self) -> None:
        self._buf = bytearray()

    def feed(self, data: bytes) -> list[tuple[int, bytes]]:
        self._buf += data
        frames: list[tuple[int, bytes]] = []
        while True:
            if len(self._buf) < 5:
                break
            (n,) = struct.unpack_from(">I", self._buf, 0)
            if n < 1:
                raise ProtocolError("empty frame")
            kind = self._buf[4]
            if kind == KIND_CONTROL:
                limit = MAX_CONTROL_FRAME
            elif kind == KIND_DATA:
                limit = MAX_DATA_FRAME
            else:
                raise ProtocolError(f"unknown frame kind: {kind}")
            if n > limit:
                raise ProtocolError("frame exceeds size limit")
            if len(self._buf) < 4 + n:
                break
            frames.append((kind, bytes(self._buf[5 : 4 + n])))
            del self._buf[: 4 + n]
        return frames
