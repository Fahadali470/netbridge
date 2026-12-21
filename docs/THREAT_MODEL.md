# Threat Model (draft)

Status: draft for Phase 1. Mitigation status reflects what is built and tested on desktop in a sandbox (localhost). Nothing
has been tested on a hostile real network, on Windows, or on Android. To be revised in Phase 21.

## Assets

Files in transit and at rest in the download folder; clipboard text; device identity keys; the list of paired devices and
their permissions; device information (battery, storage); the user's attention at pairing time; availability.

## Actors

- Passive observer on the same Wi-Fi.
- Active attacker on the same network (spoofing, relaying, flooding).
- Unpaired device that wants access.
- Paired device that turns malicious or is compromised.
- Other user or malware on the same computer or phone.
- Someone who steals a device or its storage.
- Supplier of a malicious file or malicious plugin.

Out of scope: a compromised OS or rooted/jailbroken device, an attacker with physical access to an unlocked device,
nation-state level attacks, and a paired user who is simply untrustworthy with the data they legitimately received.

## Threats and mitigations

| # | Threat | Mitigation | Status |
|---|---|---|---|
| 1 | Eavesdropping on traffic | TLS 1.3 only | built, tested |
| 2 | Man-in-the-middle while pairing | commit-reveal nonces, 6-digit code compared by humans; certificate in offer must equal TLS certificate | built, tested; residual about 1 in 10^6 per active attempt, user must actually compare |
| 3 | Unpaired device connects | listener demands a client certificate that is pinned; others fail the handshake | built, tested |
| 4 | Claiming another device's identity | `hello.device_id` must equal certificate fingerprint | built, tested |
| 5 | Replay of captured messages | per-connection increasing `seq`, 60 s timestamp window, duplicate id check, TLS | built, tested |
| 6 | Malformed or oversized input | strict validation, 1 MiB control / 8 MiB data frame limits, connection closed on violation | built, tested; fuzzing planned (Phase 21) |
| 7 | Discovery spoofing or flooding | packets are hints only; per-IP rate limit; strict field validation | built, tested (registry capped at 512 entries) |
| 8 | Pairing window abuse | pairing listener only while opened, 120 s limit, one pairing at a time, stalled peers time out | built, tested; the GUI must open it only on explicit user action |
| 9 | Malicious paired device | per-device permissions with least-privilege defaults, block, remove; receive confirmation | built; `files` permission enforced and tested end to end, `clipboard` and `info` enforcement pending |
| 10 | Path traversal or overwrite via file names | receiver sanitizes names (separators, reserved names, bidi controls, length), never uses sender paths, never overwrites (hard-link finalize, case-insensitive), temp in a 0700 directory, symlinked partial dir refused | built, tested |
| 11 | Malicious file content | never auto-opened or executed; size limit, free-space check and SHA-256 check before a file appears; one-at-a-time accept prompt | built, tested; no content scanning (out of scope) |
| 12 | Resource exhaustion | handshake and idle timeouts, UDP rate limit, bounded per-IP accepted-session rate limit, max 8 incoming transfers per session, bounded in-flight data, registry cap | partly built; TCP per-IP limit applies after TLS handshake, so concurrent handshake caps, per-device session caps and per-device disk quotas remain planned |
| 13 | Clipboard data leakage | clipboard permission off by default, size limit, sensitive-content handling, user-triggered on Android | planned (Phase 13) |
| 14 | Stolen private key or device | Desktop OS credential vault when available, 0600 file fallback on POSIX, non-exportable Android Keystore key | implemented in code; platform-backend runtime validation pending; no remote revocation (must remove device on each peer) |
| 15 | Other local user or malware reads key or database | file permissions on the data directory | partial; same-user malware is out of scope; database not encrypted |
| 16 | Protocol downgrade | TLS 1.3 only; highest common protocol version, error if none | built, tested |
| 17 | Name and OS exposure to the LAN | announce packets and mDNS are plaintext by design | accepted; option to disable discovery planned |
| 18 | Expired or never-rotated certificate | validity 10 years | not handled; rotation design needed |
| 19 | Malicious plugin | explicit permission model, no default plugins | planned (Phase 20) |
| 20 | Vulnerable dependencies | pinned requirements, CI audit | planned (Phases 2, 21) |
| 21 | Sensitive data in logs | never log keys, clipboard text or file contents | convention; review in Phase 21 |

## Security requirements derived

Unknown devices never get access; every request is authenticated and authorized by permission; no shell or remote
control; no telemetry; secure defaults; keep private keys out of Git and logs; document limitations honestly
(SECURITY.md lists what is implemented and what is not).
