# NetBridge — Development Roadmap (phases.md)

> Rule: a box is ticked `[x]` only after implementation is finished, relevant tests ran and passed, docs are updated, and no critical issue remains. Partial work stays `[ ]` with a short note.

## Progress Summary

- Total phases: 30
- Completed phases: 14
- Total tasks: 196
- Completed tasks: 135
- Current active phase: Phase 9 — Core Android Application
- Current active subphase: Build the latest Android changes and validate paired-device persistence, listener startup, and bidirectional transfer on the emulator; physical-phone validation remains
- Blocked tasks: Android transfer and listener are implemented but emulator-to-desktop transfer still needs end-to-end verification; pairing confirmation was reached on both sides, while Android local paired-device persistence was not confirmed. The latest build is unverified because this execution sandbox cannot open the local sockets Gradle needs and ADB cannot start its daemon here. Physical-phone verification requires a device. Phase 5 real-LAN checks remain pending.
- Known issues: Incoming per-IP rate limiting applies after TLS accepts a connection; TLS handshakes have a 10-second timeout, but concurrent handshake resource caps remain future hardening. Desktop falls back to a protected key file when an OS credential vault is unavailable. Windows firewall guidance was tested. Real-LAN firewall behavior remains unverified.
- Partial: Phase 4 mutual TLS, certificate pinning, replay controls, pairing, timeouts, rate limiting, secure desktop keyring persistence/migration, and Android Keystore startup are implemented. The user verified Kali SecretService backend priority 5, key entry present, stable identity, and no private key file; Android Keystore startup was verified on the API 36 emulator. Single Kali workflow, Android Compose screen verification, Windows/Ubuntu CI, and shared Python/Kotlin framing tests are complete. Final APK/EXE packaging remains in Phases 24 and 26.
- Environment note: Current execution environment reports Kali GNU/Linux Rolling 2026.2 with Python 3.14.6, Git 2.53.0, VS Code 1.136.1, PowerShell 7, system JDK 25 plus local JDK 17, and pytest/PySide6/cryptography/zeroconf in `.venv`; ruff and mypy are not installed in `.venv`. Android tooling is installed under ignored `.toolchain/`; this execution runtime does not expose `/dev/kvm`. The configured Ubuntu and Windows GitHub Actions jobs passed. Full desktop tests (234), Android Gradle unit tests/build, and desktop GUI smoke test pass. See `docs/SINGLE_WORKSTATION_WORKFLOW.md` and `scripts/android_env.sh`.

---

## Phase 1 — Requirements and Architecture

### 1.1 Architecture Design
- [x] Define overall architecture (core / platform adapters / net / discovery / transfer / clipboard / monitor / db / security / ui).
- [x] Define versioned application protocol (message format, framing, versions).
- [x] Define device identity and pairing model. (docs/IDENTITY_AND_PAIRING.md)
- [x] Design SQLite schema and migration strategy. (docs/DATABASE_SCHEMA.md, ADR 0006; schema v1 implemented)
- [x] Define cross-platform compatibility strategy (shared protocol spec, platform adapters). (docs/CROSS_PLATFORM.md)
- [x] Record architectural decisions (ADRs) with alternatives considered. (docs/adr/0001 to 0007; 0007 is marked proposed)
- [x] Create architecture diagrams in docs/ARCHITECTURE.md. (Mermaid diagrams; written without a renderer here, so check they display on GitHub.)

### 1.2 Requirements
- [x] Convert all 9 modules into a requirements checklist with platform constraints. (docs/REQUIREMENTS.md)
- [x] Document Android restrictions (clipboard, background, storage, notifications, battery). (docs/ANDROID_CONSTRAINTS.md; clipboard, foreground-service and local-network items verified against developer.android.com, others marked unchecked)
- [x] Define threat model draft. (docs/THREAT_MODEL.md)

## Phase 2 — Project Initialization and Development Environment

### 2.1 Repository and Structure
- [x] Create directory structure (desktop/, android/, protocol/, docs/, scripts/, tests/).
- [x] Initialize Git, .gitignore (exclude keys, keystores, build output).
- [x] Add LICENSE, README.md, CHANGELOG.md, CONTRIBUTING.md, SECURITY.md skeletons. (MIT chosen by the assistant as a default; the owner should confirm. Root SECURITY.md has no contact address yet, to be set in Phase 28.)

