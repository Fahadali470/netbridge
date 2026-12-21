"""Background asyncio networking service bridged safely to PySide6 Qt signals."""

from __future__ import annotations

import asyncio
import logging
import socket
import sys
import threading
import uuid
from collections.abc import Sequence
from concurrent.futures import Future as ThreadFuture
from dataclasses import asdict
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Signal

from netbridge.clipboard.sync import ClipboardError, ClipboardSyncManager
from netbridge.core.remote_info import (
    RemoteInfoError,
    build_info_request,
    build_notify_payload,
    process_info_request,
    validate_incoming_notify,
)
from netbridge.db.activity import ActivityStore
from netbridge.db.clipboard import ClipboardStore
from netbridge.db.database import Database
from netbridge.db.devices import DeviceStore
from netbridge.db.settings import SettingsStore
from netbridge.db.transfers import TransferStore
from netbridge.discovery.announce import DISCOVERY_PORT, Announce
from netbridge.discovery.registry import DeviceRegistry
from netbridge.discovery.udp import UdpDiscovery
from netbridge.monitor import NetworkEvent, NetworkMonitor
from netbridge.net.node import APP_VERSION, Node
from netbridge.net.pairing_flow import PairingError, PairingService
from netbridge.net.session import Session
from netbridge.security import identity as idm
from netbridge.transfer.engine import TRANSFER_TYPES, TransferManager, TransferState
from netbridge.transfer.queue import TransferQueue

log = logging.getLogger("netbridge.service")


def detect_local_ip() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return str(s.getsockname()[0])
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


