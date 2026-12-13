# NetBridge Architecture

Status: Phase 1 draft. Only `net/protocol.py` is implemented so far.

## Layers

```
 UI (PySide6 / Compose)
        |
 Core services: devices, transfer, clipboard, monitor, history
        |
 Net: TLS transport + protocol framing        Discovery: mDNS + UDP fallback
        |                                            |
 Security: identity, pairing, pinning         DB: SQLite (desktop) / Room (Android)
        |
 Platform adapters: notifications, clipboard, keyring, autostart
```

Rules:
- Every platform speaks the same wire protocol (docs/NETWORK_PROTOCOL.md).
- Platform-specific code lives only in `platform/` behind interfaces.
- UI never touches sockets; it talks to core services via signals/events.
- Desktop uses one asyncio loop for networking; GUI runs on the Qt thread; blocking work (disk, hashing) goes to a thread pool.

## Decisions

| Decision | Choice | Alternatives considered |
|---|---|---|
| Wire format | length-prefixed frames, JSON control + raw binary chunks | protobuf (extra toolchain on 3 platforms), JSON-only (base64 chunks waste 33%) |
| Transport | TLS over TCP, mutual auth with pinned self-signed certs | Noise protocol (less library support on Android), plain TCP (rejected) |
| Discovery | mDNS/DNS-SD primary, UDP broadcast fallback, manual IP | subnet scan (rejected by spec) |
| Desktop DB | SQLite | - |

## Source layout

- `desktop/netbridge/net` framing and connections
- `desktop/netbridge/security` identity, pairing, TLS contexts
- `desktop/netbridge/discovery`, `transfer`, `clipboard`, `monitor`, `db`, `ui`, `platform`
- `android/` Kotlin app (not started)
- `protocol/vectors` shared test vectors for Python and Kotlin
