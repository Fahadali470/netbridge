# Device Identity and Pairing Model

Status: desktop pairing is tested. Android now uses an Android Keystore P-256 key with its Keystore-generated certificate, pinned TLS 1.3, and a manual commit/reveal pairing client with user SAS confirmation. Pairing was exercised against a Kali desktop CLI listener through the API 36 emulator: both sides displayed the same SAS and the desktop stored the Android certificate. Android-side paired-row persistence and subsequent file transfer still require end-to-end verification. The identity alias is v2 to authorize the digest mode required by Conscrypt TLS signing; upgrading rotates the Android identity and requires pairing again.

## Identity

- Each installation creates, on first run, an EC P-256 key and a self-signed X.509 certificate (10-year validity,
  SHA-256 signature, EKU serverAuth + clientAuth).
- `device_id` = lowercase hex SHA-256 of the certificate DER. It is derived, never chosen or transmitted as a claim
  that is trusted without proof. In `hello`, the claimed id must equal the id of the TLS certificate.
- The private key never leaves the device. Desktop uses Python `keyring` with an available OS credential-vault backend and falls back to a 0600 POSIX file (or the per-user Windows data directory) when unavailable. Existing identity files are migrated to keyring when storing and reading the secret succeeds. Android generates/loads a non-exportable P-256 signing key in Android Keystore; the private key is not exportable. Android derives its device ID from SHA-256 of the Keystore-generated X.509 certificate DER. Reinstalling or deleting the key creates a new identity; other devices must pair again.
- Display name, OS, type and app version are self-reported labels, not identity.

## Trust states of a remote device

| State | How reached | What it can do |
|---|---|---|
| Unknown | any device on the network | only discovery hints (unauthenticated) and, while the user has opened pairing mode, the pairing exchange. Nothing else: the TLS listener rejects its certificate |
| Paired | both users confirmed the same 6-digit code | connect and use the permissions granted to it |
| Blocked | user action | nothing. Connections are closed after the TLS handshake and all permissions read as denied |
| Removed | user action | same as Unknown; its row, permissions and history are deleted |

Trust is local and not symmetric by force: if A removes B, B still lists A as paired but A will refuse B.
The UI must explain a refused connection rather than retry silently.

## Permissions (per paired device)

`files`, `clipboard`, `info`, `notifications`. Defaults on pairing: files on, notifications on, clipboard off, info
off. Receiving a file still goes through the receive-confirmation setting. Re-pairing never widens choices the user
already made. Unknown permission names are never granted. No permission allows shell access or remote control.

## Pairing

1. The user opens pairing mode on one device (a listener on a separate port, time-limited to 120 s, one pairing at
   a time). The other device starts pairing to that address and port (from discovery, manual entry, or later a QR code).
2. Commit-reveal exchange of nonces, certificates swapped (wire format in NETWORK_PROTOCOL.md).
3. Both screens show a 6-digit code derived from both certificates and both nonces. Each user confirms only if the
   codes match. Either user can decline.
4. Each side stores the other's certificate only after its own user confirmed and the peer's confirmation arrived.

Why this resists a man-in-the-middle: a relaying attacker must use his own certificate on each leg, so the two
users see different codes. Commit-reveal stops him choosing a nonce to force equal codes. An active attacker still
has about a 1 in 1,000,000 chance per attempt, and a failed attempt is visible to the users.

## Not yet defined or built

- Certificate rotation and expiry handling (validity is 10 years; nothing renews it).
- Re-pairing after the key changed (currently: remove, then pair again).
- Remote revocation (a lost device must be removed on each of its peers by hand).
- Alternative pairing inputs (QR code, typed PIN).
