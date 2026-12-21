# Cross-Platform Compatibility Strategy

Targets: Windows 10/11, Linux (Kali, Ubuntu, Debian-based), Android. One ecosystem, one protocol.

## Principles

1. The specification is the product: `NETWORK_PROTOCOL.md` plus `protocol/vectors/protocol_v1.json`. Code is two
   implementations of it (Python desktop, Kotlin Android). No platform has private message formats.
2. Shared vectors: frames (valid and invalid), SAS, pairing commitments and certificate fingerprints. Every
   implementation must pass the same file. The Python side passes today (`desktop/tests/test_vectors.py`). The vectors were
   produced by the Python code, then the SAS, commit and fingerprint values were recomputed with plain `hashlib`
   as a first independent check; the Kotlin implementation will be the second.
3. Platform differences live behind adapter interfaces; core logic is identical per language.
4. Features degrade explicitly. If a platform cannot do something (ANDROID_CONSTRAINTS.md), the UI offers the
   closest supported workflow and docs say so. Nothing is faked.
5. Versioning: protocol version in every message; `hello` negotiates the highest common version; a device refuses
   peers with no overlap. App version is informational only. Adding optional JSON fields is compatible; changing
   meaning or removing fields needs a new protocol version.

## Platform capability matrix (target; see REQUIREMENTS.md for build status)

| Capability | Windows | Linux | Android |
|---|---|---|---|
| Discovery mDNS + UDP | yes | yes | yes (NsdManager, multicast lock; Android 17 local-network permission) |
| Background listener | yes (tray/service) | yes (tray/systemd user) | limited: foreground service, system timeouts |
| File send/receive | yes | yes | yes via Storage Access Framework / MediaStore |
| Folder send | yes | yes | limited (document tree) |
| Clipboard auto-sync | yes | yes (X11; Wayland limited) | no background access; user-triggered |
| Native notifications | yes | yes (freedesktop) | yes, runtime permission on Android 13+ |
| Battery info for remote request | if present | if present | yes |
| Key storage | Python `keyring` using an available Secret Service backend; protected-file fallback | Python `keyring` using Windows Credential Manager; protected-file fallback | Non-exportable P-256 key in Android Keystore |
| Autostart | yes | yes | not applicable (user starts or opts in) |

## Adapter interfaces (names; to be created in Phase 2 to 9)

`Notifier`, `ClipboardAccess`, `SecretStore`, `Autostart`, `NetworkInfoProvider`, `FileLocations`,
`DeviceInfoProvider`. Each has one implementation per platform plus a fake used by tests.

## Shared conventions

- Text: UTF-8 everywhere. Time: Unix epoch, UTC (ms in the envelope, s in the database). Integers in JSON stay within
  2^53-1 so every language reads them exactly (file sizes included).
- Framing: big-endian lengths. Identifiers: 64-hex device ids, UUID message ids.
- File names crossing devices follow one rule set (to be enforced by both sides in Phase 11): at most 255 UTF-8
  bytes, no path separators or control characters, no `.` or `..`, no trailing dot or space, Windows reserved names
  (CON, PRN, AUX, NUL, COM1-9, LPT1-9) renamed on receipt, Unicode NFC, collisions resolved case-insensitively by
  appending a counter. The receiver always sanitizes, whatever the sender sends.
- Paths are never sent as paths: only a relative, sanitized name (folders as a list of safe components).

## Interoperability test plan

Pairs: Linux-Linux, Linux-Windows, Linux-Android, Windows-Android. For each: discovery, pairing with matching code,
pinned session, ping/RTT, then each feature as it lands. Results are recorded in `TESTING.md` as Tested / Partial /
Not tested / Blocked. Today: only Linux-Linux processes on one machine (loopback) has been exercised.

## Minimum versions

Windows 10, Linux with Python 3.12 (tested; older untested), Android API 29 (proposed, ADR 0007). Android 14/15/17
behaviour is covered in ANDROID_CONSTRAINTS.md.
