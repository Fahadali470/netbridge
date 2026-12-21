# Single Kali Workstation Development Workflow

NetBridge is developed from one Kali Linux workstation. Windows and Android remain first-class targets with platform-specific code and shared protocol behavior; separate developer computers are not required.

## Daily development

1. Build the Python desktop application and shared protocol/security/network code on Kali.
2. Keep the protocol specification and shared test vectors authoritative. Run desktop unit, integration, and security tests locally after each milestone.
3. Develop Kotlin/Compose sources in the same repository. Once the Android toolchain is installed on Kali, compile and run them with the Android Emulator. Use KVM acceleration when the host exposes `/dev/kvm`; Linux emulators run much slower without hardware acceleration, and the current execution environment does not expose `/dev/kvm` (the underlying Kali host must be checked separately).
4. Test Linux-to-Android interoperability locally with the desktop service and Android Emulator connected through the host's virtual network. Record emulator network details in the test results; do not treat emulator tests as physical-device validation.
5. Validate Windows behavior continuously through shared Python tests and the Windows job in GitHub Actions. For interactive Windows-only debugging, use a Windows VM hosted on Kali when available. No separate Windows development computer is part of the workflow.

## Build artifacts near release

- Build Android APK/AAB artifacts on Kali with the Android SDK, JDK 17, and Gradle wrapper. The emulator can install and test the APK on the same workstation.
- Build Windows executables/installers on a Windows environment: either a Windows VM on Kali or the repository's `windows-latest` GitHub Actions runner. PyInstaller is not a Linux-to-Windows cross-compiler, so do not try to produce a genuine Windows executable directly on Kali.
- Build Linux packages on Kali and validate installation locally.
- Keep signing keys and VM images out of Git. Store release signing secrets only in a protected local environment or CI secret store.

## Validation limits

Kali-only tests establish shared protocol behavior and Linux operation. They do not prove Windows OS integration, Android background behavior, or real-device networking. Mark those results as emulator/VM tested, partially tested, or blocked as appropriate. The release validation phase must exercise Windows and Android artifacts in their VM/emulator environments; physical hardware is an additional check, not a prerequisite for everyday development.

## Tooling references

- [Android Emulator hardware acceleration on Linux](https://developer.android.com/studio/run/emulator-acceleration)
- [Android Emulator networking](https://developer.android.com/studio/run/emulator-networking)
- [PyInstaller platform support](https://pyinstaller.org/en/stable/)
