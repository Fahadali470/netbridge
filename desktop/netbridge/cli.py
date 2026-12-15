"""Developer CLI for exercising NetBridge on real machines.

python -m netbridge.cli --data-dir ~/.netbridge --name Laptop id
python -m netbridge.cli ... pair-listen            # show a code, wait for a peer
python -m netbridge.cli ... pair HOST PORT         # pair with a listening peer
python -m netbridge.cli ... devices
python -m netbridge.cli ... listen [--duration S]  # accept sessions + run discovery
python -m netbridge.cli ... ping HOST PORT DEVICE_ID
python -m netbridge.cli ... discover [--duration S]
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import socket
import sys
from pathlib import Path

from netbridge.core.paths import default_data_dir
from netbridge.db.database import Database
from netbridge.db.devices import PERMISSIONS, DeviceError, DeviceStore
from netbridge.discovery.announce import DISCOVERY_PORT, Announce
from netbridge.discovery.registry import DeviceRegistry
from netbridge.discovery.udp import UdpDiscovery
from netbridge.net.node import APP_VERSION, Node
from netbridge.net.pairing_flow import PairingError, PairingService
from netbridge.security import identity as idm
from netbridge.transfer.engine import TRANSFER_TYPES, TransferError, TransferManager, TransferState


def out(*a) -> None:
    print(*a, flush=True)


def build(args) -> tuple[Node, DeviceStore]:
    d = Path(args.data_dir).expanduser()
    ident = idm.load_or_create(d, args.name)
    node = Node(ident, args.name, os_name=sys.platform if sys.platform != "linux" else "linux")
    ts = DeviceStore(Database(d / "netbridge.db"))
    n = ts.import_legacy_json(d / "trust.json")
    if n:
        out(f"IMPORTED {n} devices from trust.json")
    ts.apply_to(node)
    return node, ts


async def ask(prompt: str) -> bool:
    loop = asyncio.get_running_loop()
    line = await loop.run_in_executor(None, sys.stdin.readline)
    return line.strip().lower() in ("y", "yes")


def make_pairing(node: Node, ts: DeviceStore, ttl: float) -> PairingService:
    async def confirm(info: dict, sas: str) -> bool:
        out(f"SAS {sas} peer={info['name']} id={info['device_id'][:12]}")
        out("Do both screens show the same code? [y/N]")
        return await ask("")

    def on_paired(info: dict, pem: bytes) -> None:
        ts.add(info, pem)
        out(f"PAIRED {info['device_id']} {info['name']}")

    return PairingService(node, confirm, on_paired, ttl=ttl)


def resolve_id(ts: DeviceStore, prefix: str) -> str | None:
    if len(prefix) < 6:
        return None
    m = [fp for fp in ts.list() if fp.startswith(prefix)]
    return m[0] if len(m) == 1 else None


def make_reporter(ts: DeviceStore, fp: str):
    last: dict[str, int] = {}

    def report(st: TransferState) -> None:
        if st.state in ("done", "failed", "cancelled", "rejected"):
            out(f"TRANSFER {st.direction} {st.state} {st.name} {st.size} {st.error}".rstrip())
            ts.record_event(fp, f"file_{'sent' if st.direction == 'send' else 'received'}_{st.state}", detail=st.name)
        elif st.size and st.state == "active":
            pct = st.bytes_done * 100 // st.size // 10 * 10
            if last.get(st.transfer_id) != pct:
                last[st.transfer_id] = pct
                out(f"PROGRESS {st.direction} {st.name} {pct}% {st.speed / 1e6:.1f} MB/s")

    return report


def parse_target(s: str) -> tuple[str, int]:
    h, _, p = s.rpartition(":")
    return h, int(p)


async def cmd_listen(args, node: Node, ts: DeviceStore) -> int:
    port = await node.start(args.host, args.port)
    out(f"LISTENING {port}")
    reg = DeviceRegistry(node.identity.device_id, ttl=args.ttl)
    reg.listeners.append(
        lambda k, d: out(f"DEVICE {k} {d.name} host={d.hostname or '-'} {d.ip}:{d.port} online={d.online}")
    )
    ann = Announce(
        node.identity.device_id, node.name, node.os_name, node.device_type, APP_VERSION, port, socket.gethostname()[:64]
    )
    udp = UdpDiscovery(
        reg,
        ann,
        listen_port=args.udp_port,
        interval=args.interval,
        targets=[parse_target(t) for t in args.udp_target] or None,
    )
    out(f"DISCOVERY udp={await udp.start()}")
    mdns = None
    if not args.no_mdns:
        from netbridge.discovery.mdns import MdnsDiscovery

        mdns = MdnsDiscovery(reg, ann, advertise_ip=args.advertise_ip or _local_ip())
        await mdns.start()

    download_dir = Path(args.download_dir)  # already expanded in main()

    async def on_sess(s):
        out(f"SESSION {s.peer_info.get('name')} {s.peer_info.get('device_id', '')[:12]}")
        ts.record_event(s.peer_fp, "connected")
        ts.touch(s.peer_fp, s.writer.get_extra_info("peername")[0])

        async def decide(info: dict) -> bool:
            if args.auto_accept:
                return True
            out(f"OFFER {info['name']} {info['size']} bytes from {info['peer'].get('name')}. Accept? [y/N]")
            return await ask("")

        mgr = TransferManager(
            s,
            download_dir,
            decide,
            allowed=lambda: ts.has_permission(s.peer_fp, "files"),
            on_update=make_reporter(ts, s.peer_fp),
        )

        async def hm(sess, m):
            if m.type in TRANSFER_TYPES:
                await mgr.on_message(sess, m)
            else:
                out(f"MESSAGE {m.type} {m.body}")

        try:
            reason = await s.run(hm, mgr.on_data, heartbeat=None)
        finally:
            mgr.abort_all()
        ts.record_event(s.peer_fp, "disconnected", detail=reason)
        out(f"SESSION_CLOSED {reason}")

    node.on_session = on_sess
    try:
        await asyncio.sleep(args.duration) if args.duration else await asyncio.Event().wait()
    finally:
        await udp.stop()
        if mdns:
            await mdns.stop()
        await node.stop()
    return 0


def _local_ip() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))  # no packet is sent; selects the LAN interface
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


async def main_async(args) -> int:
    node, ts = build(args)
    if args.cmd == "id":
        out(node.identity.device_id)
        return 0
    if args.cmd == "devices":
        for fp, d in ts.list().items():
            out(f"{fp} {d['display_name']} {d['os']} {'BLOCKED' if d['blocked'] else 'ok'}")
        return 0
    if args.cmd in ("rename", "block", "unblock", "remove", "perm", "history"):
        dev_id = resolve_id(ts, args.device_id)
        if dev_id is None:
            out("UNKNOWN_DEVICE")
            return 2
        try:
            if args.cmd == "rename":
                ts.rename(dev_id, args.alias)
            elif args.cmd == "block":
                ts.set_blocked(dev_id, True)
            elif args.cmd == "unblock":
                ts.set_blocked(dev_id, False)
            elif args.cmd == "remove":
                ts.remove(dev_id)
            elif args.cmd == "perm":
                if args.value is None:
                    out(" ".join(f"{k}={'on' if v else 'off'}" for k, v in ts.permissions(dev_id).items()))
                else:
                    ts.set_permission(dev_id, args.perm, args.value == "on")
            elif args.cmd == "history":
                for e in ts.history(dev_id, 20):
                    out(" ".join(str(x) for x in (e["ts"], e["event"], e["ip"], e["detail"]) if x))
        except DeviceError as e:
            out(f"ERROR {e}")
            return 1
        out("OK")
        return 0
    if args.cmd == "pair-listen":
        svc = make_pairing(node, ts, args.timeout)
        out(f"PAIRING_PORT {await svc.start(args.host, args.port)} id={node.identity.device_id[:12]}")
        try:
            for _ in range(int(args.timeout * 10)):
                await asyncio.sleep(0.1)
                if any(True for _ in ts.list().values()) and args.once and not svc._busy:
                    break
        finally:
            await svc.stop()
        return 0
    if args.cmd == "pair":
        svc = make_pairing(node, ts, args.timeout)
        try:
            await svc.pair_with(args.host, args.port)
        except PairingError as e:
            out(f"PAIR_FAILED {e}")
            return 1
        return 0
    if args.cmd == "ping":
        peer_id = resolve_id(ts, args.device_id)
        if peer_id is None:
            out("UNKNOWN_DEVICE (pair first)")
            return 2
        sess = await node.connect(args.host, args.port, ts.pem(peer_id))
        task = asyncio.create_task(sess.run(lambda *_: asyncio.sleep(0), heartbeat=0.2))
        await asyncio.sleep(1.0)
        out(f"RTT {sess.rtt_ms:.2f} ms peer={sess.peer_info['name']}" if sess.rtt_ms is not None else "NO_RTT")
        await sess.close()
        await task
        return 0
    if args.cmd == "send":
        peer_id = resolve_id(ts, args.device_id)
        if peer_id is None:
            out("UNKNOWN_DEVICE (pair first)")
            return 2
        sess = await node.connect(args.host, args.port, ts.pem(peer_id))
        send_dir = Path(args.data_dir) / "downloads"  # never used: this command refuses incoming files

        async def refuse(info: dict) -> bool:
            return False  # the send command does not receive files

        mgr = TransferManager(sess, send_dir, refuse, on_update=make_reporter(ts, peer_id))
        task = asyncio.create_task(sess.run(mgr.on_message, mgr.on_data, heartbeat=None))
        rc = 0
        try:
            for f in args.files:
                try:
                    st = await mgr.send_file(f)
                    out(f"SENT {st.name} {st.size}")
                except TransferError as e:
                    out(f"SEND_FAILED {Path(f).name} {e}")
                    rc = 1
        finally:
            await sess.close()
            await asyncio.gather(task, return_exceptions=True)
            mgr.abort_all()
        return rc
    if args.cmd == "discover":
        reg = DeviceRegistry(node.identity.device_id)
        reg.listeners.append(lambda k, d: out(f"DEVICE {k} {d.name} {d.os} {d.ip}:{d.port}"))
        ann = Announce(node.identity.device_id, node.name, node.os_name, node.device_type, APP_VERSION, 1)
        udp = UdpDiscovery(reg, ann, targets=None)
        await udp.start()
        udp.refresh()
        await asyncio.sleep(args.duration)
        await udp.stop()
        return 0
    if args.cmd == "listen":
        return await cmd_listen(args, node, ts)
    return 1


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="netbridge")
    p.add_argument("--data-dir", default=str(default_data_dir()), help="default: %(default)s")
    p.add_argument("--name", default=socket.gethostname())
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("id")
    sub.add_parser("devices")
    s = sub.add_parser("rename")
    s.add_argument("device_id")
    s.add_argument("alias")
    for c in ("block", "unblock", "remove", "history"):
        sub.add_parser(c).add_argument("device_id")
    s = sub.add_parser("perm")
    s.add_argument("device_id")
    s.add_argument("perm", nargs="?", choices=PERMISSIONS)
    s.add_argument("value", nargs="?", choices=("on", "off"))
    s = sub.add_parser("pair-listen")
    s.add_argument("--host", default="0.0.0.0")
    s.add_argument("--port", type=int, default=0)
    s.add_argument("--timeout", type=float, default=120)
    s.add_argument("--once", action="store_true")
    s = sub.add_parser("pair")
    s.add_argument("host")
    s.add_argument("port", type=int)
    s.add_argument("--timeout", type=float, default=120)
    s = sub.add_parser("ping")
    s.add_argument("host")
    s.add_argument("port", type=int)
    s.add_argument("device_id")
    s = sub.add_parser("send")
    s.add_argument("host")
    s.add_argument("port", type=int)
    s.add_argument("device_id")
    s.add_argument("files", nargs="+")
    s = sub.add_parser("discover")
    s.add_argument("--duration", type=float, default=5)
    s = sub.add_parser("listen")
    s.add_argument("--host", default="0.0.0.0")
    s.add_argument("--port", type=int, default=0)
    s.add_argument("--duration", type=float, default=0)
    s.add_argument("--udp-port", type=int, default=DISCOVERY_PORT)
    s.add_argument("--udp-target", action="append", default=[], help="HOST:PORT, repeatable (default: broadcast)")
    s.add_argument("--interval", type=float, default=5.0)
    s.add_argument("--ttl", type=float, default=15.0)
    s.add_argument("--no-mdns", action="store_true")
    s.add_argument("--advertise-ip")
    s.add_argument("--download-dir", default="~/NetBridge")
    s.add_argument(
        "--auto-accept",
        action="store_true",
        help="accept every file offered by a paired device that has the files permission (no prompt)",
    )
    args = p.parse_args(argv)
    if getattr(args, "download_dir", None):
        args.download_dir = str(Path(args.download_dir).expanduser())
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING)
    try:
        return asyncio.run(main_async(args))
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
