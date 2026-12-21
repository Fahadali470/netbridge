# NetBridge Network Protocol v1

Status: protocol v1 framing and control-envelope validation are implemented in Python (`desktop/netbridge/net/protocol.py`) and Kotlin (`android/app/src/main/java/org/netbridge/app/protocol/Protocol.kt`). Both implementations pass the canonical shared frame vectors in `protocol/vectors/protocol_v1.json`; Python protocol/vector tests and Android local unit tests pass. The Kotlin library currently implements wire framing and envelope validation; feature-specific session, pairing, discovery, and transfer behavior remains in the platform implementation phases below.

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

## Connection lifecycle

1. TCP + TLS 1.3 handshake, mutual authentication, both sides pinned to paired certificates (docs/SECURITY.md). The listener drops connections whose certificate is not paired or is blocked.
2. Client sends `hello`; server checks it and replies `hello_ack` (or `error` and closes).
3. Normal traffic. Either side may send `ping`; the receiver answers `pong` echoing `body.t`. RTT = now - t.
4. Close on peer close, idle timeout (default 30 s without any frame), protocol error, or replay violation.

`hello` / `hello_ack` body:

```json
{"device_id":"<64 hex>","name":"Laptop","os":"linux","device_type":"desktop",
 "app_version":"0.1.0","versions":[1]}
```
`hello_ack` also carries `"version": <chosen>`. Rules:
- `device_id` must equal the SHA-256 of the TLS peer certificate. Mismatch is rejected (prevents claiming another identity).
- `versions` is a non-empty int list. The highest common version is used; no overlap gives `error` and close.
- Strings are at most 128 characters. The first message must be `hello`; anything else closes the session.
- Handshake timeout: 10 s.

`error` body: `{"code": "...", "message": "..."}`.

## Replay protection

Per connection, per direction: `seq` must strictly increase from 0, `ts` must be within 60 s of local time, and `id` must not repeat (last 4096 kept). A violation closes the session. Data frames rely on TLS ordering.

## Discovery packets (UDP, default port 47831, <= 1024 bytes JSON)

- announce: `{"nb":1,"t":"announce","device_id","name","os","device_type","app_version","port"}` plus optional `"hostname"` (at most 64 chars, no control characters)
- query: `{"nb":1,"t":"query"}`; receivers reply with a unicast announce to the sender.
- Sent periodically to configured targets (default broadcast). Receivers rate-limit per source IP (5/s, burst 20).
- mDNS: service `_netbridge._tcp.local.`, instance `nb-<device_id[:12]>`, TXT keys device_id, name, os, device_type, app_version, optional hostname; SRV port.
- Discovery data is an unauthenticated hint only. Identity is proven by the pinned TLS handshake.

## Pairing (separate listener, pairing-mode TLS)

Pairing runs on its own port, only while the user has opened pairing mode. TLS is used for encryption, but neither side authenticates the other at TLS level; trust comes from users comparing a 6-digit code. Only one pairing runs at a time; total time limit 120 s.

```
C -> S  pair_request  {stage:"init",   commit, cert_pem, name, os, device_type, app_version}
S -> C  pair_response {stage:"offer",  nonce, cert_pem, name, os, device_type, app_version}
C -> S  pair_request  {stage:"reveal", nonce}
        both sides show SAS; each user compares and decides
either  {stage:"confirm"} or {stage:"reject"} (pair_request from C, pair_response from S)
```

- `commit` = SHA-256 of `nb-pair-commit|<nonce_c>|<fp_c>` (hex). The server checks the revealed nonce against it, so neither side can pick its nonce after seeing the other's (stops grinding the 6-digit code).
- `nonce` is 32 hex chars. `cert_pem` is at most 4096 bytes and must parse; the peer's `device_id` is computed from it, never taken from the message.
- The client requires the cert in `offer` to equal the cert it saw in the TLS handshake.
- SAS = first 4 bytes of SHA-256(`netbridge-sas-v1|` + sorted `fp:nonce` pairs) mod 10^6, zero padded.
- A side trusts the peer only after its own user confirmed and the peer's `confirm` arrived. Either `reject` aborts.

## File transfer (implemented in `transfer/engine.py` and `transfer/queue.py`)

```
sender   file_offer      {transfer_id, name, size, rel_path?, resumable?, sha256?}   transfer_id = lowercase UUID, size 0..2^53-1, name <= 1024 chars
sender   file_resume     {transfer_id, name, size, rel_path?}                resume an interrupted resumable transfer
receiver file_accept     {transfer_id, offset?, partial_sha256?}   or   file_reject {transfer_id, reason}
sender   data frames     [16-byte transfer id][u64 big-endian offset][chunk bytes]   (kind 1)
receiver file_chunk_ack  {transfer_id, offset}              offset = bytes received so far
sender   file_complete   {transfer_id, size, sha256}        after the last chunk (full-file SHA-256)
receiver file_complete   {transfer_id, ok, error?}          final verdict
either   file_cancel     {transfer_id, reason}
```

