# Developer Guide (early)

## Desktop environment

Requirements: Python 3.11 or newer (3.12 is what has been tested), git. The package is `desktop/` (`pyproject.toml`).

Linux (Debian, Ubuntu, Kali): `./scripts/setup_linux.sh`. It creates `desktop/.venv`, installs the package with dev tools,
then runs ruff, mypy and pytest. It was verified end to end on Ubuntu 24.04 in a fresh copy of the repository (167 tests).
The current Kali workspace passes the full desktop test suite and the headless GUI smoke test. If the window does not start
with a Qt "xcb" error, install the libraries the script prints (`libxcb-cursor0` and friends).

Windows 10/11 is a target, not a required development workstation. Use the Windows CI runner for routine Windows testing
and builds, or run a Windows VM hosted on Kali for interactive debugging. `scripts/setup_windows.ps1` bootstraps Python 3.11+
and the desktop dependencies inside that Windows environment. On first listening, allow **private** networks only.

The single-workstation approach, emulator/VM strategy, and validation limits are described in
[SINGLE_WORKSTATION_WORKFLOW.md](SINGLE_WORKSTATION_WORKFLOW.md).

Manual setup: `cd desktop && python3 -m venv .venv && source .venv/bin/activate && pip install -e ".[dev]"`.
`desktop/requirements-lock.txt` lists the exact package versions of the verified environment.

## Everyday commands (from `desktop/`, venv active)

```
ruff check . && ruff format --check .   # lint and formatting (ruff format . fixes formatting)
mypy                                    # type check
QT_QPA_PLATFORM=offscreen python -m pytest -q    # tests (PowerShell: $env:QT_QPA_PLATFORM="offscreen")
python -m netbridge                     # window;  python -m netbridge --smoke-test  (headless check)
python -m netbridge.cli --help          # command line tool
```
Data lives in `$NETBRIDGE_HOME`, else an existing `~/.netbridge`, else `~/.local/share/netbridge` (Linux) or
`%APPDATA%\NetBridge` (Windows). Use a separate `--data-dir` per simulated device when testing on one machine.

## VS Code

Open the repository root. `.vscode/` provides settings (interpreter `desktop/.venv`, pytest, ruff format on save),
launch configurations (window, CLI, current test file), tasks (Tests, Lint, Types) and extension recommendations.

## Continuous integration

`.github/workflows/ci.yml` runs lint, mypy, tests and the window smoke test on Ubuntu and Windows (Python 3.12) for pushes
to `main` and pull requests. The matrix is configured but cannot run until a GitHub remote is connected and code is pushed.
Android builds/tests are performed on Kali after installing the SDK, then added to CI/release automation.

## Android environment

The Android source has been compiled and unit-tested from Kali using JDK 17 and API 36. The local SDK/JDK are kept under ignored `.toolchain/` and are not committed. Load the environment with `source scripts/android_env.sh`; then run `cd android && ./gradlew testDebugUnitTest assembleDebug`.

The local Android Emulator AVD has not completed boot in this execution runtime because `/dev/kvm` is unavailable. The x86_64 TCG fallback starts QEMU but does not bring up Android's package/activity services. Check KVM on the underlying Kali host with `emulator -accel-check`; if available, launch the AVD and install with `adb install -r app/build/outputs/apk/debug/app-debug.apk`.

For a fresh Kali setup, install the Android toolchain as follows:

1. JDK 17 (AGP 8.13 requires at least 17). Kali: `sudo apt install openjdk-17-jdk`; check with `java -version` and select JDK 17 if several JDKs are installed.
2. Install Android Studio from developer.android.com/studio. In SDK Manager install the Android SDK Platform for API 36,
   Platform-Tools, Build-Tools, and (optional) the emulator and a system image. Accept licences.
3. Open the `android/` folder in Android Studio and let it sync, or use command-line Gradle to generate the Gradle 8.13
   wrapper. Commit the wrapper scripts/JAR (not generated build output), then use `./gradlew assembleDebug` and `./gradlew test`.
4. Create an Android Virtual Device and run it on Kali. Check `emulator -accel-check`; Linux acceleration uses KVM.
   If `/dev/kvm` is unavailable, use static/build tests and defer emulator launch until hardware virtualization is exposed.
5. A physical phone is optional for daily development and can be used for final hardware-specific checks.
6. `local.properties` (SDK path) is created by Android Studio and is git-ignored.

Expect to adjust versions in `android/gradle/libs.versions.toml` on the first build (see the comment at its top).
Use emulator/VM networking deliberately for local interoperability tests; record virtual-network constraints and do not
claim they are equivalent to physical-device discovery on Wi-Fi.

## Optional physical-device integration check (same Wi-Fi, no internet needed)

Replace names and addresses. Machine A:

```
python -m netbridge.cli --data-dir ~/.nb --name A pair-listen
```
It prints `PAIRING_PORT <port>` and later a 6-digit code. Machine B:

```
python -m netbridge.cli --data-dir ~/.nb --name B pair <A-ip> <port>
```
Compare the two codes; type `y` on both if equal. Then on A: `... listen` (prints `LISTENING <port>`), and on B:
`... ping <A-ip> <port> <A-device-id>` (get the id from `... id` on A, or `... devices` on B).
`... discover --duration 5` shows devices found by UDP broadcast. Allow the ports through the firewall if needed.

## Sending files (CLI)

On the receiving machine (prints `LISTENING <port>`; each offer asks `y/N` unless `--auto-accept`):

```
python -m netbridge.cli --data-dir ~/.nb --name A listen --download-dir ~/NetBridge
```
On the sending machine:

```
python -m netbridge.cli --data-dir ~/.nb --name B send <A-ip> <port> <A-device-id> file1 file2
```
The receiver needs the `files` permission for the sender (on by default after pairing; `perm ID files off` refuses).
Files land in the download folder under a sanitized name and are never overwritten (`name (1).ext`).
Partial data lives in `<download-dir>/.netbridge-partial` and is removed on failure or cancel.

## Managing paired devices (CLI)

Use the full id or any prefix of 6+ characters.

```
... devices
... rename ID "Kitchen PC"        # local alias only
... block ID / unblock ID / remove ID
... perm ID                         # show permissions
... perm ID clipboard on            # files, clipboard, info, notifications
... history ID
```
Data is stored in `<data-dir>/netbridge.db` (see DATABASE_SCHEMA.md). Permissions are stored now; features will enforce them as they are added (file transfer, clipboard, device info).

## Layout

See ARCHITECTURE.md. Tests live in `desktop/tests`; each module has its own test file.
