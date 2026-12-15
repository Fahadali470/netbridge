# NetBridge — Development Roadmap (phases.md)

> Rule: a box is ticked `[x]` only after implementation is finished, relevant tests ran and passed, docs are updated, and no critical issue remains. Partial work stays `[ ]` with a short note.

## Progress Summary

- Total phases: 30
- Completed phases: 0
- Total tasks: 187
- Completed tasks: 46
- Current active phase: Phase 2 — items needing Windows, Android SDK or GitHub are open; then Phase 11.2 (resume, folders, queue)
- Current active subphase: 2.2 / 2.3 (platform verification by the developer)
- Blocked tasks: Windows setup, Android SDK/Gradle build, GitHub Actions run and cross-platform startup test need the developer's machines or accounts
- Known issues: none yet
- Partial: Phase 3.1 NETWORK_PROTOCOL.md covers framing/envelope only; Kotlin protocol + shared test vectors not started. Diagrams are text-based.
- Environment note: the assistant sandbox has Python 3.12, Git, JDK 21, dpkg-deb. It has NO VS Code, Android SDK, Gradle, PySide6, PyInstaller, or Windows. Cross-platform tests cannot be claimed passed until run on real devices.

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

### 2.2 Environments
- [x] Configure Linux (Kali) env: venv, requirements.txt, VS Code settings. (scripts/setup_linux.sh verified in a fresh copy on Ubuntu 24.04: install, ruff, mypy, 167 tests passed. Not yet run on Kali itself; VS Code settings written, not opened in VS Code.)
- [ ] Configure Windows dev env and verify Python/PySide6 runs. (Progress: scripts/setup_windows.ps1 written; never run on Windows. Python floor is 3.11.)
- [ ] Configure Android env: JDK, Android SDK, Gradle wrapper, emulator or device. (Progress: setup steps documented in docs/DEVELOPER_GUIDE.md; nothing installed or built here; Gradle wrapper jar/scripts not generated.)
- [x] Configure pytest, linting (ruff), type checking (mypy), formatting. (pyproject.toml; ruff, ruff format and mypy clean, 174 tests pass.)
- [ ] Configure GitHub Actions: lint + tests on Linux and Windows. (Progress: .github/workflows/ci.yml passes YAML and actionlint; the same commands pass locally on Linux; not run on GitHub, Windows job unverified.)

### 2.3 Initial Application
- [x] Desktop entry point and minimal PySide6 window. (python -m netbridge; tested headless with QT_QPA_PLATFORM=offscreen, including real paired-device count and identity reuse. Not yet looked at on a real display.)
- [ ] Android entry point and minimal Compose screen. (Progress: Gradle project, manifest, MainActivity and theme written; 7 static checks pass; never compiled or run.)
- [ ] Test startup on all platforms. (Progress: Linux headless only. Windows, a real Linux desktop and Android not tested.)

## Phase 3 — Shared Communication Protocol

### 3.1 Specification
- [ ] Write docs/NETWORK_PROTOCOL.md (framing, message types, versioning, errors).
- [x] Define connection lifecycle and heartbeat.
- [ ] Define file transfer sub-protocol (offer, accept, chunk, ack, resume, verify, cancel).
- [ ] Define clipboard, device-info, notification messages.
- [x] Define version negotiation and compatibility rules.

### 3.2 Implementation
- [x] Python protocol library (encode/decode, validation, size limits).
- [ ] Kotlin protocol library with identical behavior.
- [ ] Shared test vectors used by both implementations. (Progress: protocol/vectors/protocol_v1.json passes in Python; Kotlin not started.)
- [x] Unit tests: valid, malformed, oversized, wrong-version messages.

## Phase 4 — Security Foundation and Device Identity

### 4.1 Identity and Keys
- [x] Generate per-device identity keypair/certificate on first run.
- [ ] Secure key storage (OS keyring / Android Keystore). (Progress: 0600 key file on desktop only.)
- [x] Stable device ID derived from public key. (Note: derived from SHA-256 of the certificate DER.)

### 4.2 Transport Security
- [x] TLS server and client with mutual authentication.
- [x] Certificate pinning against paired devices.
- [x] Replay protection (nonces/timestamps/sequence numbers).
- [ ] Connection timeouts and rate limiting. (Progress: idle/handshake timeouts and UDP rate limit tested; TCP accept rate limiting not done.)

