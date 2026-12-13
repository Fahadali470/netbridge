# ADR 0002: Transport security

Status: accepted (implemented on desktop).

Decision: TLS 1.3 only, mutual authentication, self-signed per-device certificates, each side trusting only the
certificates of paired devices (pinning). `device_id` is the SHA-256 of the certificate.

Why: encryption and mutual authentication from a mature library on every platform, no cloud, no CA, no accounts.

Alternatives considered:
- Noise protocol: elegant, but weaker library support on Android and Windows and no benefit we need here.
- Shared passphrase/PSK: simple but one leak exposes every device and gives no per-device identity.
- Private CA per user: more moving parts (issuing, distributing) for the same trust result as pinning.
- Plain TCP plus app-level crypto: rejected, reimplements TLS.

Consequences: Python must disable strict X.509 checks to accept pinned self-signed certs (trust comes from the pin).
Android needs a custom key/trust manager (planned). TLS 1.3 on the oldest supported Android must be verified on a
device. Certificate rotation is not designed yet.
