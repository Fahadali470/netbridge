# NetBridge Discovery Troubleshooting

This guide covers desktop UDP and mDNS discovery. Discovery packets are unauthenticated hints; pairing and pinned TLS establish identity. Results from loopback, an Android emulator, and a real Wi-Fi/Ethernet LAN are different test environments and must be recorded separately.

## Quick checks

1. Put both peers on the same local network and check that client isolation/AP isolation is disabled. Guest Wi-Fi commonly blocks peer traffic.
2. Allow NetBridge on the host firewall for private/local networks. Discovery uses UDP port `47831`; the announced TCP port is selected by the listener and must also be allowed for pairing/session tests.
3. Start the listener and confirm it prints `DISCOVERY udp=<port>`. Check `LISTENING <port>` separately; UDP discovery does not prove the TCP service is reachable.
4. On another peer, run `python -m netbridge.cli --name <name> discover --duration 10`. The CLI should print `DEVICE` records. If broadcast is blocked, use the CLI's configured UDP target or enter the peer address manually.
5. Check that both peers have the expected interface/address (`ip addr` on Linux; `ipconfig` on Windows). VPNs, containers, and multiple NICs can select or advertise the wrong interface.

## UDP broadcast and fallback

The desktop UDP listener binds all IPv4 interfaces by default and enables socket broadcast. It periodically sends announcements to `255.255.255.255:47831` and answers unicast queries. If a network blocks limited broadcast, configure a directed broadcast or unicast target with the CLI's UDP target option; do not assume loopback tests prove broadcast forwarding on a LAN.

## mDNS

NetBridge advertises `_netbridge._tcp.local.`. UDP 5353 multicast must be allowed on the local link. Routers normally do not forward mDNS across VLANs. Check the interface list and `advertise_ip` if a host has multiple network interfaces.

## Android emulator

Android `NsdManager` and local network integration are still pending in Phase 5. An emulator's virtual network does not equal physical Wi-Fi multicast. Record emulator version/API, host interface, emulator address, and whether the peer is the host or another physical device. Do not report emulator discovery as a physical-device result.

## Collecting useful evidence

Record OS, app version, interface/IP, discovery method (UDP broadcast, configured unicast, or mDNS), time from start/refresh to the first peer event, firewall state, and whether the peer was loopback, emulator, or a second physical machine. Never include private keys or pairing secrets in logs.