### 4.3 Pairing
- [x] Explicit pairing with user confirmation and short verification code. (Wire protocol and CLI prompt tested; GUI dialog is Phase 6.2.)
- [x] Pairing expiry.
- [x] Unknown devices have zero access.
- [x] Security unit tests (unknown device, expired pairing, replay, malformed data).

## Phase 5 — Local Network Discovery

### 5.1 Desktop Discovery
- [x] mDNS/DNS-SD advertise and browse (Python). (Tested on loopback only, two instances in one process.)
- [ ] UDP broadcast/multicast fallback. (Progress: UDP announce/query/reply tested over unicast on loopback; real broadcast/multicast not verified.)
- [x] Deduplication by device ID; handle IP changes.
- [x] New/lost device events, last-seen tracking.
- [x] Manual refresh and manual connect by IP:port.

### 5.2 Android Discovery
- [ ] NsdManager advertise/browse.
- [ ] Multicast lock handling and fallback broadcast.
- [ ] Manual connect.

### 5.3 Verification
- [ ] Linux↔Linux discovery test. (Progress: same-machine loopback only; needs two real machines.)
- [ ] Measure discovery time.
- [ ] Discovery troubleshooting notes.

## Phase 6 — Device Management and Pairing

### 6.1 Data and Logic
- [x] Device model and storage (paired, blocked, trusted).
- [x] Rename locally, remove, block, unblock.
- [x] Per-device permissions (files, clipboard, info). (Stored and checkable; enforcement is added with each feature.)
- [x] Connection history and last-active time. (Recorded for pair/block/permission and CLI listener connect/disconnect.)

### 6.2 UI
- [ ] Device list and details view (name, type, OS, IP, hostname, status, last seen, version).
- [ ] Pairing request dialog.
- [ ] Permission editor.
- [ ] Tests for every action.

## Phase 7 — Core Windows Application
- [ ] Main window shell and navigation (8 sections).
- [ ] Tray icon and background service.
- [ ] Windows native notifications.
- [ ] Firewall rule guidance and handling.
- [ ] Settings persistence in %APPDATA%.
- [ ] Startup-with-Windows option.
- [ ] Run and verify on real Windows 10/11.

## Phase 8 — Core Linux Application
- [ ] Main window shell and navigation (8 sections).
- [ ] Tray icon and background service.
- [ ] Desktop notifications (freedesktop).
- [ ] Settings in XDG directories.
- [ ] Autostart option.
- [ ] Verify on Kali and one more distro.

## Phase 9 — Core Android Application
- [ ] Compose navigation and theme (shared branding).
- [ ] Foreground service for connectivity where appropriate.
- [ ] Notification channels and POST_NOTIFICATIONS permission flow.
- [ ] Storage access via Storage Access Framework / MediaStore.
- [ ] Room database.
- [ ] Battery optimization guidance.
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
- [ ] Single and multiple file send; folder send (desktop). (Progress: single and concurrent multi-file send tested; folders not done.)
- [ ] Drag-and-drop and file dialog.
- [x] Progress, speed, ETA. (Engine and CLI only; GUI display is Phase 19.)
- [ ] Cancel; pause/resume where supported. (Progress: cancel from either side tested; pause/resume not done.)
- [ ] Queue and concurrent transfers. (Progress: concurrent transfers in both directions tested; queue with limits/ordering not done.)
- [ ] Transfer history; file size/type display. (Progress: in-memory history and DB connection events; no transfers table or UI.)
- [ ] Configurable download directory; completion notifications. (Progress: CLI --download-dir; no settings UI or notifications.)

### 11.3 Tests
- [x] Unit and integration tests, large-file memory test, interruption test. (names, engine, hostile-sender, CLI end-to-end.)

## Phase 12 — Advanced File Transfer
- [ ] Transfer prioritization.
- [ ] Configurable chunk size.
- [ ] Bandwidth limits.
- [ ] Retry and interrupted-transfer recovery.
- [ ] Duplicate file detection.
- [ ] Transfer performance statistics.
- [ ] Tests for each.

