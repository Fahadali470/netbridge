# NetBridge

**Your Devices. Your Network. Your Data. No Cloud Required.**

NetBridge connects Windows, Linux and Android devices over the local network (Wi-Fi, hotspot, Ethernet) with no
cloud account and no internet: discovery, secure pairing, file sharing, clipboard sync and network monitoring.

> **Status: early development (version 0.1.0).** Only parts of the desktop engine exist. There is no usable
> end-user app yet and no installer. See [phases.md](phases.md) for exactly what is done and tested.

## What works today (desktop, command line, tested on localhost only)

- Device discovery on the local network (mDNS and UDP) with manual connect as fallback.
- Pairing two devices by comparing a 6-digit code on both screens.
- Encrypted, mutually authenticated sessions (TLS 1.3, pinned certificates).
- Sending a file to a paired device with SHA-256 verification, no overwrites, and per-device permissions.
- A minimal window that shows this device's identity and number of paired devices.

## What does not exist yet

The full desktop interface, clipboard sync, network monitor, notifications, resumable transfers and folders,
the Android app, installers and packages. Nothing has been tested on Windows, Android, or between two real machines yet.

## Try it (developers)

```
./scripts/setup_linux.sh          # Linux; Windows: scripts\setup_windows.ps1
cd desktop && source .venv/bin/activate
python -m netbridge               # window
python -m netbridge.cli --help    # command line tool
```
Step-by-step instructions for pairing and sending a file between two machines: [docs/DEVELOPER_GUIDE.md](docs/DEVELOPER_GUIDE.md).

## Documentation

[Architecture](docs/ARCHITECTURE.md) · [Protocol](docs/NETWORK_PROTOCOL.md) · [Security](docs/SECURITY.md) ·
[Threat model](docs/THREAT_MODEL.md) · [Requirements](docs/REQUIREMENTS.md) · [Android notes](docs/ANDROID_CONSTRAINTS.md) ·
[Decisions](docs/adr/)

## Privacy

No account, no telemetry, no cloud. Data stays on your devices. Discovery announcements on the local network include the
device name and OS in plain text (see the threat model).

## License

MIT. See [LICENSE](LICENSE).