- Chunk size is chosen by the sender (default 256 KiB, allowed 1 KiB to 4 MiB). The sender keeps at most 16 unacknowledged chunks in flight (flow control, bounded memory).
- Offsets must be strictly sequential. A wrong offset, more data than declared, or a size/hash mismatch aborts the transfer and deletes the partial file (`file_cancel` reason `protocol_violation`, or `file_complete` with `ok:false` and error `size_mismatch` / `hash_mismatch`).
- Reject reasons: `invalid_offer`, `not_permitted`, `too_many_transfers`, `insufficient_storage`, `declined`, `no_response`, `storage_error`, `resume_unavailable`, `resume_mismatch`, `duplicate_file`.
- Folder / relative path handling: if `rel_path` is omitted, the receiver keeps only the last component of `name`, sanitizes it (shared rules in CROSS_PLATFORM.md) and picks a free name without overwriting. If `rel_path` is supplied (for folder sends), every segment is validated (no absolute paths, drive prefixes, `..`, or symlinks) and sanitized, and the file is finalized without overwriting inside `download_dir/<rel_path>`.
- Pause and resume:
  - In-session pause/resume stops and restarts chunk streaming without dropping the session.
  - Cross-disconnect resume (`resumable: true` on `file_offer`): the receiver keeps `<tid>.part` and `<tid>.meta.json` if the connection drops. On reconnect, `file_resume` queries the receiver, which responds with `file_accept {transfer_id, offset, partial_sha256}` covering bytes `[0..offset)` on disk. The sender verifies its local file prefix matches `partial_sha256` before streaming `[offset..size)` and finalizing with the full-file SHA-256.
- Several transfers can run at once on one session (bounded by `TransferQueue`); each is identified by its `transfer_id`.

## Clipboard synchronization (`clipboard_push`, implemented in `clipboard/sync.py`)

```
sender -> receiver  clipboard_push  {content_id, text, sha256, origin_id, sensitive?, ts}
```

- `content_id`: lowercase UUID string.
- `text`: UTF-8 string; `len(text.encode("utf-8")) <= max_bytes` (default 64 KiB, configurable 1 KiB..512 KiB; always fits inside the 1 MiB control frame limit).
- `sha256`: 64-char lowercase hex SHA-256 of `text.encode("utf-8")`. Must match the received text; mismatches are rejected.
- `origin_id`: 64-char hex device ID where the copy originated (used for loop prevention).
- `sensitive`: optional bool (`false` by default). Sensitive content is blocked when sensitive-content protection is enabled, and never auto-synced.
- `ts`: sender timestamp in epoch ms.
- Authorization: sender sends only to paired, unblocked peers with `clipboard` permission; receiver applies/stores only if `clipboard` permission is granted for `session.peer_fp`.
- Loop prevention: receiver drops messages whose `origin_id == self.device_id` or whose `sha256` was recently applied/sent within the suppression window, and suppresses re-broadcast when writing to the OS clipboard.

## Remote device information & notifications (implemented in `core/remote_info.py`)

```
requester -> peer  info_request   {request_id, fields}
peer -> requester  info_response  {request_id, ok, info?, denied_fields?, error?}
sender -> peer     notify         {notify_id, title, body, urgency?}
```

- `info_request`:
  - `request_id`: lowercase UUID string.
  - `fields`: non-empty list of strings from the fixed allowlist `["battery", "storage", "os", "name", "app_version", "connectivity"]`. Unknown or disallowed fields (e.g., any remote control or shell command field) are rejected with `ok: false, error: "unsupported_field"`.
- Authorization & privacy:
  - `info_request` is allowed only over an authenticated, unblocked session where the peer holds the `info` permission (disabled by default on pairing). Otherwise `info_response` returns `ok: false, error: "not_permitted"`.
  - Individual fields are additionally filtered by local user-controlled sharing toggles; unshared fields appear in `denied_fields` and are omitted from `info`.
  - NetBridge explicitly provides **no shell execution, remote input, or unrestricted remote control**.
- `notify`:
  - `notify_id`: lowercase UUID string; `title` <= 128 chars; `body` <= 512 chars; optional `urgency` in `{"low", "normal", "critical"}`.
  - Delivered only when the sender holds the `notifications` permission and remote notifications are enabled locally.

## Implementation status

The framing and envelope rules above are implemented in Python and Kotlin and are checked against the same `protocol/vectors/protocol_v1.json` file. Android now has an experimental pinned TLS 1.3 session, desktop-compatible pairing client, foreground receive listener, and bounded single-file transfer path. Android currently sends 1 MiB chunks with a 16-chunk acknowledgement window, validates a full-file SHA-256 before finalizing through the user-selected SAF tree, and asks the user before accepting an incoming file. Android transfer resume, folder sends, multiple concurrent transfers, and cross-platform end-to-end transfer verification remain open. See Phase 9 in `phases.md`.
