import json
import struct

import pytest

from netbridge.net.protocol import (
    KIND_CONTROL,
    KIND_DATA,
    MAX_CONTROL_FRAME,
    FrameReader,
    Message,
    ProtocolError,
    decode_control,
    encode_data,
    encode_message,
)


def roundtrip(msg):
    frames = FrameReader().feed(encode_message(msg))
    assert len(frames) == 1 and frames[0][0] == KIND_CONTROL
    return decode_control(frames[0][1])


def test_roundtrip_unicode():
    m = Message("ping", {"name": "فون 📱"}, seq=5)
    out = roundtrip(m)
    assert out.type == "ping" and out.body == m.body and out.seq == 5 and out.id == m.id


def test_byte_by_byte_feed():
    data = encode_message(Message("pong")) + encode_data(b"abc")
    r, frames = FrameReader(), []
    for b in data:
        frames += r.feed(bytes([b]))
    assert [k for k, _ in frames] == [KIND_CONTROL, KIND_DATA]
    assert frames[1][1] == b"abc"


def test_two_frames_one_feed():
    data = encode_message(Message("ping")) + encode_message(Message("pong"))
    assert len(FrameReader().feed(data)) == 2


def test_unknown_type_encode():
    with pytest.raises(ProtocolError):
        encode_message(Message("rm_rf"))


@pytest.mark.parametrize(
    "payload",
    [
        b"\xff\xfe",
        b"not json",
        b"[]",
        b'"x"',
        b"{}",
        json.dumps({"v": 1, "type": "ping", "id": "a", "ts": 1, "seq": 0}).encode(),
        json.dumps({"v": True, "type": "ping", "id": "a", "ts": 1, "seq": 0, "body": {}}).encode(),
        json.dumps({"v": 1, "type": "ping", "id": "a", "ts": 1, "seq": -1, "body": {}}).encode(),
        json.dumps({"v": 99, "type": "ping", "id": "a", "ts": 1, "seq": 0, "body": {}}).encode(),
        json.dumps({"v": 1, "type": "evil", "id": "a", "ts": 1, "seq": 0, "body": {}}).encode(),
        json.dumps({"v": 1, "type": "ping", "id": "a", "ts": 1, "seq": 0, "body": []}).encode(),
    ],
)
def test_malformed_rejected(payload):
    with pytest.raises(ProtocolError):
        decode_control(payload)


def test_oversized_frame_rejected():
    hdr = struct.pack(">IB", MAX_CONTROL_FRAME + 1, KIND_CONTROL)
    with pytest.raises(ProtocolError):
        FrameReader().feed(hdr)


def test_zero_length_and_bad_kind():
    with pytest.raises(ProtocolError):
        FrameReader().feed(struct.pack(">I", 0) + b"\x00")
    with pytest.raises(ProtocolError):
        FrameReader().feed(struct.pack(">IB", 1, 9))


def test_partial_frame_waits():
    data = encode_message(Message("ping"))
    r = FrameReader()
    assert r.feed(data[:-1]) == []
    assert len(r.feed(data[-1:])) == 1
