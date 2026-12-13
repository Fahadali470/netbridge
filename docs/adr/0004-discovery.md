# ADR 0004: Discovery

Status: accepted (implemented on desktop, loopback tested).

Decision: mDNS/DNS-SD (`_netbridge._tcp`) as the primary method, UDP announce/query (broadcast by default) as fallback,
manual address entry as last resort. Discovery data is an unauthenticated hint; identity comes only from the pinned TLS
handshake.

Why: no subnet scanning (required), works with no internet, and uses standard system facilities on each platform.

Alternatives considered:
- Subnet scan: noisy, slow, rejected by the requirements.
- SSDP/UPnP: heavier and often disabled on routers.
- Wi-Fi Direct / Bluetooth LE: separate permissions and radios; possible future "direct connection" feature.
- Central rendezvous server: contradicts no cloud.

Consequences: some networks block multicast or isolate clients (guest Wi-Fi), so manual connect must stay available.
Packets reveal device name and OS to the LAN. Android 17 adds a local-network permission (ANDROID_CONSTRAINTS.md).
