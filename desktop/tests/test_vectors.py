"""Checks the shared vectors in protocol/vectors. The Kotlin implementation must pass the same file."""

import json
from pathlib import Path

import pytest

from netbridge.net.pairing_flow import _commit
from netbridge.net.protocol import FrameReader, Message, ProtocolError, decode_control, encode_message
from netbridge.security.identity import fingerprint_pem
from netbridge.security.pairing import compute_sas

V = json.loads(
    (Path(__file__).resolve().parents[2] / "protocol" / "vectors" / "protocol_v1.json").read_text(encoding="utf-8")
)


@pytest.mark.parametrize("v", V["valid"], ids=lambda v: v["name"])
def test_valid_frames_decode(v):
    frames = FrameReader().feed(bytes.fromhex(v["frame_hex"]))
    assert len(frames) == 1
    kind, payload = frames[0]
    e = v["expect"]
    assert kind == e["kind"]
    if kind == 1:
        assert payload.hex() == e["payload_hex"]
        return
    m = decode_control(payload)
    assert (m.type, m.id, m.ts, m.seq, m.body) == (e["type"], e["id"], e["ts"], e["seq"], e["body"])
    # re-encoding must reproduce the exact bytes
    assert encode_message(Message(m.type, m.body, id=m.id, ts=m.ts, seq=m.seq)).hex() == v["frame_hex"]


@pytest.mark.parametrize("v", V["invalid"], ids=lambda v: v["name"])
def test_invalid_frames_rejected(v):
    with pytest.raises(ProtocolError):
        for _kind, payload in FrameReader().feed(bytes.fromhex(v["frame_hex"])):
            decode_control(payload)


def test_sas_vectors():
    for s in V["sas"]:
        assert compute_sas(s["fp_a"], s["fp_b"], s["nonce_a"], s["nonce_b"]) == s["sas"]
        assert compute_sas(s["fp_b"], s["fp_a"], s["nonce_b"], s["nonce_a"]) == s["sas"]


def test_commit_and_fingerprint_vectors():
    for c in V["commit"]:
        assert _commit(c["nonce"], c["fp"]) == c["commit"]
    f = V["fingerprint"]
    assert fingerprint_pem(f["cert_pem"]) == f["device_id"]
