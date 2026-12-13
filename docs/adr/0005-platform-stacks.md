# ADR 0005: Implementation stacks

Status: accepted.

Decision: desktop = Python 3, asyncio, PySide6, SQLite; Android = native Kotlin, Jetpack Compose, coroutines, Room.
Two implementations of one protocol.

Why: Python/asyncio gives fast, testable networking and matches the project's OS concepts goals; PySide6 gives a native
looking GUI on Windows and Linux. Android restrictions (background, clipboard, storage, notifications) need native APIs.

Alternatives considered:
- Flutter or Kotlin Multiplatform for everything: fewer languages, but desktop networking/OS integration and the OS-concepts goal fit Python better.
- Electron: heavy and weak for low-level socket and OS demonstrations.
- Pure web app: cannot do discovery, background services or clipboard properly.

Consequences: protocol logic exists twice; shared vectors and interop tests are mandatory (CROSS_PLATFORM.md).
PyInstaller packaging for Windows and Linux; Gradle for Android.