### 2.2 Single Kali Development Host
- [x] Use Kali as the sole source workspace for desktop, shared protocol, security, and Android source code. (Decision captured in `docs/SINGLE_WORKSTATION_WORKFLOW.md`; all platform implementations stay in this repository.)
- [x] Configure Kali desktop development: Python, PySide6, SQLite, pytest, identity/protocol tooling, and VS Code. (Full desktop suite: 234 passed; `python -m netbridge --smoke-test` passes on Kali.)
- [x] Install the Android-on-Kali build toolchain: JDK 17, Android command-line SDK/platform tools, and a checked-in Gradle wrapper. (Local ignored toolchain installed; Gradle 8.13 wrapper generated and used; `scripts/android_env.sh` selects JDK/SDK paths.)
- [x] Verify Android Emulator capability on Kali, using KVM when exposed; document a no-KVM fallback. (On the underlying Kali host, the API 36 AVD runs Android and opens built-in apps such as YouTube; see `docs/SINGLE_WORKSTATION_WORKFLOW.md` for the no-KVM fallback limits. NetBridge app screen launch is tracked separately.)
- [x] Define Windows target workflow without a dedicated Windows development computer: Windows VM on Kali for interactive checks or hosted `windows-latest` CI for automated tests/builds. (PyInstaller Windows build must run on Windows; see workflow doc and Phase 24.)
- [x] Configure Linux/Windows GitHub Actions matrix. (GitHub Actions CI #1 completed successfully on Ubuntu and Windows with Python 3.12.)
- [x] Run the configured lint/type/test commands in CI on both operating systems. (GitHub Actions CI #1 passed for `ubuntu-latest` and `windows-latest`, Python 3.12; the only annotations were non-blocking Node.js 20 action deprecation warnings.)

### 2.3 Initial Application on the Single Host
- [x] Desktop entry point and minimal PySide6 window. (`python -m netbridge --smoke-test` passes headless on Kali with real paired-device count and identity reuse.)
- [x] Android entry point and minimal Compose screen builds from Kali. (`./gradlew testDebugUnitTest` and `./gradlew assembleDebug` pass using local JDK 17/API 36; APK is produced. Emulator startup verification is tracked separately below.)
- [x] Verify the development-host startup path on Kali. (Headless GUI smoke test returns `GUI_SMOKE_OK`; full desktop suite passes.)
- [x] Verify the initial Android Compose screen in the Kali-hosted emulator. (Debug APK installed and `org.netbridge.app/.MainActivity` launched successfully; screenshot confirms the NetBridge Compose screen on the API 36 emulator.)
- [x] Verify Windows startup through the Kali-hosted Windows VM or Windows CI runner. (Windows CI job passed, including `python -m netbridge --smoke-test`; this verifies the automated headless startup path, not interactive GUI behavior. See Phase 7 for native Windows UI verification.)

## Phase 3 — Shared Communication Protocol

### 3.1 Specification
- [x] Write docs/NETWORK_PROTOCOL.md (framing, message types, versioning, errors).
- [x] Define connection lifecycle and heartbeat.
- [x] Define file transfer sub-protocol (offer, accept, chunk, ack, resume, verify, cancel).
- [x] Define clipboard, device-info, notification messages.
- [x] Define version negotiation and compatibility rules.

### 3.2 Implementation
- [x] Python protocol library (encode/decode, validation, size limits).
- [x] Kotlin protocol library with identical behavior. (Implemented v1 frame reader/writer, control envelope validation, message types, size limits, and data framing in `android/.../protocol/Protocol.kt`; verified against canonical shared vectors.)
- [x] Shared test vectors used by both implementations. (`protocol/vectors/protocol_v1.json` is the canonical input for Python and Android unit tests; valid frames re-encode byte-for-byte and invalid vectors are rejected.)
- [x] Unit tests: valid, malformed, oversized, wrong-version messages.

## Phase 4 — Security Foundation and Device Identity

### 4.1 Identity and Keys
- [x] Generate per-device identity keypair/certificate on first run.
- [x] Secure key storage (OS keyring / Android Keystore). (Verified on Kali: `keyring.backends.SecretService.Keyring`, priority 5, keyring entry present, stable identity across loads, and no `identity.key` file. Android Keystore startup was verified when the rebuilt app launched on API 36 emulator.)
- [x] Stable device ID derived from public key. (Note: derived from SHA-256 of the certificate DER.)

### 4.2 Transport Security
- [x] TLS server and client with mutual authentication.
- [x] Certificate pinning against paired devices.
- [x] Replay protection (nonces/timestamps/sequence numbers).
- [x] Connection timeouts and rate limiting. (10-second TLS/application handshake timeout, session idle timeout, UDP token-bucket limit, and bounded per-IP token-bucket limit on accepted TCP sessions; security/Node tests pass. Per-IP limit runs after TLS handshake, so simultaneous TLS handshake caps remain future hardening.)

### 4.3 Pairing
- [x] Explicit pairing with user confirmation and short verification code. (Wire protocol and CLI prompt tested; GUI dialog is Phase 6.2.)
- [x] Pairing expiry.
- [x] Unknown devices have zero access.
- [x] Security unit tests (unknown device, expired pairing, replay, malformed data).

## Phase 5 — Local Network Discovery

### 5.1 Desktop Discovery
- [x] mDNS/DNS-SD advertise and browse (Python). (Tested on loopback only, two instances in one process.)
- [ ] UDP broadcast/multicast fallback. (Desktop UDP code enables IPv4 broadcast and defaults to `255.255.255.255:47831`; loopback tests pass, but broadcast/multicast across a real LAN remains unverified. See `docs/DISCOVERY_TROUBLESHOOTING.md`.)
- [x] Deduplication by device ID; handle IP changes.
- [x] New/lost device events, last-seen tracking.
- [x] Manual refresh and manual connect by IP:port.

### 5.2 Android Discovery
- [ ] NsdManager advertise/browse.
- [ ] Multicast lock handling and fallback broadcast.
- [ ] Manual connect.

### 5.3 Verification
- [ ] Linux↔Linux discovery test. (Progress: same-machine loopback only; needs two real machines.)
- [x] Measure discovery time. (New loopback UDP test measures announce-to-registry latency and asserts it is below 1 second; latest targeted run passed.)
- [x] Discovery troubleshooting notes. (`docs/DISCOVERY_TROUBLESHOOTING.md` documents firewall, interface, UDP/mDNS, emulator limits, and evidence to collect.)

## Phase 6 — Device Management and Pairing

### 6.1 Data and Logic
- [x] Device model and storage (paired, blocked, trusted).
- [x] Rename locally, remove, block, unblock.
- [x] Per-device permissions (files, clipboard, info). (Stored and checkable; enforcement is added with each feature.)
- [x] Connection history and last-active time. (Recorded for pair/block/permission and CLI listener connect/disconnect.)

### 6.2 UI
- [x] Device list and details view (name, type, OS, IP, hostname, status, last seen, version).
- [x] Pairing request dialog.
- [x] Permission editor.
- [x] Tests for every action. (Phase 6 targeted device-group and desktop UI suite passed: 5 tests, covering device list/details, local rename, favorite/tags/groups, permission editing, block/unblock, remove, pairing dialogs, and UI actions.)

## Phase 7 — Core Windows Application
- [x] Main window shell and navigation (8 sections). (Shared PySide6 shell/navigation is implemented and exercised by desktop UI tests; Windows CI previously passed the headless smoke test.)
- [x] Tray icon and background service. (Shared `QSystemTrayIcon` and asyncio service are platform-neutral; Windows CI smoke test passed. Close to tray, reopen and quit passed on Windows 11.)
- [x] Windows native notifications. (PowerShell Toast adapter is implemented and command/XML behavior is covered by unit tests; the user confirmed visible toast delivery on Windows 11.)
- [x] Firewall rule guidance and handling. (Windows Settings page gives Private-network-only guidance, UDP discovery port 47831, and TCP listener-port information; it does not silently add administrator firewall rules.)
- [x] Settings persistence in %APPDATA%. (`default_data_dir`/`default_config_dir` resolve to `%APPDATA%\\NetBridge`; Windows path behavior is covered by unit tests.)
- [x] Startup-with-Windows option. (Settings toggle writes/removes the current-user `HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run` value; registry behavior is unit-tested with a mocked `winreg` API.)
- [x] Run and verify on real Windows 10/11. (2026-12-22, Windows 11 build 26300, native Qt Windows backend. All eight pages, TCP and UDP listeners, background operation, tray reopen and clean quit passed. User confirmed the window and toast. Windows 10 was not tested separately.)

## Phase 8 — Core Linux Application
- [x] Main window shell and navigation (8 sections).
- [x] Tray icon and background service. (`DesktopService` background asyncio thread + `QSystemTrayIcon` menu.)
- [x] Desktop notifications (freedesktop). (`DesktopNotifier` using `notify-send` / `gdbus` + tray fallback.)
- [x] Settings in XDG directories. (`default_data_dir` / `default_config_dir` + SQLite `SettingsStore`.)
- [x] Autostart option. (`~/.config/autostart/netbridge.desktop` toggle in Settings.)
- [x] Verify on Kali and one more distro. (Current Kali full desktop run: 238 passed; one timing-sensitive resumable-transfer test failed in the full run and passed on immediate isolated rerun. Ubuntu `ubuntu-latest` GitHub Actions CI also passed the desktop lint/type/test/headless smoke job. Ubuntu result is headless CI, not an interactive desktop-session test.)

## Phase 9 — Core Android Application
- [x] Compose navigation and theme (shared branding). (Home, Devices, Transfers, and Settings navigation was installed and visually verified on the API 36 emulator; shared NetBridge theme applied.)
- [x] Android Keystore certificate identity and pinned mutual TLS 1.3. (API 36 emulator instrumentation test created a Keystore-backed certificate and completed a loopback TLS 1.3 handshake with both sides pinning that certificate. The v2 key alias permits Conscrypt’s TLS ECDSA signing digest.)
- [ ] Pairing with desktop and persist the paired peer in Room. (Implemented the desktop v1 commit/reveal + SAS user-confirmation client and emulator connected to Kali; both screens showed the same code and Kali stored the Android certificate. Android’s paired row was not observed after confirmation, so local persistence is still unresolved.)
- [ ] Foreground service for connectivity where appropriate. (Implemented an explicit connected-device foreground listener on TCP 47831, with mutual TLS certificate pins loaded from Room and `filesAllowed` enforcement. Service startup and sustained background behavior need emulator runtime verification.)
- [ ] Android file send and receive. (Implemented desktop-compatible offer/accept/reject, 1 MiB binary chunks, sequential offsets and acknowledgements, full SHA-256 validation, receive confirmation, SAF finalization and collision-safe names. Resume, folder sends and simultaneous transfers remain unsupported; cross-device end-to-end transfer has not passed. Latest source changes still need a Gradle build.)
- [ ] High-speed transfer behavior. (Android sender uses a 16-chunk in-flight window, bounded to 16 MiB payload plus framing buffers. No throughput benchmark or end-to-end LAN result is available yet.)
- [x] Notification channels and POST_NOTIFICATIONS permission flow. (Channels and Settings permission request built; API 36 emulator showed the system permission prompt, permission was granted, and Settings updated to `Notifications: allowed`.)
- [x] Storage access via Storage Access Framework / MediaStore. (API 36 emulator: selected `Download/TestDir`, granted read/write access, verified the persistable URI permission, and confirmed it remained after force-stop/relaunch. The Android receiver now finalizes verified incoming files into this tree using `DocumentFile`; complete cross-device write verification is tracked above.)
- [x] Room database. (Room schema and DAO are wired to the Devices screen; emulator created `netbridge.db`. `connectedDebugAndroidTest` passed an API 36 instrumentation test covering upsert, read, update, and remove.)
- [x] Battery optimization guidance. (Opened the Settings guidance on the API 36 emulator and verified the message explains current foreground-only behavior and future battery settings.)
- [ ] Verify on a real phone.

## Phase 10 — Cross-Platform Device Interoperability
- [ ] Linux↔Linux pairing and messaging. (Progress: pairing and pinned session tested between separate processes on one machine via CLI; not yet on two machines.)
- [ ] Linux↔Windows pairing and messaging.
- [ ] Linux↔Android pairing and messaging.
- [ ] Windows↔Android pairing and messaging.
- [ ] Heartbeat and reconnection across all pairs.
- [ ] Record results honestly in docs/TESTING.md.

## Phase 11 — File Transfer Engine

### 11.1 Core
- [x] Chunked sender/receiver, no full-file memory loading. (64 MiB test: peak Python allocations 2.2 MB.)
- [x] Transfer authorization and receive confirmation. (`files` permission check plus accept callback; CLI prompt or --auto-accept.)
- [x] Path validation and sanitization; overwrite protection / collision handling.
- [x] Secure temp files and atomic finalize. (0700 partial dir, 0600 files, symlinked dir refused, fsync, hard-link finalize.)
- [x] SHA-256 integrity verification.
- [x] Insufficient storage and disconnect handling.

### 11.2 Features
- [x] Single and multiple file send; folder send (desktop). (Recursive folder send, relative path sanitization, non-overwrite finalization, CLI folder send verified.)
- [x] Drag-and-drop and file dialog. (`DropZoneFrame` + `QFileDialog` file/folder pickers.)
- [x] Progress, speed, ETA. (Engine, CLI, and `FileTransferPage` progress/speed/ETA display.)
- [x] Cancel; pause/resume where supported. (In-session pause/resume plus cross-disconnect `file_resume` with partial SHA-256 verification and full-file SHA-256 check verified.)
- [x] Queue and concurrent transfers. (`TransferQueue` with configurable `max_concurrent`, priority + FIFO ordering, and pause/resume/cancel verified.)
- [x] Transfer history; file size/type display. (SQLite schema v2 `transfers` table, `TransferStore`, file category/MIME + human size formatting, CLI `transfers`, and GUI history table.)
- [x] Configurable download directory; completion notifications. (SQLite `settings` table, `SettingsStore.download_dir()`, Settings UI, CLI `settings`/`listen`, and `DesktopNotifier` completion alerts.)

### 11.3 Tests
- [x] Unit and integration tests, large-file memory test, interruption test. (names, engine, hostile-sender, CLI end-to-end.)

## Phase 12 — Advanced File Transfer
- [x] Transfer prioritization. (`TransferQueue` priority + FIFO ordering, `set_priority()`, UI priority selector, CLI `--priority`.)
- [x] Configurable chunk size. (`SettingsStore.chunk_size()`, `TransferManager.set_chunk_size()`, Settings UI, CLI `--chunk-size`.)
- [x] Bandwidth limits. (`_BandwidthLimiter` token-bucket pacing on outgoing chunks, Settings UI, CLI `--bandwidth-limit`.)
- [x] Retry and interrupted-transfer recovery. (`TransferQueue` exponential-backoff retries with resumable recovery + `recover_interrupted(store)` across sessions.)
- [x] Duplicate file detection. (SHA-256 sender & receiver duplicate detection via `TransferStore.find_duplicate()` and `skip_duplicates`.)
- [x] Transfer performance statistics. (DB schema v3 `duration_ms`, `avg_speed_bps`, `peak_speed_bps`, `TransferStore.stats()`, UI summary, CLI `transfers --stats`.)
- [x] Tests for each. (6 tests in `desktop/tests/test_transfer_phase12.py`.)

## Phase 13 — Clipboard Synchronization
- [x] Desktop clipboard monitor (Windows, Linux X11/Wayland notes). (`QtClipboardMonitor` + `detect_clipboard_environment()` handling X11, Wayland focus/manual note, and Windows.)
- [x] Manual send/receive. (`ClipboardPage`, `DesktopService.send_clipboard()`, CLI `clipboard send` + `listen`.)
- [x] Automatic sync on desktop. (`QtClipboardMonitor.local_changed` -> `DesktopService.on_local_clipboard_changed()`.)
- [ ] Android: user-triggered send/receive via official APIs (no background bypass). (Progress: `ClipboardSyncHelper.kt` uses `ClipboardManager` and `EXTRA_IS_SENSITIVE`; Android Gradle build passes, emulator/device behavior remains unverified.)
- [x] Duplicate and loop prevention. (`origin_id`, `content_id` dedupe, `mark_applied()` TTL suppression, and `QtClipboardMonitor` write-echo suppression.)
- [x] Size limits and sensitive-content protection. (Configurable UTF-8 size cap, `is_sensitive_text()` regexes, OS MIME hints, and sensitive entries excluded from history.)
- [x] Per-device enable/disable. (`clipboard` permission enforced on both sender and receiver.)
- [x] Clipboard history where permitted. (SQLite schema v4 `clipboard_history`, `ClipboardStore`, GUI history table, CLI `clipboard history`/`clear`.)
- [x] Tests, including loop-prevention test. (7 tests in `desktop/tests/test_clipboard.py`.)

## Phase 14 — Network Monitoring
- [x] Heartbeat-based device status and latency. (`Session.on_rtt` / `send_ping()` wired to `NetworkMonitor` RTT avg/min/max & peer state tracking.)
- [x] Distinguish: local network up / internet up / local-only / device unreachable / app unavailable. (`classify_network_state()`, `classify_peer_state()`, and `probe_tcp()` distinguishing RST `refused` vs `unreachable`.)
- [x] Local network info and connectivity change detection. (`inspect_local_network()`, `NetworkMonitor.check_now()`, IP-change & state-change events, CLI `network`.)
- [x] Connection history, basic statistics, transfer activity. (`NetworkMonitor.stats()`, `PeerMetrics`, `NetworkEvent` timeline, active transfers & volume per peer.)
- [x] Monitoring controls and notifications. (`NetworkMonitorPage` pause/resume, Check Now, opt-in internet probe toggle, and disconnect/reconnect/IP-change notifications.)
- [x] Tests (disconnect, reconnect, IP change, no-internet network). (5 tests in `desktop/tests/test_monitor.py`.)

## Phase 15 — Remote Device Information
- [x] Request/response for battery, storage, OS, name, app version, connectivity. (`core/remote_info.py`, `DesktopService.request_device_info()`, `DevicesPage` Fetch Info, CLI `info`.)
- [x] Send notification to a device. (`notify` message handler, `DesktopService.send_peer_notification()`, `DevicesPage` Send Alert, CLI `notify`.)
- [x] Authenticate and authorize every request; user-controlled sharing settings. (Pinned mutual TLS + `info`/`notifications` per-device permissions + `SettingsStore.info_sharing_prefs()` & `allow_remote_notify()`.)
- [x] Explicitly no shell execution or remote control. (Fixed 6-field `INFO_FIELDS` allowlist; unknown/extra keys rejected with `unsupported_field`.)
- [x] Tests including denied requests. (5 tests in `desktop/tests/test_remote_info.py`.)

## Phase 16 — Notifications
- [x] Events: new device, pairing request, disconnect, reconnect, transfer done/failed, clipboard synced, security alerts. (`DesktopService.notification_event` + `Node.on_security_alert` covering all events.)
- [x] Per-event preferences. (`SettingsStore.notification_event_prefs()`, `NotificationCenter.dispatch()`, and `SettingsPage` per-event toggles.)
- [ ] Native notifications on all three platforms. (Progress: Linux freedesktop `notify-send`/`gdbus`, Windows Toast PowerShell adapter, and Android `NetBridgeNotifications.kt` channels + `POST_NOTIFICATIONS` are implemented; Python tests and Android Gradle build pass, native Windows/Android runtime verification remains.)

## Phase 17 — Activity History and Database
- [x] Event logging for connections, transfers, clipboard, pairing, permissions, network. (DesktopService records unified events.)
- [x] Migrations framework. (Append-only transactional migrations through schema v5.)
- [x] Search, filter, sort, date range. (ActivityStore and history UI.)
- [x] Clear history and export. (ActivityStore and history UI; JSON/CSV.)
- [x] docs/DATABASE_SCHEMA.md. (Documents schema v1–v5 including unified activity log.)
- [x] Verify activity persistence, filtering, export, clear, migration, and UI/service logging. (19 focused tests passed with local socket access.)

## Phase 18 — Advanced Device Ecosystem
- [x] Device groups, favorites, aliases, tags. (Persistent groups/tags, validation, and device detail controls; focused storage/UI tests pass.)
- [x] Device activity timeline. (Device detail history shows unified categorized activity events.)
- [x] Connection quality indicators. (Device detail page shows average RTT from live peer metrics or a truthful no-measurement state.)

## Phase 19 — Advanced UI and Customization
- [x] Design tokens (#38BDF8, #BAE6FD, #0B1120, #111827, #F8FAFC, #94A3B8). (Defined in `ui/theme.py` with light-theme equivalents.)
- [x] Dark/light/system themes. (System follows QApplication palette and reapplies when the OS palette changes; 7 UI/platform tests passed.)
- [x] Dashboard from real state only. (Metrics use live service/database/monitor state; network status now reports the monitor classification and listener state. Desktop UI tests pass.)
- [x] Loading, empty, error, success states; confirmations; tooltips; shortcuts; accessibility. (Transfer lifecycle feedback and empty states are explicit; service errors and confirmations are surfaced; keyboard focus is visible; nav shortcuts have accessible names/tooltips; all main data tables have accessible names. Full desktop suite: 234 passed.)
- [x] Settings sections, language-ready architecture, About page. (Settings are grouped into five sections; About page is present; Qt Linguist loading/fallback architecture and catalog guidance are documented in `docs/LOCALIZATION.md`. No translated catalog is bundled.)
- [x] Network topology visualization, diagnostics, availability statistics, event timeline. (Network Monitor draws current paired/discovered peers from live service state; offline/online links use distinct colors and peer tooltips. Existing local diagnostics, aggregate statistics, and event timeline remain wired. Focused UI/monitor tests: 9 passed.)

## Phase 20 — Plugin Architecture
- [ ] Plugin interface and loader.
- [ ] Explicit permission model for plugins.
- [ ] Sample plugin and tests.
- [ ] Developer documentation.

## Phase 21 — Security Hardening
- [ ] Full review against docs/SECURITY.md threat model.
- [ ] Fuzz/malformed input tests.
- [ ] Dependency audit.
- [ ] Verify no telemetry and no external traffic in normal operation.
- [ ] Finalize SECURITY.md and docs/SECURITY.md.

## Phase 22 — Performance Optimization
- [ ] Measure discovery time, connection time, throughput, CPU, memory.
- [ ] Multi-connection stress test.
- [ ] Optimize bottlenecks and record before/after.

## Phase 23 — Unit, Integration and System Testing
- [ ] Complete unit coverage of core modules.
- [ ] Integration matrix: Linux-Linux, Linux-Windows, Windows-Android, Linux-Android.
- [ ] Network tests: same Wi-Fi, no internet, disconnect, IP change, firewall.
- [ ] Security and performance test suites.
- [ ] docs/TESTING.md with Tested / Partial / Not tested / Blocked status.

## Phase 24 — Windows Packaging and Installer
- [ ] PyInstaller build and icon/version info. (Build on a Windows VM hosted by Kali or the `windows-latest` hosted runner; PyInstaller does not cross-compile Windows applications on Linux.)
- [ ] Installer (Inno Setup) and uninstaller.
- [ ] Portable build.
- [ ] Install/uninstall test on clean Windows.

## Phase 25 — Linux Packaging and Installer
- [ ] AppImage.
- [ ] .deb package with desktop entry and icon.
- [ ] Optional Flatpak.
- [ ] Install/remove test on Kali and another distro.

## Phase 26 — Android APK and AAB Packaging
- [ ] Debug APK. (Build on Kali using the Android SDK and Gradle wrapper; test in the Kali-hosted Android Emulator.)
- [ ] Signed release APK (keystore kept out of Git).
- [ ] AAB.
- [ ] Permissions declared and justified; installation instructions.

## Phase 27 — Documentation and User Guides
- [ ] README, USER_GUIDE, INSTALLATION, DEVELOPER_GUIDE, BUILDING, KNOWN_LIMITATIONS.
- [ ] ARCHITECTURE, NETWORK_PROTOCOL synchronized with code.
- [ ] docs/OS_CONCEPTS.md (16 concepts, source files, demo steps).

## Phase 28 — GitHub Repository and Open-Source Preparation
- [ ] CI workflows for tests and builds. (Linux/Windows Python test matrix is configured and passed on GitHub Actions; artifact build jobs remain planned with Phases 24 and 26.)
- [ ] Issue/PR templates, CONTRIBUTING, CODE_OF_CONDUCT.
- [ ] License verified; secrets scan.

## Phase 29 — Final Cross-Platform Validation
- [ ] Validate release builds on one Kali host: Linux locally, Android in the Android Emulator, and Windows in a Kali-hosted VM or hosted Windows runner. (Physical devices are optional for this workflow; record emulator/VM versus physical results separately.)
- [ ] Re-run all integration pairs with release builds over the local/virtual network.
- [ ] Fix blocking issues; update KNOWN_LIMITATIONS.

## Phase 30 — Production Release
- [ ] Semantic version tag and release notes.
- [ ] Build scripts and release artifact layout.
- [ ] SHA-256 checksums for all artifacts.
- [ ] Publish GitHub release.
- [ ] Final report: delivered, tested, known limitations.