## Phase 13 — Clipboard Synchronization
- [ ] Desktop clipboard monitor (Windows, Linux X11/Wayland notes).
- [ ] Manual send/receive.
- [ ] Automatic sync on desktop.
- [ ] Android: user-triggered send/receive via official APIs (no background bypass).
- [ ] Duplicate and loop prevention.
- [ ] Size limits and sensitive-content protection.
- [ ] Per-device enable/disable.
- [ ] Clipboard history where permitted.
- [ ] Tests, including loop-prevention test.

## Phase 14 — Network Monitoring
- [ ] Heartbeat-based device status and latency.
- [ ] Distinguish: local network up / internet up / local-only / device unreachable / app unavailable.
- [ ] Local network info and connectivity change detection.
- [ ] Connection history, basic statistics, transfer activity.
- [ ] Monitoring controls and notifications.
- [ ] Tests (disconnect, reconnect, IP change, no-internet network).

## Phase 15 — Remote Device Information
- [ ] Request/response for battery, storage, OS, name, app version, connectivity.
- [ ] Send notification to a device.
- [ ] Authenticate and authorize every request; user-controlled sharing settings.
- [ ] Explicitly no shell execution or remote control.
- [ ] Tests including denied requests.

## Phase 16 — Notifications
- [ ] Events: new device, pairing request, disconnect, reconnect, transfer done/failed, clipboard synced, security alerts.
- [ ] Per-event preferences.
- [ ] Native notifications on all three platforms.

## Phase 17 — Activity History and Database
- [ ] Event logging for connections, transfers, clipboard, pairing, permissions, network.
- [x] Migrations framework.
- [ ] Search, filter, sort, date range.
- [ ] Clear history and export.
- [ ] docs/DATABASE_SCHEMA.md. (Progress: documents schema v1 only.)

## Phase 18 — Advanced Device Ecosystem
- [ ] Device groups, favorites, aliases, tags.
- [ ] Device activity timeline.
- [ ] Connection quality indicators.

## Phase 19 — Advanced UI and Customization
- [ ] Design tokens (#38BDF8, #BAE6FD, #0B1120, #111827, #F8FAFC, #94A3B8).
- [ ] Dark/light/system themes.
- [ ] Dashboard from real state only.
- [ ] Loading, empty, error, success states; confirmations; tooltips; shortcuts; accessibility.
- [ ] Settings sections, language-ready architecture, About page.
- [ ] Network topology visualization, diagnostics, availability statistics, event timeline.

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
- [ ] PyInstaller build and icon/version info.
- [ ] Installer (Inno Setup) and uninstaller.
- [ ] Portable build.
- [ ] Install/uninstall test on clean Windows.

## Phase 25 — Linux Packaging and Installer
- [ ] AppImage.
- [ ] .deb package with desktop entry and icon.
- [ ] Optional Flatpak.
- [ ] Install/remove test on Kali and another distro.

## Phase 26 — Android APK and AAB Packaging
- [ ] Debug APK.
- [ ] Signed release APK (keystore kept out of Git).
- [ ] AAB.
- [ ] Permissions declared and justified; installation instructions.

## Phase 27 — Documentation and User Guides
- [ ] README, USER_GUIDE, INSTALLATION, DEVELOPER_GUIDE, BUILDING, KNOWN_LIMITATIONS.
- [ ] ARCHITECTURE, NETWORK_PROTOCOL synchronized with code.
- [ ] docs/OS_CONCEPTS.md (16 concepts, source files, demo steps).

## Phase 28 — GitHub Repository and Open-Source Preparation
- [ ] CI workflows for tests and builds.
- [ ] Issue/PR templates, CONTRIBUTING, CODE_OF_CONDUCT.
- [ ] License verified; secrets scan.

## Phase 29 — Final Cross-Platform Validation
- [ ] Full manual test pass on Windows, Linux, Android with real hardware.
- [ ] Re-run all integration pairs with release builds.
- [ ] Fix blocking issues; update KNOWN_LIMITATIONS.

## Phase 30 — Production Release
- [ ] Semantic version tag and release notes.
- [ ] Build scripts and release artifact layout.
- [ ] SHA-256 checksums for all artifacts.
- [ ] Publish GitHub release.
- [ ] Final report: delivered, tested, known limitations.
