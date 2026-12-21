# Android Restrictions and Design Consequences

Status: research notes and implementation constraints for Android. Items marked [verified] were checked against developer.android.com
on 2026-12-13; items marked [unchecked] come from general platform knowledge and must be confirmed before implementation.
Behaviour also varies by manufacturer.

## Clipboard

- [verified] From Android 10 (API 29), an app can read clipboard data only if it is the default input method editor or
  the app that currently has focus (developer.android.com/about/versions/10/privacy/changes).
- [unchecked] From Android 12 the system shows the user a notice when an app reads the clipboard; Android 13 adds a copy
  preview and a sensitive-content flag.
- Consequence: no background clipboard monitoring, and NetBridge will not use accessibility services, overlays or other
  workarounds. Supported workflows:
  - Send to computer: a Share-sheet target (`ACTION_SEND` text) and an in-app "Send clipboard" button, both user-triggered
    with the app in the foreground.
  - Receive from computer: arrives as a notification and as an in-app item with a "Copy" action; writing to the clipboard
    happens when the user acts or the app is in the foreground.
  - A Quick Settings tile or notification action that opens a short-lived activity to read the clipboard is a candidate;
    it must be tested per Android version and manufacturer before it is promised.
- The sensitive-content flag should be set when NetBridge writes the clipboard on request of the user or a paired computer.

## Background execution and battery

- [verified] Android 14 (API 34): every foreground service must declare a type in the manifest and hold the matching
  permission. NetBridge declares `connectedDevice` with `FOREGROUND_SERVICE_CONNECTED_DEVICE` and
  `CHANGE_NETWORK_STATE`, then starts it after the user completes pairing.
- [verified] Android 15 (API 35): for apps targeting 35+, `dataSync` foreground services may run 6 hours in 24, then
  `onTimeout()` is called and a new one cannot start until the app is brought to the foreground. `dataSync` services cannot be
  started from a `BOOT_COMPLETED` receiver.
- [unchecked] Doze and App Standby delay network and timers when the screen is off; a foreground service with a visible
  notification is the supported way to keep a listener alive. Asking the user to exempt the app from battery optimization
  is possible, but Google Play restricts that request; prefer guidance text and a settings link.
- Consequences: the Android device is a best-effort peer. The implemented listener runs after pairing while its
  foreground notification is present; during Doze or after Android stops the process, it may be unreachable. Android
  transfer resume is not implemented yet. The desktop must treat "phone unreachable" as normal, not an error.

## Local network access

- [verified] Android 17 (API 37): local network protection is enforced for apps targeting 37+. Outgoing and incoming TCP,
  and UDP unicast/multicast/broadcast on the local network need the runtime permission `ACCESS_LOCAL_NETWORK`
  (in the Nearby devices permission group). Apps targeting below 37 keep access implicitly. On Android 16 the
  opt-in used `NEARBY_WIFI_DEVICES`. System-mediated `NsdManager` pickers exist but select a single device, which does
  not fit a background-capable peer.
- Consequence: NetBridge needs the permission flow, a clear explanation screen, and graceful behaviour when the user
  denies it (discovery and connections are blocked; show how to enable it). Test on an Android 17 device or emulator.
- [unchecked] mDNS via `NsdManager`; receiving UDP broadcast/multicast needs a `WifiManager.MulticastLock`.

## Storage

- [unchecked] Scoped storage (API 29+): no free access to shared storage. Received files go to a user-chosen folder via the
  Storage Access Framework (`ACTION_OPEN_DOCUMENT_TREE`) or the Downloads collection through `MediaStore`. Sending uses the
  system document picker. `MANAGE_EXTERNAL_STORAGE` is restricted by Google Play and will not be requested.
- Consequences: folder send is limited to a picked document tree; file names must follow the shared sanitization rules;
  free-space checks use the destination volume.

## Notifications

- [unchecked] Android 13 (API 33) requires the runtime permission `POST_NOTIFICATIONS`. Without it the foreground
  service notification is still shown but other alerts are not. Use notification channels per category
  (devices, transfers, clipboard, security) so users can tune them.

## Device information requests

- [unchecked] Battery level via the sticky `ACTION_BATTERY_CHANGED` broadcast; free storage via `StatFs`; names and OS version
  via `Build`. Sharing remains gated by the per-device `info` permission.

## Keys and TLS

- [implemented; emulator TLS test passed] Android Keystore EC P-256 key, Keystore-generated certificate, Android
  `KeyManager`, and custom `X509TrustManager` pinned to paired certificate DER fingerprints; TLS 1.3 was confirmed on
  the API 36 emulator. Minimum API 29 physical-device TLS remains to be tested.

## Distribution

- Debug APK, signed release APK and AAB via Gradle; the signing key never enters Git. Google Play permission and
  foreground-service declarations must match actual behaviour.

## Open questions for first device tests

1. Does the clipboard tile/notification-activity approach read the clipboard reliably on the test phone?
2. How long does the listener stay reachable with the screen off, with and without battery exemption?
3. Does mDNS work on the phone's hotspot, and when the phone joins a PC's hotspot?
4. TLS 1.3 handshake with the desktop's self-signed P-256 certificates.

Sources: developer.android.com pages on Android 10 privacy changes, foreground service types, foreground service
timeouts, and local network permission.
