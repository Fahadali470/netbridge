# NetBridge Network Protocol v1

Status: framing and envelope implemented and tested in Python (`desktop/netbridge/net/protocol.py`). Kotlin implementation not started. Message bodies per type are not yet specified.

## Framing

All integers big-endian.

| Field | Size | Notes |
|---|---|---|
| length N | 4 bytes | kind byte + body, N >= 1 |
| kind | 1 byte | 0 = JSON control, 1 = binary data chunk |
| body | N-1 bytes | |

Limits: control frames <= 1 MiB, data frames <= 8 MiB + 1. Unknown kind, N = 0, or oversize closes the connection.

## Control envelope (UTF-8 JSON)

```json
{"v":1,"type":"ping","id":"<uuid>","ts":1760000000000,"seq":0,"body":{}}
```

- `v` protocol version (int). Accepted range: 1..1.
- `type` one of: hello, hello_ack, ping, pong, error, pair_request, pair_response, file_offer, file_accept, file_reject, file_chunk_ack, file_complete, file_cancel, file_resume, clipboard_push, info_request, info_response, notify.
- `id` unique message id (string), `ts` sender time in ms, `seq` per-connection counter >= 0, `body` object.

Any missing field, wrong type, bool-as-int, unknown type, unsupported version, or invalid JSON is a protocol error.

## Planned (not yet specified or implemented)

Connection lifecycle and hello/version negotiation, TLS pinning, pairing, replay protection using `seq`/`ts`/`id`, heartbeat interval, file transfer sequence, discovery records.
