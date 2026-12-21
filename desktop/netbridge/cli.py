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

from netbridge.clipboard.sync import ClipboardError, ClipboardSyncManager
from netbridge.core.paths import default_data_dir
from netbridge.core.remote_info import (
    RemoteInfoError,
    build_info_request,
    build_notify_payload,
    process_info_request,
    validate_incoming_notify,
)
from netbridge.db.activity import ACTIVITY_CATEGORIES, ActivityStore
from netbridge.db.clipboard import ClipboardStore
from netbridge.db.database import Database
from netbridge.db.devices import PERMISSIONS, DeviceError, DeviceStore
from netbridge.db.settings import SettingsStore
from netbridge.db.transfers import TransferStore
from netbridge.discovery.announce import DISCOVERY_PORT, Announce
from netbridge.discovery.registry import DeviceRegistry
from netbridge.discovery.udp import UdpDiscovery
from netbridge.monitor import NetworkMonitor
from netbridge.net.node import APP_VERSION, Node
from netbridge.net.pairing_flow import PairingError, PairingService
from netbridge.security import identity as idm
from netbridge.transfer.engine import TRANSFER_TYPES, TransferError, TransferManager, TransferState
from netbridge.transfer.queue import TransferQueue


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

    settings = SettingsStore(ts.db)
    download_dir = Path(args.download_dir) if args.download_dir else settings.download_dir()
    tstore = TransferStore(ts.db)

    async def on_sess(s):
        out(f"SESSION {s.peer_info.get('name')} {s.peer_info.get('device_id', '')[:12]}")
        ts.record_event(s.peer_fp, "connected")
        ts.touch(s.peer_fp, s.writer.get_extra_info("peername")[0])

        async def decide(info: dict) -> bool:
            if args.auto_accept:
                return True
            tag = "RESUME " if info.get("resume") else ""
            out(f"{tag}OFFER {info.get('rel_path') or info['name']} {info['size']} bytes from {info['peer'].get('name')}. Accept? [y/N]")
            return await ask("")

        mgr = TransferManager(
            s,
            download_dir,
            decide,
            allowed=lambda: ts.has_permission(s.peer_fp, "files"),
            chunk_size=settings.chunk_size(),
            on_update=make_reporter(ts, s.peer_fp),
            store=tstore,
            bandwidth_limit_bps=settings.bandwidth_limit_bps(),
            skip_duplicates=settings.skip_duplicates(),
        )

        clip_mgr = ClipboardSyncManager(
            node.identity.device_id,
            store=ClipboardStore(ts.db),
            max_bytes=settings.clipboard_max_bytes(),
            block_sensitive=settings.clipboard_block_sensitive(),
            save_history=settings.clipboard_save_history(),
        )

        mon = NetworkMonitor(check_internet_by_default=False)

        async def hm(sess, m):
            if m.type in TRANSFER_TYPES:
                await mgr.on_message(sess, m)
            elif m.type == "clipboard_push":
                allowed = ts.has_permission(sess.peer_fp, "clipboard")
                item = clip_mgr.handle_incoming(sess.peer_fp, m.body, allowed=allowed)
                if item is not None:
                    ts.record_event(sess.peer_fp, "clipboard_received", detail=f"{item['size_bytes']} B")
                    out(f"CLIPBOARD {item['size_bytes']} {item['text']}")
                elif not allowed:
                    out("CLIPBOARD_DENIED not_permitted")
            elif m.type == "info_request":
                allowed = ts.has_permission(sess.peer_fp, "info")
                resp = process_info_request(
                    m.body,
                    allowed=allowed,
                    sharing_prefs=settings.info_sharing_prefs(),
                    device_name=node.name,
                    storage_dir=download_dir,
                    network_snapshot=mon.snapshot(),
                )
                await sess.send("info_response", resp)
                out(f"INFO_REQUEST ok={resp.get('ok')} err={resp.get('error', '')}".rstrip())
            elif m.type == "notify":
                allowed = ts.has_permission(sess.peer_fp, "notifications") and settings.allow_remote_notify()
                item = validate_incoming_notify(m.body, allowed=allowed)
                if item is not None:
                    ts.record_event(sess.peer_fp, "notify_received", detail=item["title"])
                    out(f"NOTIFY {item['urgency']} {item['title']}: {item['body']}")
                else:
                    out("NOTIFY_DENIED not_permitted")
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

        tstore = TransferStore(ts.db)
        settings = SettingsStore(ts.db)
        chunk_sz = args.chunk_size if args.chunk_size is not None else settings.chunk_size()
        bw_bps = args.bandwidth_limit if args.bandwidth_limit is not None else settings.bandwidth_limit_bps()
        dedup = args.skip_duplicates or settings.skip_duplicates()
        retries = args.max_retries if args.max_retries is not None else settings.max_retries()
        mgr = TransferManager(
            sess,
            send_dir,
            refuse,
            chunk_size=chunk_sz,
            on_update=make_reporter(ts, peer_id),
            store=tstore,
            bandwidth_limit_bps=bw_bps,
            skip_duplicates=dedup,
        )
        task = asyncio.create_task(sess.run(mgr.on_message, mgr.on_data, heartbeat=None))
        rc = 0
        try:
            if args.resume:
                if len(args.files) != 1:
                    out("ERROR --resume requires exactly one file path")
                    return 2
                try:
                    st = await mgr.resume_file(args.files[0], args.resume)
                    out(f"SENT {st.rel_path or st.name} {st.size}")
                except TransferError as e:
                    out(f"SEND_FAILED {Path(args.files[0]).name} {e}")
                    rc = 1
            else:
                q = TransferQueue(mgr, max_concurrent=args.max_concurrent, max_retries=retries)
                try:
                    items = q.enqueue_many(args.files, priority=args.priority, resumable=args.resumable)
                except TransferError as e:
                    out(f"SEND_FAILED {e}")
                    return 1
                results = await q.wait_all(return_exceptions=True)
                for it, res in zip(items, results, strict=True):
                    if isinstance(res, BaseException):
                        out(f"SEND_FAILED {it.rel_path or it.name} {res}")
                        rc = 1
                    elif res.state == "duplicate_skipped":
                        out(f"DUPLICATE_SKIPPED {res.rel_path or res.name} {res.size}")
                    else:
                        out(f"SENT {res.rel_path or res.name} {res.size}")
        finally:
            await sess.close()
            await asyncio.gather(task, return_exceptions=True)
            mgr.abort_all()
        return rc
    if args.cmd == "transfers":
        tstore = TransferStore(ts.db)
        if args.stats:
            st = tstore.stats()
            out(
                f"STATS completed={st['completed_count']} failed={st['failed_count']} "
                f"duplicates={st['duplicate_count']} bytes={st['total_bytes']} "
                f"avg_bps={st['avg_speed_bps']:.1f} peak_bps={st['peak_speed_bps']:.1f}"
            )
            return 0
        if args.clear:
            n = tstore.clear(state=args.state)
            out(f"CLEARED {n}")
            return 0
        for r in tstore.list(limit=args.limit, state=args.state, direction=args.direction):
            label = r["rel_path"] or r["name"]
            out(
                f"{r['transfer_id']} {r['direction']} {r['state']} {r['file_type']} "
                f"{r['size_human']} {label}".rstrip()
            )
        return 0
    if args.cmd == "clipboard":
        cstore = ClipboardStore(ts.db)
        settings = SettingsStore(ts.db)
        if args.action == "clear":
            out(f"CLEARED {cstore.clear()}")
            return 0
        if args.action == "history":
            for r in cstore.list(limit=args.limit):
                out(f"{r['id']} {r['direction']} {r['size_bytes']} {r['text']}")
            return 0
        if args.action == "send":
            peer_id = resolve_id(ts, args.device_id)
            if peer_id is None:
                out("UNKNOWN_DEVICE (pair first)")
                return 2
            if not ts.has_permission(peer_id, "clipboard"):
                out("CLIPBOARD_DENIED not_permitted")
                return 1
            clip_mgr = ClipboardSyncManager(
                node.identity.device_id,
                store=cstore,
                max_bytes=settings.clipboard_max_bytes(),
                block_sensitive=settings.clipboard_block_sensitive(),
                save_history=settings.clipboard_save_history(),
            )
            try:
                payload = clip_mgr.prepare_outgoing(args.text, manual=True)
            except ClipboardError as e:
                out(f"CLIPBOARD_REJECTED {e}")
                return 1
            assert payload is not None
            sess = await node.connect(args.host, args.port, ts.pem(peer_id))
            try:
                await sess.send("clipboard_push", payload)
                ts.record_event(peer_id, "clipboard_sent", detail=f"{len(args.text.encode('utf-8'))} B")
                out(f"CLIPBOARD_SENT {len(args.text.encode('utf-8'))}")
            finally:
                await sess.close()
            return 0
    if args.cmd == "settings":
        settings = SettingsStore(ts.db)
        if args.action == "set":
            if args.key == "download_dir":
                out(str(settings.set_download_dir(args.value)))
            else:
                settings.set(args.key, args.value)
                out("OK")
        elif args.action == "get":
            if args.key == "download_dir":
                out(str(settings.download_dir()))
            else:
                val = settings.get(args.key)
                if val is None:
                    out("UNSET")
                    return 2
                out(val)
        else:
            all_cfg = settings.all()
            all_cfg.setdefault("download_dir", str(settings.download_dir()))
            for k, v in sorted(all_cfg.items()):
                out(f"{k}={v}")
        return 0
    if args.cmd == "network":
        mon = NetworkMonitor(check_internet_by_default=args.probe_internet)
        snap = await mon.check_now(check_internet=args.probe_internet)
        out(
            f"NETWORK state={snap['network_state']} local_up={snap['local_up']} "
            f"internet_up={snap['internet_up']} ip={snap['primary_ip']} host={snap['hostname']}"
        )
        return 0
    if args.cmd == "activity":
        astore = ActivityStore(ts.db)
        if args.clear:
            n = astore.clear(category=args.category)
            out(f"CLEARED {n}")
            return 0
        flt = {
            "search": args.search or "",
            "category": args.category,
            "since": args.since,
            "until": args.until,
            "sort_by": args.sort,
            "descending": not args.asc,
        }
        if args.export_json:
            astore.export_json(args.export_json, **flt)
            out(f"EXPORTED_JSON {args.export_json}")
            return 0
        if args.export_csv:
            astore.export_csv(args.export_csv, **flt)
            out(f"EXPORTED_CSV {args.export_csv}")
            return 0
        for r in astore.query(limit=args.limit, **flt):
            out(f"{r['ts']} {r['category']} {r['event']} {r['device_name'] or r['device_id'][:12]} {r['detail']}".rstrip())
        return 0
    if args.cmd == "info":
        peer_id = resolve_id(ts, args.device_id)
        if peer_id is None:
            out("UNKNOWN_DEVICE (pair first)")
            return 2
        try:
            payload = build_info_request(args.fields or None)
        except RemoteInfoError as e:
            out(f"INFO_ERROR {e}")
            return 1
        sess = await node.connect(args.host, args.port, ts.pem(peer_id))
        try:
            await sess.send("info_request", payload)
            msg = await sess.recv(10.0)
            if not isinstance(msg, object) or getattr(msg, "type", None) != "info_response":
                out("INFO_ERROR unexpected_response")
                return 1
            body = msg.body
            if body.get("ok"):
                import json

                out(f"INFO_OK {json.dumps(body.get('info', {}), separators=(',', ':'))}")
                return 0
            out(f"INFO_DENIED {body.get('error', 'denied')}")
            return 1
        finally:
            await sess.close()
    if args.cmd == "notify":
        peer_id = resolve_id(ts, args.device_id)
        if peer_id is None:
            out("UNKNOWN_DEVICE (pair first)")
            return 2
        if not ts.has_permission(peer_id, "notifications"):
            out("NOTIFY_DENIED not_permitted")
            return 1
        try:
            payload = build_notify_payload(args.title, args.body, args.urgency)
        except RemoteInfoError as e:
            out(f"NOTIFY_ERROR {e}")
            return 1
        sess = await node.connect(args.host, args.port, ts.pem(peer_id))
        try:
            await sess.send("notify", payload)
            out(f"NOTIFY_SENT {payload['title']}")
        finally:
            await sess.close()
        return 0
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
    s.add_argument("files", nargs="+", help="files and/or folders to send")
    s.add_argument("--max-concurrent", type=int, default=2)
    s.add_argument("--priority", type=int, default=0)
    s.add_argument("--chunk-size", type=int, default=None)
    s.add_argument("--bandwidth-limit", type=int, default=None, help="bytes/sec limit (0 = unlimited)")
    s.add_argument("--max-retries", type=int, default=None)
    s.add_argument("--skip-duplicates", action="store_true")
    s.add_argument("--resumable", action="store_true")
    s.add_argument("--resume", metavar="TRANSFER_ID", help="resume a previously interrupted transfer")
    s = sub.add_parser("transfers")
    s.add_argument("--limit", type=int, default=50)
    s.add_argument("--state")
    s.add_argument("--direction", choices=("send", "receive"))
    s.add_argument("--stats", action="store_true")
    s.add_argument("--clear", action="store_true")
    s = sub.add_parser("clipboard")
    csub = s.add_subparsers(dest="action", required=True)
    cs = csub.add_parser("send")
    cs.add_argument("host")
    cs.add_argument("port", type=int)
    cs.add_argument("device_id")
    cs.add_argument("text")
    ch = csub.add_parser("history")
    ch.add_argument("--limit", type=int, default=20)
    csub.add_parser("clear")
    s = sub.add_parser("settings")
    ssub = s.add_subparsers(dest="action")
    sg = ssub.add_parser("get")
    sg.add_argument("key")
    ss = ssub.add_parser("set")
    ss.add_argument("key")
    ss.add_argument("value")
    s = sub.add_parser("network")
    s.add_argument("--probe-internet", action="store_true")
    s = sub.add_parser("activity")
    s.add_argument("--search", default="")
    s.add_argument("--category", choices=ACTIVITY_CATEGORIES)
    s.add_argument("--since", type=int, default=None)
    s.add_argument("--until", type=int, default=None)
    s.add_argument("--sort", default="ts", choices=("ts", "category", "event", "device_name", "severity"))
    s.add_argument("--asc", action="store_true")
    s.add_argument("--limit", type=int, default=100)
    s.add_argument("--clear", action="store_true")
    s.add_argument("--export-json", default=None)
    s.add_argument("--export-csv", default=None)
    s = sub.add_parser("info")
    s.add_argument("host")
    s.add_argument("port", type=int)
    s.add_argument("device_id")
    s.add_argument("--field", dest="fields", action="append", default=[])
    s = sub.add_parser("notify")
    s.add_argument("host")
    s.add_argument("port", type=int)
    s.add_argument("device_id")
    s.add_argument("title")
    s.add_argument("body")
    s.add_argument("--urgency", default="normal", choices=("low", "normal", "critical"))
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
    s.add_argument("--download-dir", default=None, help="override configured download directory")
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
