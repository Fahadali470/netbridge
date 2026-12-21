# Requirements Checklist

Source: the master specification. Every item stays here until it is built and tested. Platforms: W = Windows,
L = Linux, A = Android. Constraint notes: ANDROID_CONSTRAINTS.md. Phases: `phases.md`.

State words: **Built** = implemented and tested on desktop in a sandbox (localhost only, no GUI). **Partial** = some of it.
**Not started**. Nothing below has been tested on Windows or Android, or on two real machines.

## Module 1: Automatic device discovery (Phase 5)

| Requirement | W | L | A | State |
|---|---|---|---|---|
| Discover NetBridge devices on the local network (not by scanning every IP) | yes | yes | yes | Built for desktop (mDNS + UDP); Android not started |
| Show name, type, OS, IP, version, status, last seen | yes | yes | yes | Built in registry; no GUI |
| Show hostname where available | yes | yes | limited (NsdManager gives service host) | Built (optional field) |
| Auto status update, new and disconnected detection, IP change, no duplicates, many devices | yes | yes | yes | Built (registry, 512-entry cap) |
| Manual refresh; manual connection when discovery fails | yes | yes | yes | Built (CLI: `discover`, `ping HOST PORT`); no GUI |
| Android: needs local-network permission on Android 17, multicast lock | | | constraint | Not started |

## Module 2: Device management (Phase 6)

| Requirement | W | L | A | State |
|---|---|---|---|---|
| Device list and details | yes | yes | yes | Partial (store + CLI; no GUI) |
| Rename locally (alias) | yes | yes | yes | Built |
| Pair with explicit user approval; unknown devices get nothing | yes | yes | yes | Built (CLI prompt; GUI not built) |
| Remove, block, unblock, trust management | yes | yes | yes | Built |
| Connection history, last active, availability | yes | yes | yes | Partial (history for pair, block, permission, connect, disconnect; no availability statistics) |
| Device-specific permissions | yes | yes | yes | Partial (stored; `files` enforced end to end, `clipboard` and `info` not built) |

## Module 3: Offline file sharing (Phases 11, 12)

Engine built and tested on desktop (loopback, three-process CLI test); no GUI; Android not started.

| Requirement | W | L | A | State |
|---|---|---|---|---|
| Send and receive a file | yes | yes | yes | Built (engine + CLI `send` / `listen`) |
| Send several files | yes | yes | yes | Partial (concurrent and sequential sends work; no queue or ordering) |
| Send folders | yes | yes | limited | Not started |
| Drag and drop, file dialog | yes | yes | picker only | Not started (needs GUI) |
| Progress, speed, ETA | yes | yes | yes | Engine and CLI built; GUI display pending |
| Cancel | yes | yes | yes | Built |
| Pause and resume, recovery of interrupted transfers | yes | yes | yes (foreground service limits) | Not started (partial files are deleted today) |
| Transfer queue, priorities, bandwidth limit, retry | yes | yes | yes | Not started |
| Transfer history | yes | yes | yes | Partial (in-memory list plus connection-history events; no table or UI) |
| Chunked transfer, bounded memory | yes | yes | yes | Built (64 MiB file: peak Python allocations 2.2 MB in the sandbox) |
| SHA-256 verification, collision handling, no overwrite | yes | yes | yes | Built |
| Configurable download folder, receive confirmation, notifications | yes | yes | folder via SAF | Partial (CLI option and prompt/auto-accept; no settings UI, no notifications) |
| Authorization, path validation, storage-full and disconnect handling | yes | yes | yes | Built |

## Module 4: Universal clipboard (Phase 13)

| Requirement | W | L | A | State |
|---|---|---|---|---|
| Text sync both directions, manual and automatic | yes | yes (Wayland limited) | manual or user-triggered only | Not started |
| History where permitted, duplicate and loop prevention, size limit | yes | yes | yes | Not started |
| Per-device enable/disable, sensitive-content protection, secure transport | yes | yes | yes | Transport built; rest not started. Permission `clipboard` exists, off by default |

## Module 5: Network monitoring (Phase 14)

| Requirement | W | L | A | State |
|---|---|---|---|---|
| Online/offline, latency, last seen, disconnect and reconnect detection | yes | yes | yes | Partial (registry liveness, session ping/RTT; no monitor module) |
| Local network info, connectivity changes, connection history, statistics, transfer activity | yes | yes | yes | Not started |
| Distinguish: local network up, internet up, local-only, device unreachable, app unavailable | yes | yes | yes | Not started |
| Notifications and monitoring controls | yes | yes | yes | Not started |

## Module 6: Authorized remote device information (Phase 15)

| Requirement | W | L | A | State |
|---|---|---|---|---|
| Battery, storage, OS, name, app version, basic connectivity, send a notification | yes | yes | yes | Not started |
| Authenticated and authorized per request; user controls what is shared | yes | yes | yes | Authentication built; `info` permission exists, off by default |
| No shell execution, no remote control, no hidden surveillance | | | | Design rule (message types contain none) |

## Module 7: Notifications (Phase 16)

New device, pairing request, disconnect, reconnect, transfer done/failed, clipboard synced, security alerts; per-event
preferences; native notifications (Windows, freedesktop, Android with runtime permission). **Not started.**

## Module 8: Activity history (Phase 17)

Track connections, disconnections, transfers, failures, clipboard events, pairing, authorization changes, network events;
search, filter, sort, date range, clear, export; SQLite with migrations. **Partial**: migrations framework and a
per-device connection history table exist; the full activity log, search, filters and export are not started.

## Module 9: Settings and customization (Phase 19)

Themes (dark default, light, system), startup, discovery, transfer, clipboard, notification, security settings, download
folder, device permissions (built, store only), language-ready architecture, About/version. **Not started** (device permissions
only as data).

## Advanced features (Phases 12, 18, 19, 20)

Groups, favorites (flag stored), aliases (built), tags, device timeline, connection quality; transfer priority, chunk
size, bandwidth limit, retries, duplicate detection, checksums, statistics; topology view, quality history, availability
statistics, event timeline, diagnostics; plugin architecture with explicit permissions; privacy rules (no account, no
telemetry, local-first). **Not started**, except alias and favorite columns.

## Cross-cutting requirements

| Requirement | State |
|---|---|
| Shared versioned protocol across platforms, documented | Built and documented (desktop); Kotlin not started; shared vectors exist |
| TLS, device identity, pairing, replay protection, validation, timeouts, rate limiting, secure defaults | Built for desktop (see SECURITY.md for what is missing) |
| Secure key storage | Implemented in code: desktop OS keyring with protected-file fallback; Android non-exportable P-256 key in Android Keystore. Runtime validation pending on real OS keyring backends and Android emulator/device. |
| Cross-platform apps: Windows, Linux, Android | Desktop engine only; no GUI; no Android |
| Premium GUI, dashboard from real state only | Not started |
| OS concepts document and demos (OS_CONCEPTS.md) | Not started |
| Testing document with honest status (TESTING.md) | Not started |
| Installers: Windows exe/installer/portable, Linux AppImage/.deb/Flatpak, Android APK/AAB | Not started |
| CI, release notes, checksums | Not started |
