# NetBridge Architecture

Status: describes the design plus what exists today. "Built" means implemented and tested on desktop in a sandbox
(localhost only). GUI, file transfer, clipboard, monitoring, notifications and everything on Android are not built.

## Components

```mermaid
flowchart TB
  subgraph UI["UI (PySide6 on desktop, Jetpack Compose on Android) - not built"]
    dash[Dashboard / Devices / Transfers / Clipboard / Monitor / History / Settings]
  end
  subgraph Core["Core services"]
    dev[Device manager - built as DeviceStore + CLI]
    xfer[File transfer - Phase 11]
    clip[Clipboard sync - Phase 13]
    mon[Network monitor - Phase 14]
    info[Remote info - Phase 15]
    hist[Activity history - Phase 17]
  end
  subgraph Net["Networking"]
    node[Node: pinned mutual TLS listener and connect - built]
    sess[Session: framing, replay check, heartbeat - built]
    pair[Pairing service - built]
    proto[Protocol v1 framing and envelope - built]
  end
  disc[Discovery: mDNS + UDP, registry - built]
  sec[Security: identity, TLS contexts, SAS, guards - built]
  db[(SQLite: devices, permissions, history - built)]
  plat[Platform adapters: notifications, clipboard, keystore, autostart - not built]
  UI --> Core
  Core --> Net
  Core --> db
  Core --> plat
  Net --> sec
  disc --> Core
  node --> sess --> proto
  pair --> node
```

Rules:
- All platforms speak one wire protocol (NETWORK_PROTOCOL.md). Desktop (Python) and Android (Kotlin) are separate
  implementations kept compatible by the spec and shared vectors in `protocol/vectors` (CROSS_PLATFORM.md).
- Platform-specific code sits behind adapter interfaces; core logic never imports a platform API directly.
- The UI never touches sockets. It calls core services and listens to events.
- Identity and trust: IDENTITY_AND_PAIRING.md. Storage: DATABASE_SCHEMA.md. Threats: THREAT_MODEL.md.

## Source map (desktop)

| Path | Purpose | State |
|---|---|---|
| `net/protocol.py` | frames, envelope, validation | built |
| `net/session.py` | per-connection reader/writer, replay check, ping/pong, idle timeout | built |
| `net/node.py` | listener, pinned connect, hello handshake, trust and block | built |
| `net/pairing_flow.py` | pairing wire flow | built |
| `security/` | identity, TLS contexts, SAS, replay guard, rate limiter, legacy trust store | built |
| `discovery/` | announce format, registry, UDP, mDNS | built |
| `db/` | migrations, device store | built |
| `cli.py` | developer CLI | built |
| `transfer/ clipboard/ monitor/ ui/ platform/` | empty packages | not built |

## Connection and pairing flows

```mermaid
sequenceDiagram
  participant C as Initiator
  participant S as Listener (pairing mode)
  C->>S: TLS 1.3 (no peer auth)
  C->>S: pair_request init (commit, cert)
  S->>C: pair_response offer (nonce, cert)
  C->>S: pair_request reveal (nonce)
  Note over C,S: both show the same 6-digit code, users compare
  C->>S: confirm
  S->>C: confirm
  Note over C,S: each side stores the other's certificate
```

```mermaid
sequenceDiagram
  participant A as Device A
  participant B as Device B (paired)
  B->>A: TLS 1.3, mutual auth, both pinned
  B->>A: hello (versions, device_id)
  A->>B: hello_ack (chosen version)
  loop every N seconds
    B->>A: ping
    A->>B: pong
  end
```

## Concurrency model (desktop)

One asyncio event loop owns all sockets. Each connection is one `Session` with a write lock so concurrent senders keep
frames and `seq` numbers atomic. The GUI will run on the Qt thread and talk to the loop through signals/queues.
Blocking work (disk I/O, hashing, SQLite) goes to worker threads; SQLite access is serialized by a lock in
`db/database.py`. Details for the university write-up belong in OS_CONCEPTS.md (not written yet).

## Decisions

See `docs/adr/` (0001 to 0007) for each decision with alternatives considered.