class DesktopService(QObject):
    """Owns the background asyncio loop (Node, Discovery, Pairing, Transfers) and emits Qt signals."""

    service_ready = Signal(int, int)  # tcp_port, udp_port
    service_error = Signal(str)
    devices_changed = Signal()
    discovery_changed = Signal()
    pairing_listener_changed = Signal(bool, int)  # active, port
    pairing_requested = Signal(str, dict, str)  # req_id, peer_info, sas
    pairing_finished = Signal(bool, str)  # ok, message
    incoming_offer = Signal(str, dict)  # req_id, offer_info
    transfer_updated = Signal(dict)  # serialized TransferState snapshot
    clipboard_received = Signal(dict)  # incoming clipboard_push item
    clipboard_changed = Signal()
    network_changed = Signal()
    remote_info_received = Signal(str, dict)  # peer_fp, info_response body
    remote_notification_received = Signal(str, dict)  # peer_fp, notify payload
    activity_changed = Signal()
    notification_event = Signal(str, str, str, str)  # event_key, title, body, urgency

    def __init__(
        self,
        data_dir: Path,
        device_name: str | None = None,
        *,
        enable_network: bool = True,
        enable_mdns: bool = True,
        listen_host: str = "0.0.0.0",
        listen_port: int = 0,
        udp_port: int = DISCOVERY_PORT,
        parent: QObject | None = None,
    ):
        super().__init__(parent)
        self.data_dir = Path(data_dir).expanduser()
        self.device_name = device_name or socket.gethostname()
        self.enable_network = enable_network
        self.enable_mdns = enable_mdns
        self.listen_host = listen_host
        self.listen_port = listen_port
        self.udp_port = udp_port

        self.identity = idm.load_or_create(self.data_dir, self.device_name)
        self.db = Database(self.data_dir / "netbridge.db")
        self.devices = DeviceStore(self.db)
        self.devices.import_legacy_json(self.data_dir / "trust.json")
        self.transfers = TransferStore(self.db)
        self.settings = SettingsStore(self.db)
        self.activity = ActivityStore(self.db)
        self.clipboard_store = ClipboardStore(self.db)
        self.clipboard = ClipboardSyncManager(
            self.identity.device_id,
            store=self.clipboard_store,
            max_bytes=self.settings.clipboard_max_bytes(),
            block_sensitive=self.settings.clipboard_block_sensitive(),
            save_history=self.settings.clipboard_save_history(),
        )

        os_name = "windows" if sys.platform.startswith("win") else ("linux" if sys.platform.startswith("linux") else sys.platform)
        self.node = Node(self.identity, self.device_name, os_name=os_name)
        self.node.on_security_alert = self._on_security_alert
        self.devices.apply_to(self.node)
        self.registry = DeviceRegistry(self.identity.device_id)
        self.registry.listeners.append(self._on_registry_event)
        self.monitor = NetworkMonitor(
            check_internet_by_default=(self.settings.get("monitor_internet_check", "0") == "1"),
        )
        self.monitor.listeners.append(self._on_monitor_event)
        self._monitor_task: asyncio.Task[None] | None = None

        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._started = threading.Event()
        self._stop_event: asyncio.Event | None = None

        self._udp: UdpDiscovery | None = None
        self._mdns: Any = None
        self._pairing_svc: PairingService | None = None
        self.tcp_port = 0
        self.active_udp_port = 0
        self.pairing_port = 0

        self._lock = threading.RLock()
        self._sessions: dict[str, Session] = {}
        self._managers: dict[str, TransferManager] = {}
        self._queues: dict[str, TransferQueue] = {}
        self._active_transfers: dict[str, dict[str, Any]] = {}
        self._pending_prompts: dict[str, tuple[asyncio.AbstractEventLoop, asyncio.Future[bool]]] = {}
        self._pending_info: dict[str, tuple[asyncio.AbstractEventLoop, asyncio.Future[dict[str, Any]]]] = {}

    # ---- lifecycle ---------------------------------------------------------
    def start(self) -> None:
        if self._thread is not None:
            return
        self._started.clear()
        self._thread = threading.Thread(target=self._run_thread, name="netbridge-net", daemon=True)
        self._thread.start()
        self._started.wait(timeout=5.0)

    def stop(self) -> None:
        with self._lock:
            for req_id, (loop, fut) in list(self._pending_prompts.items()):
                if not fut.done():
                    loop.call_soon_threadsafe(fut.set_result, False)
                self._pending_prompts.pop(req_id, None)
        if self._loop and self._stop_event:
            self._loop.call_soon_threadsafe(self._stop_event.set)
        if self._thread is not None:
            self._thread.join(timeout=5.0)
            self._thread = None
        self.db.close()

    def _run_thread(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        self._stop_event = asyncio.Event()
        try:
            loop.run_until_complete(self._async_main())
        except Exception as e:
            log.exception("background service error: %s", e)
            self.service_error.emit(str(e))
        finally:
            self._started.set()
            loop.close()

    async def _async_main(self) -> None:
        assert self._stop_event is not None
        if self.enable_network:
            self.node.on_session = self._on_session
            self.tcp_port = await self.node.start(self.listen_host, self.listen_port)
            ann = Announce(
                self.identity.device_id,
                self.device_name,
                self.node.os_name,
                self.node.device_type,
                APP_VERSION,
                self.tcp_port,
                socket.gethostname()[:64],
            )
            self._udp = UdpDiscovery(self.registry, ann, listen_port=self.udp_port)
            try:
                self.active_udp_port = await self._udp.start()
            except OSError:
                # Port already in use by another instance on this host; fall back to ephemeral port
                self._udp = UdpDiscovery(self.registry, ann, listen_port=0)
                self.active_udp_port = await self._udp.start()
            if self.enable_mdns:
                try:
                    from netbridge.discovery.mdns import MdnsDiscovery

                    self._mdns = MdnsDiscovery(self.registry, ann, advertise_ip=detect_local_ip())
                    await self._mdns.start()
                except Exception as e:
                    log.warning("mDNS disabled: %s", e)
                    self._mdns = None
        self._started.set()
        self.service_ready.emit(self.tcp_port, self.active_udp_port)
        self._monitor_task = asyncio.create_task(self._monitor_loop())
        await self._stop_event.wait()
        await self._shutdown()

    async def _shutdown(self) -> None:
        if self._monitor_task is not None:
            self._monitor_task.cancel()
            await asyncio.gather(self._monitor_task, return_exceptions=True)
            self._monitor_task = None
        if self._pairing_svc is not None:
            await self._pairing_svc.stop()
            self._pairing_svc = None
        with self._lock:
            sessions = list(self._sessions.values())
        for sess in sessions:
            await sess.close()
        if self._udp is not None:
            await self._udp.stop()
        if self._mdns is not None:
            await self._mdns.stop()
        if self.enable_network:
            await self.node.stop()

    def _submit(self, coro) -> ThreadFuture[Any] | None:
        if self._loop is None or not self._loop.is_running():
            coro.close()
            return None
        return asyncio.run_coroutine_threadsafe(coro, self._loop)

    # ---- prompt resolution -------------------------------------------------
    def resolve_prompt(self, req_id: str, accepted: bool) -> None:
        with self._lock:
            entry = self._pending_prompts.pop(req_id, None)
        if entry is not None:
            loop, fut = entry
            if not fut.done():
                loop.call_soon_threadsafe(fut.set_result, bool(accepted))

    async def _ask_user_pairing(self, info: dict, sas: str) -> bool:
        loop = asyncio.get_running_loop()
        req_id = str(uuid.uuid4())
        fut: asyncio.Future[bool] = loop.create_future()
        with self._lock:
            self._pending_prompts[req_id] = (loop, fut)
        self.notification_event.emit(
            "pairing_request",
            "NetBridge Pairing Request",
            f"{info.get('name', 'Device')} wants to pair ({sas})",
            "normal",
        )
        self.pairing_requested.emit(req_id, dict(info), sas)
        try:
            return await asyncio.wait_for(fut, 120.0)
        except TimeoutError:
            with self._lock:
                self._pending_prompts.pop(req_id, None)
            return False

    async def _ask_user_offer(self, info: dict) -> bool:
        if self.settings.get("auto_accept_files") == "1":
            return True
        loop = asyncio.get_running_loop()
        req_id = str(uuid.uuid4())
        fut: asyncio.Future[bool] = loop.create_future()
        with self._lock:
            self._pending_prompts[req_id] = (loop, fut)
        self.incoming_offer.emit(req_id, dict(info))
        try:
            return await asyncio.wait_for(fut, 120.0)
        except TimeoutError:
            with self._lock:
                self._pending_prompts.pop(req_id, None)
            return False

    # ---- discovery & session callbacks ------------------------------------
    def _log_activity(
        self,
        category: str,
        event: str,
        *,
        device_id: str = "",
        device_name: str = "",
        ip: str = "",
        detail: str = "",
        severity: str = "info",
    ) -> None:
        name = device_name
        if not name and device_id:
            dev = self.devices.get(device_id)
            name = dev["display_name"] if dev else device_id[:12]
        self.activity.log(
            category,
            event,
            device_id=device_id,
            device_name=name,
            ip=ip,
            detail=detail,
            severity=severity,
        )
        self.activity_changed.emit()

    def _on_security_alert(self, kind: str, detail: str) -> None:
        self._log_activity("security", kind, detail=detail, severity="warning")
        self.notification_event.emit("security_alert", "NetBridge Security Alert", f"{kind}: {detail}", "critical")

    def _on_monitor_event(self, ev: NetworkEvent) -> None:
        self._log_activity("network", ev.event, device_id=ev.device_id, detail=ev.detail)
        if ev.event == "peer_reconnected":
            self.notification_event.emit(
                "device_reconnected", "Device Reconnected", f"Peer {ev.device_id[:12]} reconnected", "low"
            )
        elif ev.event == "peer_disconnected":
            self.notification_event.emit(
                "device_disconnected",
                "Device Disconnected",
                f"Peer {ev.device_id[:12]} disconnected ({ev.detail})",
                "low",
            )
        elif ev.event == "ip_changed":
            self.notification_event.emit("new_device", "Local Network Changed", f"IP updated: {ev.detail}", "low")
        self.network_changed.emit()

    async def _monitor_loop(self) -> None:
        while self._stop_event is not None and not self._stop_event.is_set():
            try:
                if not self.monitor.paused:
                    targets = self._peer_probe_targets() if self.enable_network else None
                    await self.monitor.check_now(peer_targets=targets)
                    with self._lock:
                        sessions = list(self._sessions.values())
                    for sess in sessions:
                        try:
                            await sess.send_ping()
                        except Exception:
                            pass
            except asyncio.CancelledError:
                return
            except Exception as e:
                log.debug("monitor loop error: %s", e)
            await asyncio.sleep(5.0)

    def _peer_probe_targets(self) -> dict[str, tuple[str, int]]:
        targets: dict[str, tuple[str, int]] = {}
        disc = self.discovered_devices()
        for fp, d in self.devices.list().items():
            if d["blocked"]:
                continue
            if fp in disc:
                targets[fp] = (str(disc[fp]["ip"]), int(disc[fp]["port"]))
            elif d.get("last_ip") and d.get("last_port"):
                targets[fp] = (str(d["last_ip"]), int(d["last_port"]))
        return targets

    def _on_registry_event(self, kind: str, dev) -> None:
        self.monitor.on_discovery_event(kind, dev.device_id, dev.ip, dev.port)
        if kind in ("found", "updated", "back") and dev.device_id in self.devices.list():
            self.devices.touch(dev.device_id, dev.ip, dev.port)
        if kind == "found":
            self.notification_event.emit("new_device", "Device Discovered", f"{dev.name} ({dev.ip})", "low")
        self.discovery_changed.emit()

    async def _on_session(self, sess: Session) -> None:
        fp = sess.peer_fp
        peername = sess.writer.get_extra_info("peername")
        peer_ip = peername[0] if peername else ""
        peer_port = int(peername[1]) if peername and len(peername) > 1 else 0
        self.devices.record_event(fp, "connected", ip=peer_ip or None)
        self.devices.touch(fp, peer_ip or None)
        self._log_activity("connection", "connected", device_id=fp, ip=peer_ip)
        self.monitor.on_peer_connected(fp, peer_ip, peer_port)
        self.devices_changed.emit()

        mgr = self._attach_session(sess)
        try:
            reason = await sess.run(lambda s, m: self._on_msg(mgr, s, m), mgr.on_data, heartbeat=5.0)
        finally:
            self._detach_session(fp, mgr)
        self.monitor.on_peer_disconnected(fp, reason)
        self.devices.record_event(fp, "disconnected", ip=peer_ip or None, detail=reason)
        self._log_activity("connection", "disconnected", device_id=fp, ip=peer_ip, detail=reason)
        self.devices_changed.emit()

    def _attach_session(self, sess: Session) -> TransferManager:
        fp = sess.peer_fp
        sess.on_rtt = lambda _s, rtt: (self.monitor.on_peer_rtt(fp, rtt), self.network_changed.emit())
        dl_dir = self.settings.download_dir()
        mgr = TransferManager(
            sess,
            dl_dir,
            self._ask_user_offer,
            allowed=lambda: self.devices.has_permission(fp, "files"),
            chunk_size=self.settings.chunk_size(),
            on_update=self._on_transfer_state,
            store=self.transfers,
            bandwidth_limit_bps=self.settings.bandwidth_limit_bps(),
            skip_duplicates=self.settings.skip_duplicates(),
        )
        queue = TransferQueue(mgr, max_concurrent=2, max_retries=self.settings.max_retries())
        with self._lock:
            self._sessions[fp] = sess
            self._managers[fp] = mgr
            self._queues[fp] = queue
        return mgr

    def _detach_session(self, fp: str, mgr: TransferManager) -> None:
        mgr.abort_all()
        with self._lock:
            if self._managers.get(fp) is mgr:
                self._managers.pop(fp, None)
                self._sessions.pop(fp, None)
                self._queues.pop(fp, None)

    async def _on_msg(self, mgr: TransferManager, sess: Session, msg) -> None:
        if msg.type in TRANSFER_TYPES:
            await mgr.on_message(sess, msg)
        elif msg.type == "clipboard_push":
            self._handle_clipboard_push(sess.peer_fp, msg.body)
        elif msg.type == "info_request":
            await self._handle_info_request(sess, msg.body)
        elif msg.type == "info_response":
            self._handle_info_response(sess.peer_fp, msg.body)
        elif msg.type == "notify":
            self._handle_notify(sess.peer_fp, msg.body)

    async def _handle_info_request(self, sess: Session, body: dict[str, Any]) -> None:
        fp = sess.peer_fp
        allowed = self.devices.has_permission(fp, "info")
        resp = process_info_request(
            body,
            allowed=allowed,
            sharing_prefs=self.settings.info_sharing_prefs(),
            device_name=self.device_name,
            storage_dir=self.settings.download_dir(),
            network_snapshot=self.monitor.snapshot(),
        )
        if resp.get("ok"):
            self.devices.record_event(fp, "info_shared", detail=",".join(resp["info"].keys()))
        else:
            self.devices.record_event(fp, "info_denied", detail=str(resp.get("error", "")))
        self.devices_changed.emit()
        await sess.send("info_response", resp)

    def _handle_info_response(self, peer_fp: str, body: dict[str, Any]) -> None:
        req_id = str(body.get("request_id", ""))
        with self._lock:
            entry = self._pending_info.pop(req_id, None)
        if entry is not None:
            loop, fut = entry
            if not fut.done():
                loop.call_soon_threadsafe(fut.set_result, dict(body))
        self.remote_info_received.emit(peer_fp, dict(body))

    def _handle_notify(self, peer_fp: str, body: dict[str, Any]) -> None:
        allowed = self.devices.has_permission(peer_fp, "notifications") and self.settings.allow_remote_notify()
        item = validate_incoming_notify(body, allowed=allowed)
        if item is None:
            if not allowed:
                self.devices.record_event(peer_fp, "notify_denied", detail="permission off")
                self.devices_changed.emit()
            return
        dev = self.devices.get(peer_fp)
        sender_name = dev["display_name"] if dev else peer_fp[:12]
        self.devices.record_event(peer_fp, "notify_received", detail=item["title"])
        self.notification_event.emit("remote_alert", f"{sender_name}: {item['title']}", item["body"], item["urgency"])
        self.remote_notification_received.emit(peer_fp, item)
        self.devices_changed.emit()

    def _handle_clipboard_push(self, peer_fp: str, body: dict[str, Any]) -> None:
        allowed = self.devices.has_permission(peer_fp, "clipboard")
        item = self.clipboard.handle_incoming(peer_fp, body, allowed=allowed)
        if item is None:
            if not allowed:
                self.devices.record_event(peer_fp, "clipboard_denied", detail="permission off")
                self._log_activity("clipboard", "clipboard_denied", device_id=peer_fp, detail="permission off", severity="warning")
                self.devices_changed.emit()
            return
        self.devices.record_event(peer_fp, "clipboard_received", detail=f"{item['size_bytes']} B")
        self._log_activity("clipboard", "clipboard_received", device_id=peer_fp, detail=f"{item['size_bytes']} B")
        self.notification_event.emit("clipboard_synced", "Clipboard Synchronized", f"Received {item['size_bytes']} B from peer", "low")
        self.clipboard_received.emit(item)
        self.clipboard_changed.emit()
        self.devices_changed.emit()

    def _on_transfer_state(self, st: TransferState) -> None:
        snap = {
            "transfer_id": st.transfer_id,
            "name": st.name,
            "rel_path": st.rel_path,
            "size": st.size,
            "size_human": st.size_human,
            "file_type": st.file_type,
            "mime_type": st.mime_type,
            "direction": st.direction,
            "peer_id": st.peer_id,
            "state": st.state,
            "bytes_done": st.bytes_done,
            "speed": st.speed,
            "eta": st.eta,
            "error": st.error,
            "path": st.path,
            "resumable": st.resumable,
        }
        with self._lock:
            self._active_transfers[st.transfer_id] = snap
            active_for_peer = sum(
                1
                for t in self._active_transfers.values()
                if t["peer_id"] == st.peer_id and t["state"] in ("queued", "pending", "active", "paused")
            )
        delta = st.size if st.state == "done" else 0
        self.monitor.on_transfer_activity(st.peer_id, active_for_peer, bytes_delta=delta)
        self.transfer_updated.emit(snap)
        if st.state == "done":
            ev_name = f"file_{'sent' if st.direction == 'send' else 'received'}_done"
            self.devices.record_event(st.peer_id, ev_name, detail=st.rel_path or st.name)
            self._log_activity("transfer", ev_name, device_id=st.peer_id, detail=st.rel_path or st.name)
            self.notification_event.emit(
                "transfer_done", "Transfer Completed", f"{st.rel_path or st.name} ({st.size_human})", "normal"
            )
            self.devices_changed.emit()
        elif st.state in ("failed", "rejected"):
            self._log_activity(
                "transfer",
                f"file_{st.direction}_{st.state}",
                device_id=st.peer_id,
                detail=f"{st.rel_path or st.name}: {st.error or st.state}",
                severity="error" if st.state == "failed" else "warning",
            )
            self.notification_event.emit(
                "transfer_failed",
                "Transfer Failed",
                f"{st.rel_path or st.name}: {st.error or st.state}",
                "normal",
            )

    # ---- pairing actions ---------------------------------------------------
    def _make_pairing(self) -> PairingService:
        def on_paired(info: dict, pem: bytes) -> None:
            fp = self.devices.add(info, pem)
            self.node.trust(pem)
            self._log_activity("pairing", "paired", device_id=fp, device_name=info.get("name", ""))
            self.devices_changed.emit()
            self.pairing_finished.emit(True, f"Paired with {info.get('name', 'device')}")
            self.notification_event.emit("pairing_request", "Device Paired", f"Paired with {info.get('name', 'device')}", "normal")

        return PairingService(self.node, self._ask_user_pairing, on_paired)

    def start_pairing_listener(self, host: str = "0.0.0.0", port: int = 0) -> None:
        async def _go() -> None:
            if self._pairing_svc is not None:
                await self._pairing_svc.stop()
            self._pairing_svc = self._make_pairing()
            p = await self._pairing_svc.start(host, port)
            self.pairing_port = p
            self.pairing_listener_changed.emit(True, p)

        self._submit(_go())

    def stop_pairing_listener(self) -> None:
        async def _go() -> None:
            if self._pairing_svc is not None:
                await self._pairing_svc.stop()
                self._pairing_svc = None
            self.pairing_port = 0
            self.pairing_listener_changed.emit(False, 0)

        self._submit(_go())

    def pair_with(self, host: str, port: int) -> None:
        async def _go() -> None:
            svc = self._make_pairing()
            try:
                await svc.pair_with(host, port)
            except PairingError as e:
                self.pairing_finished.emit(False, str(e))

        self._submit(_go())

    # ---- device & transfer actions ----------------------------------------
    def refresh_discovery(self) -> None:
        if self._loop and self._udp is not None:
            self._loop.call_soon_threadsafe(self._udp.refresh)
        self.discovery_changed.emit()

    def _resolve_endpoint(self, fp: str, host: str | None = None, port: int | None = None) -> tuple[str, int]:
        if host and port:
            return host, port
        disc = self.registry.get(fp)
        if disc is not None and disc.ip and disc.port:
            return disc.ip, disc.port
        dev = self.devices.get(fp)
        if dev and dev.get("last_ip") and dev.get("last_port"):
            return str(dev["last_ip"]), int(dev["last_port"])
        raise ConnectionError("No reachable IP:port known for this device")

    async def _ensure_session(self, fp: str, host: str | None = None, port: int | None = None) -> TransferQueue:
        with self._lock:
            q = self._queues.get(fp)
        if q is not None:
            return q
        ip, p = self._resolve_endpoint(fp, host, port)
        pem = self.devices.pem(fp)
        sess = await self.node.connect(ip, p, pem)
        mgr = self._attach_session(sess)

        async def runner() -> None:
            try:
                reason = await sess.run(lambda s, m: self._on_msg(mgr, s, m), mgr.on_data, heartbeat=5.0)
            finally:
                self._detach_session(fp, mgr)
            self.monitor.on_peer_disconnected(fp, reason)
            self.devices.record_event(fp, "disconnected", ip=ip, detail=reason)
            self._log_activity("connection", "disconnected", device_id=fp, ip=ip, detail=reason)
            self.devices_changed.emit()

        asyncio.create_task(runner())
        self.monitor.on_peer_connected(fp, ip, p)
        self.devices.record_event(fp, "connected", ip=ip)
        self._log_activity("connection", "connected", device_id=fp, ip=ip)
        self.devices.touch(fp, ip, p)
        self.devices_changed.emit()
        with self._lock:
            return self._queues[fp]

    def send_paths(
        self,
        fp: str,
        paths: Sequence[str | Path],
        host: str | None = None,
        port: int | None = None,
        *,
        priority: int = 0,
    ) -> None:
        path_list = [Path(p) for p in paths]

        async def _go() -> None:
            try:
                q = await self._ensure_session(fp, host, port)
                q.enqueue_many(
                    path_list,
                    priority=priority,
                    resumable=True,
                    max_retries=self.settings.max_retries(),
                    skip_duplicates=self.settings.skip_duplicates(),
                )
                await q.wait_all(return_exceptions=True)
            except Exception as e:
                self.service_error.emit(f"Send failed: {e}")

        self._submit(_go())

    def apply_transfer_settings(self) -> None:
        """Apply updated chunk size, bandwidth limit, and duplicate settings to active managers/queues."""
        cs = self.settings.chunk_size()
        bw = self.settings.bandwidth_limit_bps()
        sd = self.settings.skip_duplicates()
        mr = self.settings.max_retries()
        with self._lock:
            mgrs = list(self._managers.values())
            queues = list(self._queues.values())
        for m in mgrs:
            m.set_chunk_size(cs)
            m.set_bandwidth_limit(bw)
            m.skip_duplicates = sd
        for q in queues:
            q.max_retries = mr

    def apply_clipboard_settings(self) -> None:
        self.clipboard.max_bytes = self.settings.clipboard_max_bytes()
        self.clipboard.block_sensitive = self.settings.clipboard_block_sensitive()
        self.clipboard.save_history = self.settings.clipboard_save_history()

    def send_clipboard(
        self,
        text: str,
        *,
        target_fp: str | None = None,
        sensitive_hint: bool = False,
        manual: bool = True,
        host: str | None = None,
        port: int | None = None,
    ) -> int:
        if target_fp is not None:
            if not self.devices.has_permission(target_fp, "clipboard"):
                if manual:
                    raise ClipboardError("clipboard permission is disabled for this device")
                return 0
            targets = [target_fp]
        else:
            targets = [
                fp
                for fp, d in self.devices.list().items()
                if not d["blocked"] and self.devices.has_permission(fp, "clipboard")
            ]
        if not targets:
            if manual:
                raise ClipboardError("no paired device has clipboard permission enabled")
            return 0
        payload = self.clipboard.prepare_outgoing(text, sensitive_hint=sensitive_hint, manual=manual)
        if payload is None:
            return 0
        self.clipboard_changed.emit()

        async def _go() -> None:
            for fp in targets:
                try:
                    with self._lock:
                        sess = self._sessions.get(fp)
                    if sess is None:
                        if not manual:
                            continue
                        await self._ensure_session(fp, host, port)
                        with self._lock:
                            sess = self._sessions.get(fp)
                    if sess is not None:
                        await sess.send("clipboard_push", payload)
                        size_b = len(text.encode("utf-8"))
                        self.devices.record_event(fp, "clipboard_sent", detail=f"{size_b} B")
                        self._log_activity("clipboard", "clipboard_sent", device_id=fp, detail=f"{size_b} B")
                except Exception as e:
                    if manual:
                        self.service_error.emit(f"Clipboard send failed: {e}")
            self.devices_changed.emit()

        self._submit(_go())
        return len(targets)

    def on_local_clipboard_changed(self, text: str, sensitive_hint: bool = False) -> None:
        if not self.settings.clipboard_auto_sync():
            return
        self.send_clipboard(text, sensitive_hint=sensitive_hint, manual=False)

    def request_device_info(
        self,
        fp: str,
        fields: list[str] | tuple[str, ...] | None = None,
        *,
        host: str | None = None,
        port: int | None = None,
        timeout: float = 10.0,
    ) -> ThreadFuture[dict[str, Any]] | None:
        payload = build_info_request(fields)
        req_id = payload["request_id"]

        async def _go() -> dict[str, Any]:
            loop = asyncio.get_running_loop()
            fut: asyncio.Future[dict[str, Any]] = loop.create_future()
            with self._lock:
                self._pending_info[req_id] = (loop, fut)
            try:
                await self._ensure_session(fp, host, port)
                with self._lock:
                    sess = self._sessions.get(fp)
                if sess is None:
                    raise ConnectionError("session unavailable")
                await sess.send("info_request", payload)
                resp = await asyncio.wait_for(fut, timeout)
                self.devices.record_event(fp, "info_requested", detail="ok" if resp.get("ok") else str(resp.get("error", "")))
                self.devices_changed.emit()
                return resp
            except Exception as e:
                self.remote_info_received.emit(fp, {"request_id": req_id, "ok": False, "error": str(e)})
                raise
            finally:
                with self._lock:
                    self._pending_info.pop(req_id, None)

        return self._submit(_go())

    def send_peer_notification(
        self,
        fp: str,
        title: str,
        body: str,
        *,
        urgency: str = "normal",
        host: str | None = None,
        port: int | None = None,
    ) -> ThreadFuture[None] | None:
        if not self.devices.has_permission(fp, "notifications"):
            raise RemoteInfoError("notifications permission is disabled for this device")
        payload = build_notify_payload(title, body, urgency)

        async def _go() -> None:
            try:
                await self._ensure_session(fp, host, port)
                with self._lock:
                    sess = self._sessions.get(fp)
                if sess is not None:
                    await sess.send("notify", payload)
                    self.devices.record_event(fp, "notify_sent", detail=payload["title"])
                    self.devices_changed.emit()
            except Exception as e:
                self.service_error.emit(f"Send notification failed: {e}")

        return self._submit(_go())

    def pause_transfer(self, tid: str) -> None:
        with self._lock:
            queues = list(self._queues.values())
            mgrs = list(self._managers.values())
        for q in queues:
            if q.pause(tid):
                return
        for m in mgrs:
            if m.pause(tid):
                return

    def resume_transfer(self, tid: str) -> None:
        with self._lock:
            queues = list(self._queues.values())
            mgrs = list(self._managers.values())
        for q in queues:
            if q.resume(tid):
                return
        for m in mgrs:
            if m.resume(tid):
                return

    def cancel_transfer(self, tid: str) -> None:
        async def _go() -> None:
            with self._lock:
                queues = list(self._queues.values())
                mgrs = list(self._managers.values())
            for q in queues:
                if await q.cancel(tid):
                    return
            for m in mgrs:
                if await m.cancel(tid):
                    return

        self._submit(_go())

    def rename_device(self, fp: str, alias: str | None) -> None:
        self.devices.rename(fp, alias)
        self.devices_changed.emit()

    def set_blocked(self, fp: str, blocked: bool) -> None:
        self.devices.set_blocked(fp, blocked)
        if blocked:
            self.node.block(fp)
            with self._lock:
                sess = self._sessions.get(fp)
            if sess is not None:
                self._submit(sess.close())
        else:
            pem = self.devices.pem(fp)
            self.node.trust(pem)
        self._log_activity("permission", "blocked" if blocked else "unblocked", device_id=fp, severity="warning" if blocked else "info")
        self.devices_changed.emit()

    def set_favorite(self, fp: str, favorite: bool) -> None:
        self.devices.set_favorite(fp, favorite)
        self.devices_changed.emit()

    def set_device_tags(self, fp: str, tags: list[str]) -> None:
        self.devices.set_tags(fp, tags)
        self.devices_changed.emit()

    def create_device_group(self, name: str) -> int:
        group_id = self.devices.create_group(name)
        self.devices_changed.emit()
        return group_id

    def add_device_to_group(self, group_id: int, fp: str) -> None:
        self.devices.add_to_group(group_id, fp)
        self.devices_changed.emit()

    def remove_device(self, fp: str) -> bool:
        dev = self.devices.get(fp)
        name = dev["display_name"] if dev else fp[:12]
        ok = self.devices.remove(fp)
        self.node.block(fp)
        with self._lock:
            sess = self._sessions.get(fp)
        if sess is not None:
            self._submit(sess.close())
        if ok:
            self._log_activity("pairing", "removed", device_id=fp, device_name=name)
        self.devices_changed.emit()
        return ok

    def set_permission(self, fp: str, perm: str, allowed: bool) -> None:
        self.devices.set_permission(fp, perm, allowed)
        self._log_activity("permission", "permission_changed", device_id=fp, detail=f"{perm}={'on' if allowed else 'off'}")
        self.devices_changed.emit()

    # ---- read helpers for UI ----------------------------------------------
    def paired_devices(self) -> dict[str, dict]:
        return self.devices.list()

    def discovered_devices(self) -> dict[str, dict]:
        return {d.device_id: asdict(d) for d in self.registry.devices()}

    def online_device_ids(self) -> set[str]:
        with self._lock:
            connected = set(self._sessions.keys())
        discovered = {d.device_id for d in self.registry.devices() if d.online}
        return connected | discovered

    def active_transfers(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._active_transfers.values())

    def activity_feed(
        self,
        *,
        search: str = "",
        category: str | None = None,
        device_id: str | None = None,
        since: int | None = None,
        until: int | None = None,
        sort_by: str = "ts",
        descending: bool = True,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        rows = self.activity.query(
            search=search,
            category=category,
            device_id=device_id,
            since=since,
            until=until,
            sort_by=sort_by,
            descending=descending,
            limit=limit,
        )
        if rows or search or category or device_id or since is not None or until is not None:
            return rows
        # Fallback to legacy connection_history rows if activity_log is empty on an upgraded DB
        legacy = self.db.query(
            """SELECT c.ts, 'connection' AS category, c.device_id,
                      COALESCE(d.alias, d.name, SUBSTR(c.device_id, 1, 12)) AS device_name,
                      c.event, c.ip, c.detail, 'info' AS severity
               FROM connection_history c
               LEFT JOIN devices d ON d.device_id = c.device_id
               ORDER BY c.id DESC LIMIT ?""",
            (max(1, min(limit, 500)),),
        )
        return [dict(r) for r in legacy]

    def run_network_check(self, *, check_internet: bool | None = None) -> None:
        async def _go() -> None:
            targets = self._peer_probe_targets() if self.enable_network else None
            await self.monitor.check_now(check_internet=check_internet, peer_targets=targets)
            with self._lock:
                sessions = list(self._sessions.values())
            for sess in sessions:
                try:
                    await sess.send_ping()
                except Exception:
                    pass
            self.network_changed.emit()

        self._submit(_go())

    def set_monitoring_paused(self, paused: bool) -> None:
        if paused:
            self.monitor.pause()
        else:
            self.monitor.resume()
        self.network_changed.emit()

    def set_internet_check_enabled(self, enabled: bool) -> None:
        self.settings.set("monitor_internet_check", "1" if enabled else "0")
        self.monitor.check_internet_by_default = enabled
        self.network_changed.emit()

    def local_network_info(self) -> dict[str, Any]:
        snap = self.monitor.snapshot()
        return {
            "hostname": snap["hostname"],
            "ip": snap["primary_ip"],
            "addresses": snap["addresses"],
            "local_up": snap["local_up"],
            "internet_up": snap["internet_up"],
            "network_state": snap["network_state"],
            "monitoring_paused": snap["paused"],
            "tcp_port": self.tcp_port,
            "udp_port": self.active_udp_port,
            "mdns_active": self._mdns is not None,
            "pairing_port": self.pairing_port,
        }
