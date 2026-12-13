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
| 9 | Malicious paired device | per-device permissions with least-privilege defaults, block, remove; receive confirmation | permissions and block built; enforcement in features pending |
| 10 | Path traversal or overwrite via file names | receiver sanitizes names, never uses sender paths, no overwrite without a new name, writes to temp then atomic rename | planned (Phase 11) |
| 11 | Malicious file content | never auto-open or execute, size and free-space checks, integrity hash | planned (Phase 11) |
| 12 | Resource exhaustion | handshake and idle timeouts, UDP rate limit | partly built; TCP accept limits and per-device session caps planned |
| 13 | Clipboard data leakage | clipboard permission off by default, size limit, sensitive-content handling, user-triggered on Android | planned (Phase 13) |
| 14 | Stolen private key or device | key file 0600; OS keyring / Android Keystore | keyring planned; no remote revocation (must remove device on each peer) |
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
