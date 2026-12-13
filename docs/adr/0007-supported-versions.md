# ADR 0007: Supported platform versions

Status: proposed (not yet validated on devices).

Decision: Windows 10 and 11; Linux with Python 3.12 (older Python untested); Android minSdk 29 (Android 10).

Why for Android 10: clipboard access is already restricted from this version (so behaviour is uniform), scoped storage is
the baseline, and TLS 1.3 support is expected there (to be confirmed on a device or emulator). It avoids carrying
pre-Android-10 background and storage code paths.

Alternatives considered: minSdk 26 or lower (more devices, but legacy storage/clipboard behaviour and extra security risk);
minSdk 31+ (simpler foreground-service rules, fewer devices).

Consequences: revisit after testing on real hardware; targetSdk should follow Google Play requirements and the Android 15
and 17 behaviour changes in ANDROID_CONSTRAINTS.md.
