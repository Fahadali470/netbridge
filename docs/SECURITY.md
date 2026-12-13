# NetBridge Security

Status: Phase 4 foundation, desktop (Python) only. Android side not implemented. Not yet wired into a running app.

## Implemented and tested (sandbox, localhost)

- Identity: EC P-256 key + self-signed cert per device. `device_id` = SHA-256 of the cert DER. Key file written 0600.
- Transport: TLS 1.3 only (TLS 1.2 refused, tested).
- Normal mode: mutual authentication. Each side trusts only the certs of paired devices. Unknown client cert, missing client cert, and wrong server pin all fail the handshake (tested).
- Pairing mode: no client cert requested, server not verified. Trust is created by a 6-digit SAS (hash of both cert fingerprints and nonces) that users compare on both screens. A man-in-the-middle produces different codes on each side (tested). Sessions expire after 120 s (tested).
- Replay protection: per-connection strictly increasing `seq`, timestamp window of 60 s, duplicate-`id` rejection (tested).
- Rate limiting: token bucket helper (tested; not applied to any listener yet).

## Not done yet

- OS keyring / Android Keystore key storage (key is a 0600 file for now).
- Connection timeouts, wiring guards into live connections.
- Pairing messages on the wire and pairing UI. SAS is not yet bound to the TLS session itself.
- Revocation: trust is added by loading certs into a context; removing or blocking a device requires rebuilding the context and an app-level fingerprint check.
- Transfer authorization, path validation, secure temp files (Phase 11).
- Android implementation and cross-platform TLS interop.

## Known limitations

- Self-signed certs valid 10 years, no rotation yet.
- X509 strict verification is disabled so self-signed pinned certs work; pinning is the trust mechanism.
