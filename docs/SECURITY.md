# NetBridge Security

Status: Phase 4/5 foundation, desktop (Python) only. Android side not implemented. Tested on localhost in a sandbox only; not yet in a running GUI app.

## Implemented and tested (sandbox, localhost)

- Identity: EC P-256 key + self-signed cert per desktop device. `device_id` = SHA-256 of the cert DER. Desktop prefers the OS credential vault through Python `keyring`; when unavailable it uses a 0600 POSIX file (Windows relies on the per-user data directory ACL). Android stores its non-exportable P-256 private key in Android Keystore.
- Transport: TLS 1.3 only (TLS 1.2 refused, tested).
- Normal mode: mutual authentication. Each side trusts only the certs of paired devices. Unknown client cert, missing client cert, and wrong server pin all fail the handshake (tested).
- Pairing: separate listener in pairing-mode TLS. Trust is created by a 6-digit SAS (hash of both cert fingerprints and commit-reveal nonces) that users compare on both screens. A relaying man-in-the-middle produces different codes on each side (tested). Nonce not matching its commitment, offer cert not matching the TLS cert, invalid or oversized certs, self-pairing, wrong first message, a second concurrent pairing, and stalled peers are all rejected (tested). Sessions expire after 120 s (tested).
- Device store: SQLite (docs/DATABASE_SCHEMA.md). Parameterized queries only (injection strings tested inert); alias validated; blocked devices are denied every permission; defaults are least-privilege (clipboard and device info off). The old JSON trust store is imported once with certificate checks (tampered file refused, tested). Database file permissions follow the data directory; the DB itself is not encrypted.
- Replay protection: per-connection strictly increasing `seq`, timestamp window of 60 s, duplicate-`id` rejection (tested).
- Rate limiting: token bucket helper; applied to the UDP discovery listener (per source IP, tested). Not yet applied to TCP accepts.
- Session layer (tested): untrusted or blocked certs rejected; hello `device_id` must match the TLS certificate; version mismatch rejected; first message must be hello; replayed or garbage frames close the session; idle and handshake timeouts.
- Trust can be added to a live listener. Blocking is enforced by an app-level fingerprint check after the TLS handshake.

- File transfer (tested): receiver-side sanitization of names, no overwrite, temp files in a private directory with atomic hard-link finalize and fsync, SHA-256 and size verification before a file appears, hostile-sender cases (wrong hash, extra data, wrong offset, short upload, invalid or duplicate offers, stray data) all rejected without leaving files, permission `files` and the accept prompt checked before any byte is stored, free-space check, partial files deleted on cancel, disconnect or disk error.

## Not done yet

- Only the `files` permission is enforced so far (clipboard and info are not built).
- File transfer: no resume, no per-device disk quota, no scanning of received files; the receive prompt shows the sanitized name and size only.

- Runtime validation of OS keyring migration and Android Keystore persistence on supported desktop environments and an Android emulator/device.
- TCP accept rate limiting; per-device connection limits.
- Pairing UI (only the CLI prompt exists). If the connection drops right after the last `confirm`, one side may trust the other while the reverse is missing; re-pairing fixes it.
- 6-digit code gives about a 1 in a million chance per attempt for an active attacker, and a failed attempt is visible to users. No attempt counter or lockout yet.
- Revocation: trust is added by loading certs into a context; removing or blocking a device requires rebuilding the context and an app-level fingerprint check.
- Transfer authorization, path validation, secure temp files (Phase 11).
- Android implementation and cross-platform TLS interop.

- Discovery packets are unauthenticated and can be spoofed to advertise wrong addresses or flood the registry (device_id forgery only adds noise entries; it cannot pass the pinned handshake).

## Known limitations

- Self-signed certs valid 10 years, no rotation yet.
- X509 strict verification is disabled so self-signed pinned certs work; pinning is the trust mechanism.
