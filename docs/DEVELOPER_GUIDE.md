# Developer Guide (early)

## Desktop environment

Requirements: Python 3.11 or newer (3.12 is what has been tested), git. The package is `desktop/` (`pyproject.toml`).

Linux (Debian, Ubuntu, Kali): `./scripts/setup_linux.sh`. It creates `desktop/.venv`, installs the package with dev tools,
then runs ruff, mypy and pytest. It was verified end to end on Ubuntu 24.04 in a fresh copy of the repository (167 tests);
it has not been run on Kali yet. If the window does not start with a Qt "xcb" error, install the libraries the script prints
(`libxcb-cursor0` and friends).

Windows 10/11: install Python 3.11+ from python.org, then in PowerShell `scripts\setup_windows.ps1` (written, not run yet).
On first listening, Windows Defender Firewall will ask for permission; allow **private** networks only.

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
to `main` and pull requests. The file passed YAML and actionlint checks locally but **has not run on GitHub yet**, so the
Windows job in particular is unverified. An Android job is added in roadmap Phase 26.

## Android environment

Status: the project in `android/` is a skeleton that has **never been built**. To set up (Kali or Windows):

1. JDK 17 or newer (AGP 8.13 needs 17). Kali: `sudo apt install openjdk-17-jdk` (or the newest `openjdk-*-jdk` your release offers);
   check with `java -version`.
2. Install Android Studio from developer.android.com/studio. In SDK Manager install the Android SDK Platform for API 36,
   Platform-Tools, Build-Tools, and (optional) the emulator and a system image. Accept licences.
3. Open the `android/` folder in Android Studio and let it sync (it offers to create the Gradle wrapper for Gradle 8.13).
   Command line alternative with Gradle installed: `cd android && gradle wrapper --gradle-version 8.13`, then
   `./gradlew assembleDebug` and `./gradlew test`.
4. Real phone: enable Developer options and USB debugging, check `adb devices`, then `./gradlew installDebug`.
5. `local.properties` (SDK path) is created by Android Studio and is git-ignored.

Expect to adjust versions in `android/gradle/libs.versions.toml` on the first build (see the comment at its top).
Use a real phone for network tests: the emulator normally sits behind a virtual NAT, so LAN discovery between it and
your computer usually does not work.

## Try it on two real machines (same Wi-Fi, no internet needed)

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
