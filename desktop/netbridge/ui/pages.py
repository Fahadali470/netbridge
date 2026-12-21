"""The 8 main navigation sections of the NetBridge desktop UI."""

from __future__ import annotations

import time
import math
import sys
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGraphicsScene,
    QGraphicsView,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from netbridge.clipboard.monitor import detect_clipboard_environment
from netbridge.clipboard.sync import ClipboardError
from netbridge.core.paths import default_config_dir
from netbridge.core.remote_info import RemoteInfoError
from netbridge.core.service import DesktopService
from netbridge.db.activity import ACTIVITY_CATEGORIES
from netbridge.net.protocol import PROTOCOL_VERSION
from netbridge.platform.autostart import is_autostart_enabled, set_autostart_enabled
from netbridge.platform.firewall import windows_firewall_guidance
from netbridge.platform.notifications import NOTIFICATION_EVENTS
from netbridge.transfer.metadata import format_size
from netbridge.ui.dialogs import PermissionEditor

TAGLINE = "Your Devices. Your Network. Your Data. No Cloud Required."


def _fmt_ts(ts: float | int | None) -> str:
    if not ts:
        return "Never"
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(float(ts)))


def _mono_to_epoch(mono_ts: float | None) -> float | None:
    if not mono_ts:
        return None
    return time.time() - max(0.0, time.monotonic() - float(mono_ts))


class DashboardPage(QWidget):
    navigate_to = Signal(int)
    pair_requested = Signal()

    def __init__(self, service: DesktopService, info: Any, parent: QWidget | None = None):
        super().__init__(parent)
        self.service = service
        self.info = info
        self.values: dict[str, QLabel] = {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(18)

        header = QHBoxLayout()
        title_box = QVBoxLayout()
        t = QLabel("Dashboard")
        t.setObjectName("pageTitle")
        sub = QLabel(TAGLINE)
        sub.setObjectName("tagline")
        title_box.addWidget(t)
        title_box.addWidget(sub)
        header.addLayout(title_box)
        header.addStretch(1)

        pair_btn = QPushButton("Pair Device")
        pair_btn.setObjectName("primaryBtn")
        pair_btn.clicked.connect(self.pair_requested.emit)
        send_btn = QPushButton("Send Files")
        send_btn.clicked.connect(lambda: self.navigate_to.emit(2))
        refresh_btn = QPushButton("Refresh")
        refresh_btn.clicked.connect(self.service.refresh_discovery)
        header.addWidget(pair_btn)
        header.addWidget(send_btn)
        header.addWidget(refresh_btn)
        layout.addLayout(header)

        # Metrics grid
        metrics = QGridLayout()
        metrics.setSpacing(12)
        for col, (label, initial) in enumerate(
            [
                ("Paired devices", str(info.paired_devices)),
                ("Online devices", "0"),
                ("Active transfers", "0"),
                ("Network status", "Starting…"),
            ]
        ):
            card = QFrame()
            card.setObjectName("card")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(16, 14, 16, 14)
            k = QLabel(label)
            k.setObjectName("muted")
            v = QLabel(initial)
            v.setObjectName("metricValue")
            cl.addWidget(k)
            cl.addWidget(v)
            metrics.addWidget(card, 0, col)
            self.values[label] = v
        layout.addLayout(metrics)

        # This device summary card (keeps Device ID tooltip for smoke tests)
        id_card = QFrame()
        id_card.setObjectName("card")
        id_grid = QGridLayout(id_card)
        id_grid.setContentsMargins(16, 12, 16, 12)
        id_grid.addWidget(QLabel("This device:"), 0, 0)
        dev_val = QLabel(info.device_name)
        id_grid.addWidget(dev_val, 0, 1)
        id_grid.addWidget(QLabel("Device ID:"), 0, 2)
        id_val = QLabel(info.device_id[:16] + "…")
        id_val.setToolTip(info.device_id)
        id_val.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        id_grid.addWidget(id_val, 0, 3)
        id_grid.setColumnStretch(4, 1)
        self.values["Device ID"] = id_val
        layout.addWidget(id_card)

        # Bottom split: Favorites + Recent activity
        bottom = QHBoxLayout()
        bottom.setSpacing(14)

        fav_card = QFrame()
        fav_card.setObjectName("card")
        fl = QVBoxLayout(fav_card)
        fl.addWidget(QLabel("Favorite Devices"))
        self.favorites_list = QListWidget()
        fl.addWidget(self.favorites_list)
        bottom.addWidget(fav_card, 1)

        act_card = QFrame()
        act_card.setObjectName("card")
        al = QVBoxLayout(act_card)
        al.addWidget(QLabel("Recent Activity"))
        self.recent_list = QListWidget()
        al.addWidget(self.recent_list)
        bottom.addWidget(act_card, 2)

        layout.addLayout(bottom, 1)
        self.refresh()

    def refresh(self) -> None:
        paired = self.service.paired_devices()
        online = self.service.online_device_ids()
        active_xfers = [t for t in self.service.active_transfers() if t["state"] in ("queued", "pending", "active", "paused")]
        net = self.service.local_network_info()

        self.values["Paired devices"].setText(str(len(paired)))
        self.values["Online devices"].setText(str(sum(1 for fp in paired if fp in online)))
        self.values["Active transfers"].setText(str(len(active_xfers)))
        state = str(net.get("network_state") or "unknown").replace("_", " ").title()
        listener = f" · TCP :{net['tcp_port']}" if net["tcp_port"] else " · service stopped" if self.service.enable_network else " · networking disabled"
        self.values["Network status"].setText(state + listener)

        self.favorites_list.clear()
        favs = [d for d in paired.values() if d["favorite"]]
        if not favs:
            self.favorites_list.addItem("No favorite devices yet")
        else:
            for d in favs:
                status = "Online" if d["device_id"] in online else "Offline"
                self.favorites_list.addItem(f"★ {d['display_name']} ({status})")

        self.recent_list.clear()
        feed = self.service.activity_feed(limit=12)
        if not feed:
            self.recent_list.addItem("No recent activity recorded")
        else:
            for ev in feed:
                detail = f" — {ev['detail']}" if ev.get("detail") else ""
                self.recent_list.addItem(f"[{_fmt_ts(ev['ts'])}] {ev['device_name']}: {ev['event']}{detail}")


class DevicesPage(QWidget):
    pair_requested = Signal(str)
    send_to_device = Signal(str)

    def __init__(self, service: DesktopService, parent: QWidget | None = None):
        super().__init__(parent)
        self.service = service
        self._selected_fp: str | None = None
        self._selected_kind: str = ""  # "paired" | "discovered"

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(14)

        top = QHBoxLayout()
        t = QLabel("Devices")
        t.setObjectName("pageTitle")
        top.addWidget(t)
        top.addStretch(1)
        self.refresh_btn = QPushButton("Scan Network")
        self.refresh_btn.clicked.connect(self.service.refresh_discovery)
        self.pair_btn = QPushButton("Pair New Device")
        self.pair_btn.setObjectName("primaryBtn")
        self.pair_btn.clicked.connect(lambda: self.pair_requested.emit(""))
        top.addWidget(self.refresh_btn)
        top.addWidget(self.pair_btn)
        layout.addLayout(top)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        # Left list
        left = QFrame()
        left.setObjectName("card")
        ll = QVBoxLayout(left)
        ll.addWidget(QLabel("Paired & Discovered Devices"))
        self.device_list = QListWidget()
        self.device_list.currentItemChanged.connect(self._on_select)
        ll.addWidget(self.device_list)
        splitter.addWidget(left)

        # Right details
        right = QFrame()
        right.setObjectName("card")
        rl = QVBoxLayout(right)
        self.detail_title = QLabel("Select a device")
        self.detail_title.setObjectName("pageTitle")
        rl.addWidget(self.detail_title)

        form = QFormLayout()
        self.fld_id = QLabel("-")
        self.fld_id.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.fld_type_os = QLabel("-")
        self.fld_endpoint = QLabel("-")
        self.fld_hostname = QLabel("-")
        self.fld_status = QLabel("-")
        self.fld_quality = QLabel("No measurements")
        self.fld_last_seen = QLabel("-")
        self.fld_version = QLabel("-")
        form.addRow("Device ID:", self.fld_id)
        form.addRow("Type / OS:", self.fld_type_os)
        form.addRow("IP / Port:", self.fld_endpoint)
        form.addRow("Hostname:", self.fld_hostname)
        form.addRow("Status:", self.fld_status)
        form.addRow("Connection Quality:", self.fld_quality)
        form.addRow("Last Seen:", self.fld_last_seen)
        form.addRow("App Version:", self.fld_version)
        rl.addLayout(form)

        # Alias edit
        alias_row = QHBoxLayout()
        self.alias_edit = QLineEdit()
        self.alias_edit.setPlaceholderText("Local alias (optional)")
        self.rename_btn = QPushButton("Save Alias")
        self.rename_btn.clicked.connect(self._on_rename)
        alias_row.addWidget(self.alias_edit)
        alias_row.addWidget(self.rename_btn)
        rl.addLayout(alias_row)

        tag_row = QHBoxLayout()
        self.tags_edit = QLineEdit()
        self.tags_edit.setPlaceholderText("Tags, separated by commas")
        self.tags_save_btn = QPushButton("Save Tags")
        self.tags_save_btn.clicked.connect(self._on_save_tags)
        tag_row.addWidget(self.tags_edit)
        tag_row.addWidget(self.tags_save_btn)
        rl.addLayout(tag_row)

        group_row = QHBoxLayout()
        self.group_combo = QComboBox()
        self.group_create_btn = QPushButton("New Group")
        self.group_create_btn.clicked.connect(self._on_create_group)
        self.group_add_btn = QPushButton("Add to Group")
        self.group_add_btn.clicked.connect(self._on_add_to_group)
        group_row.addWidget(self.group_combo, 1)
        group_row.addWidget(self.group_create_btn)
        group_row.addWidget(self.group_add_btn)
        rl.addLayout(group_row)

        # Action buttons
        actions = QHBoxLayout()
        self.pair_selected_btn = QPushButton("Pair This Device")
        self.pair_selected_btn.setObjectName("primaryBtn")
        self.pair_selected_btn.clicked.connect(self._on_pair_selected)
        self.send_btn = QPushButton("Send File")
        self.send_btn.clicked.connect(self._on_send)
        self.fetch_info_btn = QPushButton("Fetch Info")
        self.fetch_info_btn.clicked.connect(self._on_fetch_info)
        self.notify_btn = QPushButton("Send Alert")
        self.notify_btn.clicked.connect(self._on_send_notify)
        self.fav_btn = QPushButton("Favorite")
        self.fav_btn.clicked.connect(self._on_toggle_favorite)
        self.block_btn = QPushButton("Block")
        self.block_btn.clicked.connect(self._on_toggle_block)
        self.remove_btn = QPushButton("Remove")
        self.remove_btn.setObjectName("dangerBtn")
        self.remove_btn.clicked.connect(self._on_remove)
        for b in (
            self.pair_selected_btn,
            self.send_btn,
            self.fetch_info_btn,
            self.notify_btn,
            self.fav_btn,
            self.block_btn,
            self.remove_btn,
        ):
            actions.addWidget(b)
        rl.addLayout(actions)

        self.remote_info_label = QLabel("Remote info: not queried")
        self.remote_info_label.setObjectName("muted")
        self.remote_info_label.setWordWrap(True)
        rl.addWidget(self.remote_info_label)

        rl.addWidget(QLabel("Permissions"))
        self.perm_editor = PermissionEditor()
        self.perm_editor.permission_toggled.connect(self._on_perm_toggled)
        rl.addWidget(self.perm_editor)

        rl.addWidget(QLabel("Device Connection History"))
        self.history_list = QListWidget()
        rl.addWidget(self.history_list, 1)

        splitter.addWidget(right)
        splitter.setSizes([300, 520])
        layout.addWidget(splitter, 1)
        self.refresh()

    def refresh(self) -> None:
        paired = self.service.paired_devices()
        discovered = self.service.discovered_devices()
        online = self.service.online_device_ids()
        prev = self._selected_fp

        self.device_list.blockSignals(True)
        self.device_list.clear()

        for fp, d in paired.items():
            star = "★ " if d["favorite"] else ""
            state = "BLOCKED" if d["blocked"] else ("Online" if fp in online else "Offline")
            item = QListWidgetItem(f"{star}{d['display_name']}  [{state}]")
            item.setData(Qt.ItemDataRole.UserRole, ("paired", fp))
            self.device_list.addItem(item)

        for fp, d in discovered.items():
            if fp in paired:
                continue
            item = QListWidgetItem(f"[Discovered] {d['name']} ({d['ip']})")
            item.setData(Qt.ItemDataRole.UserRole, ("discovered", fp))
            self.device_list.addItem(item)

        self.device_list.blockSignals(False)
        if prev:
            for i in range(self.device_list.count()):
                it = self.device_list.item(i)
                if it.data(Qt.ItemDataRole.UserRole)[1] == prev:
                    self.device_list.setCurrentRow(i)
                    self._render_details()
                    return
        if self.device_list.count() > 0:
            self.device_list.setCurrentRow(0)
            self._render_details()
        else:
            self._selected_fp = None
            self._render_details()

    def _on_select(self, cur: QListWidgetItem | None, _prev: QListWidgetItem | None) -> None:
        if cur is None:
            self._selected_fp = None
            self._selected_kind = ""
        else:
            self._selected_kind, self._selected_fp = cur.data(Qt.ItemDataRole.UserRole)
        self._render_details()

    def _render_details(self) -> None:
        fp = self._selected_fp
        if not fp:
            self.detail_title.setText("No devices yet")
            for lbl in (self.fld_id, self.fld_type_os, self.fld_endpoint, self.fld_hostname, self.fld_status, self.fld_quality, self.fld_last_seen, self.fld_version):
                lbl.setText("-")
            self.alias_edit.clear()
            self.alias_edit.setEnabled(False)
            self.tags_edit.clear()
            self.tags_edit.setEnabled(False)
            self.tags_save_btn.setEnabled(False)
            self.group_combo.clear()
            self.group_combo.setEnabled(False)
            self.group_create_btn.setEnabled(False)
            self.group_add_btn.setEnabled(False)
            for b in (
                self.rename_btn,
                self.pair_selected_btn,
                self.send_btn,
                self.fetch_info_btn,
                self.notify_btn,
                self.fav_btn,
                self.block_btn,
                self.remove_btn,
            ):
                b.setEnabled(False)
            self.perm_editor.set_permissions({}, enabled=False)
            self.history_list.clear()
            return

        paired = self.service.paired_devices()
        discovered = self.service.discovered_devices()
        online = self.service.online_device_ids()
        disc = discovered.get(fp)

        if fp in paired:
            d = paired[fp]
            self._selected_kind = "paired"
            self.detail_title.setText(d["display_name"])
            self.fld_id.setText(fp[:24] + "…")
            self.fld_id.setToolTip(fp)
            self.fld_type_os.setText(f"{d['device_type'] or '-'} / {d['os'] or '-'}")
            ip = (disc["ip"] if disc else d.get("last_ip")) or "-"
            port = (disc["port"] if disc else d.get("last_port")) or "-"
            self.fld_endpoint.setText(f"{ip}:{port}")
            self.fld_hostname.setText((disc.get("hostname") if disc else None) or "-")
            self.fld_status.setText("Blocked" if d["blocked"] else ("Online" if fp in online else "Offline"))
            metrics = self.service.monitor.peer_metrics(fp)
            self.fld_quality.setText(
                f"{metrics.avg_rtt_ms:.1f} ms average RTT" if metrics and metrics.avg_rtt_ms is not None
                else ("Connected; measuring latency" if fp in online else "No recent measurements")
            )
            self.fld_last_seen.setText(_fmt_ts(_mono_to_epoch(disc["last_seen"]) if disc else d.get("last_seen")))
            self.fld_version.setText((disc["app_version"] if disc else d.get("app_version")) or "-")

            self.alias_edit.setEnabled(True)
            self.alias_edit.setText(d.get("alias") or "")
            self.tags_edit.setEnabled(True)
            self.tags_edit.setText(", ".join(d.get("tags", [])))
            self.tags_save_btn.setEnabled(True)
            self.group_combo.clear()
            for group in self.service.devices.groups():
                self.group_combo.addItem(group["name"], group["group_id"])
            self.group_combo.setEnabled(self.group_combo.count() > 0)
            self.group_create_btn.setEnabled(True)
            self.group_add_btn.setEnabled(self.group_combo.count() > 0)
            self.rename_btn.setEnabled(True)
            self.pair_selected_btn.setEnabled(False)
            self.send_btn.setEnabled(not d["blocked"])
            self.fetch_info_btn.setEnabled(not d["blocked"])
            self.notify_btn.setEnabled(not d["blocked"])
            self.fav_btn.setEnabled(True)
            self.fav_btn.setText("Unfavorite" if d["favorite"] else "Favorite")
            self.block_btn.setEnabled(True)
            self.block_btn.setText("Unblock" if d["blocked"] else "Block")
            self.remove_btn.setEnabled(True)
            self.perm_editor.set_permissions(self.service.devices.permissions(fp), enabled=True)

            self.history_list.clear()
            for ev in self.service.activity_feed(device_id=fp, limit=30):
                detail = f" ({ev['detail']})" if ev.get("detail") else ""
                self.history_list.addItem(f"{_fmt_ts(ev['ts'])} — {ev['category']}: {ev['event']}{detail}")
        elif disc:
            self._selected_kind = "discovered"
            self.detail_title.setText(f"{disc['name']} (Unpaired)")
            self.fld_id.setText(fp[:24] + "…")
            self.fld_id.setToolTip(fp)
            self.fld_type_os.setText(f"{disc['device_type']} / {disc['os']}")
            self.fld_endpoint.setText(f"{disc['ip']}:{disc['port']}")
            self.fld_hostname.setText(disc.get("hostname") or "-")
            self.fld_status.setText("Discovered (unpaired)")
            self.fld_quality.setText("Not paired")
            self.fld_last_seen.setText(_fmt_ts(_mono_to_epoch(disc.get("last_seen"))))
            self.fld_version.setText(disc.get("app_version") or "-")

            self.alias_edit.clear()
            self.alias_edit.setEnabled(False)
            self.tags_edit.clear()
            self.tags_edit.setEnabled(False)
            self.tags_save_btn.setEnabled(False)
            self.group_combo.clear()
            self.group_combo.setEnabled(False)
            self.group_create_btn.setEnabled(False)
            self.group_add_btn.setEnabled(False)
            self.rename_btn.setEnabled(False)
            self.pair_selected_btn.setEnabled(True)
            for b in (self.send_btn, self.fetch_info_btn, self.notify_btn, self.fav_btn, self.block_btn, self.remove_btn):
                b.setEnabled(False)
            self.perm_editor.set_permissions({}, enabled=False)
            self.history_list.clear()
            self.history_list.addItem("Pair this device to enable transfers and permissions.")

    def _on_rename(self) -> None:
        if not self._selected_fp:
            return
        try:
            self.service.rename_device(self._selected_fp, self.alias_edit.text())
        except Exception as e:
            QMessageBox.warning(self, "Rename Failed", str(e))

    def _on_save_tags(self) -> None:
        if not self._selected_fp or self._selected_kind != "paired":
            return
        try:
            self.service.set_device_tags(self._selected_fp, self.tags_edit.text().split(","))
        except Exception as e:
            QMessageBox.warning(self, "Save Tags Failed", str(e))

    def _on_create_group(self) -> None:
        name, ok = QInputDialog.getText(self, "Create Device Group", "Group name:")
        if not ok or not name.strip():
            return
        try:
            gid = self.service.create_device_group(name)
            self.service.add_device_to_group(gid, self._selected_fp)
            self._render_details()
        except Exception as e:
            QMessageBox.warning(self, "Create Group Failed", str(e))

    def _on_add_to_group(self) -> None:
        if not self._selected_fp or self.group_combo.currentData() is None:
            return
        try:
            self.service.add_device_to_group(int(self.group_combo.currentData()), self._selected_fp)
            self._render_details()
        except Exception as e:
            QMessageBox.warning(self, "Add to Group Failed", str(e))

    def _on_toggle_favorite(self) -> None:
        if not self._selected_fp:
            return
        d = self.service.devices.get(self._selected_fp)
        if d:
            self.service.set_favorite(self._selected_fp, not d["favorite"])

    def _on_toggle_block(self) -> None:
        if not self._selected_fp:
            return
        d = self.service.devices.get(self._selected_fp)
        if d:
            self.service.set_blocked(self._selected_fp, not d["blocked"])

    def _on_remove(self) -> None:
        if not self._selected_fp:
            return
        d = self.service.devices.get(self._selected_fp)
        name = d["display_name"] if d else self._selected_fp[:12]
        if QMessageBox.question(self, "Remove Device", f"Remove paired device '{name}'?") == QMessageBox.StandardButton.Yes:
            self.service.remove_device(self._selected_fp)

    def _on_perm_toggled(self, perm: str, allowed: bool) -> None:
        if self._selected_fp and self._selected_kind == "paired":
            self.service.set_permission(self._selected_fp, perm, allowed)

    def _on_pair_selected(self) -> None:
        if not self._selected_fp:
            return
        disc = self.service.discovered_devices().get(self._selected_fp)
        self.pair_requested.emit(disc["ip"] if disc else "")

    def _on_send(self) -> None:
        if self._selected_fp:
            self.send_to_device.emit(self._selected_fp)

    def _on_fetch_info(self) -> None:
        if not self._selected_fp:
            return
        self.remote_info_label.setText("Remote info: requesting…")
        try:
            self.service.request_device_info(self._selected_fp)
        except RemoteInfoError as e:
            self.remote_info_label.setText(f"Remote info error: {e}")

    def _on_send_notify(self) -> None:
        if not self._selected_fp:
            return
        text, ok = QInputDialog.getText(self, "Send Notification", "Notification message:")
        if not ok or not text.strip():
            return
        try:
            self.service.send_peer_notification(self._selected_fp, "NetBridge Alert", text.strip())
        except RemoteInfoError as e:
            QMessageBox.warning(self, "Send Notification", str(e))

    def on_remote_info_received(self, peer_fp: str, resp: dict[str, Any]) -> None:
        if peer_fp != self._selected_fp:
            return
        if not resp.get("ok"):
            self.remote_info_label.setText(f"Remote info denied/failed: {resp.get('error', 'unknown')}")
            return
        info = resp.get("info", {})
        parts: list[str] = []
        if "name" in info:
            parts.append(f"Name: {info['name']}")
        if "app_version" in info:
            parts.append(f"App: v{info['app_version']}")
        if "os" in info:
            parts.append(f"OS: {info['os'].get('system')} {info['os'].get('release')}")
        if "battery" in info:
            bat = info["battery"]
            parts.append(f"Battery: {bat['percent']}% ({bat.get('status', '')})" if bat.get("available") else "Battery: AC / N/A")
        if "storage" in info:
            st = info["storage"]
            parts.append(f"Free storage: {format_size(int(st.get('free_bytes', 0)))}")
        if "connectivity" in info:
            cn = info["connectivity"]
            parts.append(f"Net: {cn.get('network_state')} ({cn.get('primary_ip')})")
        if resp.get("denied_fields"):
            parts.append(f"Unshared: {', '.join(resp['denied_fields'])}")
        self.remote_info_label.setText("Remote info — " + " | ".join(parts))


class DropZoneFrame(QFrame):
    paths_dropped = Signal(list)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("dropZone")
        self.setAcceptDrops(True)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 22, 20, 22)
        lbl = QLabel("Drag and drop files or folders here to send")
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(lbl)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        paths = [Path(u.toLocalFile()) for u in event.mimeData().urls() if u.isLocalFile()]
        if paths:
            self.paths_dropped.emit(paths)


class FileTransferPage(QWidget):
    def __init__(self, service: DesktopService, parent: QWidget | None = None):
        super().__init__(parent)
        self.service = service
        self._row_by_tid: dict[str, int] = {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(14)

        header = QHBoxLayout()
        t = QLabel("File Transfer")
        t.setObjectName("pageTitle")
        header.addWidget(t)
        header.addStretch(1)
        self.dl_label = QLabel("")
        self.dl_label.setObjectName("muted")
        header.addWidget(self.dl_label)
        layout.addLayout(header)

        # Target bar
        target_row = QHBoxLayout()
        target_row.addWidget(QLabel("Target device:"))
        self.target_combo = QComboBox()
        target_row.addWidget(self.target_combo, 1)
        target_row.addWidget(QLabel("Priority:"))
        self.priority_combo = QComboBox()
        self.priority_combo.addItem("Normal", 0)
        self.priority_combo.addItem("High", 10)
        self.priority_combo.addItem("Low", -10)
        target_row.addWidget(self.priority_combo)
        self.send_files_btn = QPushButton("Select Files…")
        self.send_files_btn.setObjectName("primaryBtn")
        self.send_files_btn.clicked.connect(self._pick_files)
        self.send_folder_btn = QPushButton("Select Folder…")
        self.send_folder_btn.clicked.connect(self._pick_folder)
        target_row.addWidget(self.send_files_btn)
        target_row.addWidget(self.send_folder_btn)
        layout.addLayout(target_row)

        self.drop_zone = DropZoneFrame()
        self.drop_zone.paths_dropped.connect(self._send_paths)
        layout.addWidget(self.drop_zone)

        self.stats_label = QLabel("")
        self.stats_label.setObjectName("muted")
        layout.addWidget(self.stats_label)

        layout.addWidget(QLabel("Active & Queued Transfers"))
        self.transfer_feedback = QLabel("No active transfers")
        self.transfer_feedback.setObjectName("muted")
        self.transfer_feedback.setAccessibleName("File transfer status")
        self.transfer_feedback.setWordWrap(True)
        layout.addWidget(self.transfer_feedback)
        self.active_table = QTableWidget(0, 6)
        self.active_table.setHorizontalHeaderLabels(["Name", "Direction", "Progress", "Speed / ETA", "State", "Actions"])
        self.active_table.setAccessibleName("Active and queued file transfers")
        self.active_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.active_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        layout.addWidget(self.active_table)

        hist_hdr = QHBoxLayout()
        hist_hdr.addWidget(QLabel("Transfer History"))
        hist_hdr.addStretch(1)
        clear_btn = QPushButton("Clear History")
        clear_btn.clicked.connect(self._clear_history)
        hist_hdr.addWidget(clear_btn)
        layout.addLayout(hist_hdr)
        self.history_status = QLabel("No transfer history yet")
        self.history_status.setObjectName("muted")
        layout.addWidget(self.history_status)

        self.history_table = QTableWidget(0, 6)
        self.history_table.setAccessibleName("Completed and previous file transfers")
        self.history_table.setHorizontalHeaderLabels(["Name", "Type", "Size", "Direction", "State", "Updated"])
        self.history_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.history_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        layout.addWidget(self.history_table, 1)

        self.refresh()

    def select_device(self, fp: str) -> None:
        for i in range(self.target_combo.count()):
            if self.target_combo.itemData(i) == fp:
                self.target_combo.setCurrentIndex(i)
                return

    def refresh(self) -> None:
        self.dl_label.setText(f"Downloads: {self.service.settings.download_dir()}")
        prev = self.target_combo.currentData()
        self.target_combo.clear()
        for fp, d in self.service.paired_devices().items():
            if not d["blocked"]:
                self.target_combo.addItem(d["display_name"], fp)
        if prev:
            self.select_device(prev)
        self._refresh_history()

    def _refresh_history(self) -> None:
        st = self.service.transfers.stats()
        self.stats_label.setText(
            f"Stats: {st['completed_count']} completed, {st['duplicate_count']} skipped duplicates, "
            f"{st['failed_count']} failed | Volume: {st['total_bytes_human']} | "
            f"Avg: {format_size(int(st['avg_speed_bps']))}/s | Peak: {format_size(int(st['peak_speed_bps']))}/s"
        )
        rows = self.service.transfers.list(limit=100)
        self.history_status.setText(f"{len(rows)} transfer record(s)" if rows else "No transfer history yet")
        self.history_table.setRowCount(len(rows))
        for idx, r in enumerate(rows):
            self.history_table.setItem(idx, 0, QTableWidgetItem(r["rel_path"] or r["name"]))
            self.history_table.setItem(idx, 1, QTableWidgetItem(f"{r['file_type']} ({r['mime_type']})"))
            self.history_table.setItem(idx, 2, QTableWidgetItem(r["size_human"]))
            self.history_table.setItem(idx, 3, QTableWidgetItem(r["direction"]))
            self.history_table.setItem(idx, 4, QTableWidgetItem(r["state"]))
            self.history_table.setItem(idx, 5, QTableWidgetItem(_fmt_ts(r["updated_at"])))

    def on_transfer_update(self, snap: dict[str, Any]) -> None:
        tid = snap["transfer_id"]
        state = str(snap.get("state", "unknown"))
        name = str(snap.get("rel_path") or snap["name"])
        if state in ("queued", "pending"):
            self.transfer_feedback.setText(f"Queued: {name}")
        elif state == "active":
            self.transfer_feedback.setText(f"Transferring: {name}")
        elif state == "paused":
            self.transfer_feedback.setText(f"Paused: {name}")
        elif state == "done":
            self.transfer_feedback.setText(f"Transfer complete: {name}")
        elif state in ("failed", "rejected", "cancelled"):
            reason = str(snap.get("error") or state.title())
            self.transfer_feedback.setText(f"Transfer {state}: {name} — {reason}")
        if tid not in self._row_by_tid:
            row = self.active_table.rowCount()
            self.active_table.insertRow(row)
            self._row_by_tid[tid] = row
            bar = QProgressBar()
            bar.setRange(0, 100)
            self.active_table.setCellWidget(row, 2, bar)

            actions = QWidget()
            hl = QHBoxLayout(actions)
            hl.setContentsMargins(2, 2, 2, 2)
            pause_btn = QPushButton("Pause")
            cancel_btn = QPushButton("Cancel")
            pause_btn.clicked.connect(lambda _=False, t=tid, b=pause_btn: self._toggle_pause(t, b))
            cancel_btn.clicked.connect(lambda _=False, t=tid: self.service.cancel_transfer(t))
            hl.addWidget(pause_btn)
            hl.addWidget(cancel_btn)
            self.active_table.setCellWidget(row, 5, actions)
        row = self._row_by_tid[tid]
        self.active_table.setItem(row, 0, QTableWidgetItem(snap.get("rel_path") or snap["name"]))
        self.active_table.setItem(row, 1, QTableWidgetItem(snap["direction"]))

        bar = self.active_table.cellWidget(row, 2)
        if isinstance(bar, QProgressBar):
            pct = int(snap["bytes_done"] * 100 / snap["size"]) if snap["size"] > 0 else 100
            bar.setValue(min(100, max(0, pct)))

        speed = snap.get("speed") or 0.0
        eta = snap.get("eta")
        eta_str = f"{eta:.0f}s" if eta is not None else "-"
        self.active_table.setItem(row, 3, QTableWidgetItem(f"{format_size(int(speed))}/s | ETA {eta_str}"))
        self.active_table.setItem(row, 4, QTableWidgetItem(snap["state"]))

        if snap["state"] in ("done", "failed", "cancelled", "rejected"):
            self._refresh_history()

    def _toggle_pause(self, tid: str, btn: QPushButton) -> None:
        if btn.text() == "Pause":
            self.service.pause_transfer(tid)
            btn.setText("Resume")
        else:
            self.service.resume_transfer(tid)
            btn.setText("Pause")

    def _pick_files(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(self, "Select Files to Send")
        if files:
            self._send_paths([Path(f) for f in files])

    def _pick_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Select Folder to Send")
        if folder:
            self._send_paths([Path(folder)])

    def _send_paths(self, paths: list[Path]) -> None:
        fp = self.target_combo.currentData()
        if not fp:
            QMessageBox.information(self, "No Device Selected", "Pair and select an unblocked target device first.")
            return
        priority = int(self.priority_combo.currentData() or 0)
        if priority == 0:
            self.service.send_paths(fp, paths)
        else:
            self.service.send_paths(fp, paths, priority=priority)

    def _clear_history(self) -> None:
        self.service.transfers.clear()
        self._refresh_history()


class ClipboardPage(QWidget):
    send_current_requested = Signal(str)  # target_fp ("" for all)
    copy_history_requested = Signal(str)  # text

    def __init__(self, service: DesktopService, parent: QWidget | None = None):
        super().__init__(parent)
        self.service = service
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(14)

        hdr = QHBoxLayout()
        t = QLabel("Clipboard Synchronization")
        t.setObjectName("pageTitle")
        hdr.addWidget(t)
        hdr.addStretch(1)
        env = detect_clipboard_environment()
        self.env_label = QLabel(f"Mode: {env['backend']} ({env['mode']})")
        self.env_label.setObjectName("muted")
        self.env_label.setToolTip(env["note"])
        hdr.addWidget(self.env_label)
        layout.addLayout(hdr)

        # Controls card
        ctrl = QFrame()
        ctrl.setObjectName("card")
        cl = QVBoxLayout(ctrl)

        row1 = QHBoxLayout()
        row1.addWidget(QLabel("Target:"))
        self.target_combo = QComboBox()
        row1.addWidget(self.target_combo, 1)
        self.send_clip_btn = QPushButton("Send Current Clipboard")
        self.send_clip_btn.clicked.connect(lambda: self.send_current_requested.emit(str(self.target_combo.currentData() or "")))
        row1.addWidget(self.send_clip_btn)
        cl.addLayout(row1)

        self.text_edit = QPlainTextEdit()
        self.text_edit.setPlaceholderText("Type or paste text to send to paired devices…")
        self.text_edit.setMaximumHeight(90)
        cl.addWidget(self.text_edit)

        row2 = QHBoxLayout()
        self.auto_sync_cb = QCheckBox("Auto-sync desktop clipboard")
        self.auto_sync_cb.setChecked(self.service.settings.clipboard_auto_sync())
        self.auto_sync_cb.toggled.connect(self._on_cfg_changed)
        self.sensitive_cb = QCheckBox("Block sensitive content")
        self.sensitive_cb.setChecked(self.service.settings.clipboard_block_sensitive())
        self.sensitive_cb.toggled.connect(self._on_cfg_changed)
        self.max_combo = QComboBox()
        for lbl, b in [("16 KiB", 16 * 1024), ("64 KiB", 64 * 1024), ("256 KiB", 256 * 1024), ("512 KiB", 512 * 1024)]:
            self.max_combo.addItem(lbl, b)
        idx_m = self.max_combo.findData(self.service.settings.clipboard_max_bytes())
        if idx_m >= 0:
            self.max_combo.setCurrentIndex(idx_m)
        self.max_combo.currentIndexChanged.connect(self._on_cfg_changed)

        self.send_text_btn = QPushButton("Send Text")
        self.send_text_btn.setObjectName("primaryBtn")
        self.send_text_btn.clicked.connect(self._on_send_text)
        row2.addWidget(self.auto_sync_cb)
        row2.addWidget(self.sensitive_cb)
        row2.addWidget(QLabel("Max:"))
        row2.addWidget(self.max_combo)
        row2.addStretch(1)
        row2.addWidget(self.send_text_btn)
        cl.addLayout(row2)

        self.perm_summary = QLabel("")
        self.perm_summary.setObjectName("muted")
        self.perm_summary.setWordWrap(True)
        cl.addWidget(self.perm_summary)
        layout.addWidget(ctrl)

        hist_hdr = QHBoxLayout()
        hist_hdr.addWidget(QLabel("Clipboard History"))
        hist_hdr.addStretch(1)
        copy_btn = QPushButton("Copy Selected")
        copy_btn.clicked.connect(self._copy_selected)
        clear_btn = QPushButton("Clear History")
        clear_btn.clicked.connect(self._clear_history)
        hist_hdr.addWidget(copy_btn)
        hist_hdr.addWidget(clear_btn)
        layout.addLayout(hist_hdr)
        self.history_status = QLabel("No clipboard history yet")
        self.history_status.setObjectName("muted")
        layout.addWidget(self.history_status)

        self.history_table = QTableWidget(0, 4)
        self.history_table.setAccessibleName("Clipboard synchronization history")
        self.history_table.setHorizontalHeaderLabels(["Time", "Direction", "Size", "Preview"])
        self.history_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.history_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        layout.addWidget(self.history_table, 1)
        self.refresh()

    def _on_cfg_changed(self) -> None:
        self.service.settings.set_clipboard_auto_sync(self.auto_sync_cb.isChecked())
        self.service.settings.set_clipboard_block_sensitive(self.sensitive_cb.isChecked())
        self.service.settings.set_clipboard_max_bytes(int(self.max_combo.currentData()))
        self.service.apply_clipboard_settings()

    def _on_send_text(self) -> None:
        target = str(self.target_combo.currentData() or "") or None
        try:
            self.service.send_clipboard(self.text_edit.toPlainText(), target_fp=target, manual=True)
        except ClipboardError as e:
            QMessageBox.warning(self, "Clipboard Sync", str(e))

    def _copy_selected(self) -> None:
        row = self.history_table.currentRow()
        if row < 0:
            return
        item = self.history_table.item(row, 3)
        if item is not None:
            text = item.data(Qt.ItemDataRole.UserRole) or item.text()
            self.copy_history_requested.emit(str(text))

    def _clear_history(self) -> None:
        self.service.clipboard_store.clear()
        self.refresh()

    def refresh(self) -> None:
        paired = self.service.paired_devices()
        prev = self.target_combo.currentData()
        self.target_combo.clear()
        self.target_combo.addItem("All permitted paired devices", "")
        enabled = []
        for fp, d in paired.items():
            if not d["blocked"] and self.service.devices.has_permission(fp, "clipboard"):
                enabled.append(d["display_name"])
                self.target_combo.addItem(d["display_name"], fp)
        if prev:
            idx = self.target_combo.findData(prev)
            if idx >= 0:
                self.target_combo.setCurrentIndex(idx)
        if enabled:
            self.perm_summary.setText(f"Clipboard permission enabled for: {', '.join(enabled)}")
        else:
            self.perm_summary.setText("Clipboard permission is disabled for all paired devices (enable per device in Devices).")

        rows = self.service.clipboard_store.list(limit=100)
        self.history_status.setText(f"{len(rows)} clipboard item(s)" if rows else "No clipboard history yet")
        self.history_table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            self.history_table.setItem(i, 0, QTableWidgetItem(_fmt_ts(r["created_at"])))
            self.history_table.setItem(i, 1, QTableWidgetItem(r["direction"]))
            self.history_table.setItem(i, 2, QTableWidgetItem(format_size(int(r["size_bytes"]))))
            preview = r["text"].replace("\n", " ")[:120]
            cell = QTableWidgetItem(preview)
            cell.setData(Qt.ItemDataRole.UserRole, r["text"])
            self.history_table.setItem(i, 3, cell)


class NetworkMonitorPage(QWidget):
    def __init__(self, service: DesktopService, parent: QWidget | None = None):
        super().__init__(parent)
        self.service = service
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(14)

        hdr = QHBoxLayout()
        t = QLabel("Network Monitor")
        t.setObjectName("pageTitle")
        hdr.addWidget(t)
        hdr.addStretch(1)
        self.inet_cb = QCheckBox("Probe internet reachability")
        self.inet_cb.setChecked(self.service.settings.get("monitor_internet_check", "0") == "1")
        self.inet_cb.toggled.connect(self.service.set_internet_check_enabled)
        self.pause_btn = QPushButton("Pause Monitor")
        self.pause_btn.clicked.connect(self._toggle_pause)
        self.check_btn = QPushButton("Check Now")
        self.check_btn.setObjectName("primaryBtn")
        self.check_btn.clicked.connect(self._check_now)
        refresh_btn = QPushButton("Refresh Discovery")
        refresh_btn.clicked.connect(self.service.refresh_discovery)
        hdr.addWidget(self.inet_cb)
        hdr.addWidget(self.pause_btn)
        hdr.addWidget(self.check_btn)
        hdr.addWidget(refresh_btn)
        layout.addLayout(hdr)

        info_card = QFrame()
        info_card.setObjectName("card")
        il = QVBoxLayout(info_card)
        self.info_label = QLabel("")
        self.stats_label = QLabel("")
        self.stats_label.setObjectName("muted")
        il.addWidget(self.info_label)
        il.addWidget(self.stats_label)
        layout.addWidget(info_card)

        layout.addWidget(QLabel("Local Network Topology"))
        self.topology_scene = QGraphicsScene(self)
        self.topology_view = QGraphicsView(self.topology_scene)
        self.topology_view.setAccessibleName("Local network device topology")
        self.topology_view.setMinimumHeight(150)
        self.topology_view.setMaximumHeight(190)
        self.topology_view.setToolTip("Shows this device and currently paired or discovered peers on the local network")
        layout.addWidget(self.topology_view)

        self.peer_table = QTableWidget(0, 6)
        self.peer_table.setAccessibleName("Paired and discovered network devices")
        self.peer_table.setHorizontalHeaderLabels(["Device", "Endpoint", "OS", "Status", "RTT / Transfers", "Last Seen"])
        self.peer_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.peer_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        layout.addWidget(self.peer_table, 1)
        self.peer_status = QLabel("No paired or discovered devices")
        self.peer_status.setObjectName("muted")
        layout.addWidget(self.peer_status)

        layout.addWidget(QLabel("Network Events"))
        self.events_list = QListWidget()
        self.events_list.setAccessibleName("Recent local network events")
        self.events_list.setMaximumHeight(130)
        layout.addWidget(self.events_list)
        self.events_status = QLabel("No network events recorded")
        self.events_status.setObjectName("muted")
        layout.addWidget(self.events_status)
        self.refresh()

    def _toggle_pause(self) -> None:
        paused = not self.service.monitor.paused
        self.service.set_monitoring_paused(paused)
        self.refresh()

    def _check_now(self) -> None:
        self.service.run_network_check(check_internet=self.inet_cb.isChecked())

    def refresh(self) -> None:
        net = self.service.local_network_info()
        st = self.service.monitor.stats()
        self.pause_btn.setText("Resume Monitor" if net["monitoring_paused"] else "Pause Monitor")
        inet_txt = (
            "Up"
            if net["internet_up"] is True
            else ("Unavailable (LAN only)" if net["internet_up"] is False else "Not checked (offline-first)")
        )
        self.info_label.setText(
            f"State: {net['network_state']}  |  LAN: {'Up' if net['local_up'] else 'Down'}  |  "
            f"Internet: {inet_txt}  |  Local IP: {net['ip']}  |  "
            f"TLS :{net['tcp_port']}  |  UDP :{net['udp_port']}  |  mDNS: {'Active' if net['mdns_active'] else 'Off'}"
        )
        avg_rtt = f"{st['avg_rtt_ms']:.1f} ms" if st["avg_rtt_ms"] is not None else "-"
        self.stats_label.setText(
            f"Connected: {st['connected_peers']}  |  Connects: {st['total_connects']}  |  "
            f"Disconnects: {st['total_disconnects']}  |  Avg RTT: {avg_rtt}  |  "
            f"Active transfers: {st['active_transfers']}  |  Volume: {format_size(int(st['bytes_transferred']))}"
        )

        paired = self.service.paired_devices()
        discovered = self.service.discovered_devices()
        online = self.service.online_device_ids()
        metrics = self.service.monitor.all_peer_metrics()

        # Topology is derived from the current paired/discovery registry, never sample data.
        self.topology_scene.clear()
        center_x, center_y = 280.0, 78.0
        local_node = self.topology_scene.addEllipse(center_x - 24, center_y - 18, 48, 36)
        local_node.setBrush(QColor("#38BDF8"))
        local_label = self.topology_scene.addText("This device")
        local_label.setPos(center_x - 34, center_y + 20)
        peers: list[tuple[str, str, str, bool]] = []
        for fp, d in paired.items():
            pm = metrics.get(fp)
            peers.append((fp, d["display_name"], pm.status if pm else ("online" if fp in online else "offline"), fp in online))
        for fp, d in discovered.items():
            if fp not in paired:
                peers.append((fp, d["name"], "discovered", True))
        radius_x = 205.0
        radius_y = 55.0
        for index, (fp, name, status, online_now) in enumerate(peers):
            angle = (2 * math.pi * index / max(1, len(peers))) - math.pi / 2
            x = center_x + radius_x * math.cos(angle)
            y = center_y + radius_y * math.sin(angle)
            line = self.topology_scene.addLine(center_x, center_y, x, y)
            peer_color = QColor("#22C55E") if online_now else QColor("#64748B")
            line.setPen(peer_color)
            marker = self.topology_scene.addEllipse(x - 18, y - 14, 36, 28)
            marker.setBrush(peer_color)
            marker.setToolTip(f"{name}\n{fp}\n{status}")
            label = self.topology_scene.addText(name)
            label.setPos(x - min(45, len(name) * 3), y + 16)
        self.topology_scene.setSceneRect(0, 0, 560, 160)

        rows: list[tuple[str, str, str, str, str, str]] = []
        for fp, d in paired.items():
            disc = discovered.get(fp)
            pm = metrics.get(fp)
            ep = f"{disc['ip']}:{disc['port']}" if disc else (f"{d['last_ip']}:{d['last_port']}" if d.get("last_ip") else "-")
            if d["blocked"]:
                status = "Blocked"
            elif pm is not None and pm.status != "offline":
                status = pm.status
            elif fp in online:
                status = "Online"
            else:
                status = "Offline"
            rtt_str = f"{pm.last_rtt_ms:.1f} ms" if pm and pm.last_rtt_ms is not None else "-"
            xfer_str = f"{pm.active_transfers} active" if pm and pm.active_transfers else "-"
            rows.append(
                (
                    d["display_name"],
                    ep,
                    d["os"] or "-",
                    status,
                    f"{rtt_str} | {xfer_str}",
                    _fmt_ts(_mono_to_epoch(disc["last_seen"]) if disc else d.get("last_seen")),
                )
            )
        for fp, d in discovered.items():
            if fp not in paired:
                rows.append(
                    (
                        d["name"],
                        f"{d['ip']}:{d['port']}",
                        d["os"],
                        "Discovered (unpaired)",
                        "-",
                        _fmt_ts(_mono_to_epoch(d.get("last_seen"))),
                    )
                )
        self.peer_table.setRowCount(len(rows))
        self.peer_status.setText(f"{len(rows)} device(s) visible on this network" if rows else "No paired or discovered devices")
        for i, r in enumerate(rows):
            for c, val in enumerate(r):
                self.peer_table.setItem(i, c, QTableWidgetItem(val))

        self.events_list.clear()
        events = self.service.monitor.events(limit=25)
        self.events_status.setText(f"{len(events)} recent network event(s)" if events else "No network events recorded")
        for ev in events:
            dev = f" [{ev.device_id[:10]}]" if ev.device_id else ""
            det = f": {ev.detail}" if ev.detail else ""
            self.events_list.addItem(f"[{_fmt_ts(ev.ts)}] {ev.event}{dev}{det}")


class ActivityHistoryPage(QWidget):
    def __init__(self, service: DesktopService, parent: QWidget | None = None):
        super().__init__(parent)
        self.service = service
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(14)

        hdr = QHBoxLayout()
        t = QLabel("Activity History")
        t.setObjectName("pageTitle")
        hdr.addWidget(t)
        hdr.addStretch(1)
        export_json_btn = QPushButton("Export JSON…")
        export_json_btn.clicked.connect(lambda: self._export("json"))
        export_csv_btn = QPushButton("Export CSV…")
        export_csv_btn.clicked.connect(lambda: self._export("csv"))
        clear_btn = QPushButton("Clear History")
        clear_btn.setObjectName("dangerBtn")
        clear_btn.clicked.connect(self._clear_history)
        hdr.addWidget(export_json_btn)
        hdr.addWidget(export_csv_btn)
        hdr.addWidget(clear_btn)
        layout.addLayout(hdr)

        filters = QHBoxLayout()
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Search device, event, IP, detail…")
        self.search_edit.textChanged.connect(self.refresh)
        filters.addWidget(self.search_edit, 2)

        self.cat_combo = QComboBox()
        self.cat_combo.addItem("All categories", "")
        for cat in ACTIVITY_CATEGORIES:
            self.cat_combo.addItem(cat.title(), cat)
        self.cat_combo.currentIndexChanged.connect(self.refresh)
        filters.addWidget(self.cat_combo)

        self.range_combo = QComboBox()
        self.range_combo.addItem("All time", 0)
        self.range_combo.addItem("Last 24 hours", 86400)
        self.range_combo.addItem("Last 7 days", 7 * 86400)
        self.range_combo.addItem("Last 30 days", 30 * 86400)
        self.range_combo.currentIndexChanged.connect(self.refresh)
        filters.addWidget(self.range_combo)

        self.sort_combo = QComboBox()
        self.sort_combo.addItem("Newest first", ("ts", True))
        self.sort_combo.addItem("Oldest first", ("ts", False))
        self.sort_combo.addItem("Category", ("category", False))
        self.sort_combo.addItem("Device", ("device_name", False))
        self.sort_combo.addItem("Event", ("event", False))
        self.sort_combo.currentIndexChanged.connect(self.refresh)
        filters.addWidget(self.sort_combo)
        layout.addLayout(filters)

        self.results_status = QLabel("No activity recorded yet")
        self.results_status.setObjectName("muted")
        layout.addWidget(self.results_status)
        self.table = QTableWidget(0, 6)
        self.table.setAccessibleName("NetBridge activity history results")
        self.table.setHorizontalHeaderLabels(["Time", "Category", "Device", "Event", "IP", "Detail"])
        self.table.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        layout.addWidget(self.table, 1)
        self.refresh()

    def _current_filters(self) -> dict[str, Any]:
        q = self.search_edit.text().strip()
        cat = str(self.cat_combo.currentData() or "") or None
        secs = int(self.range_combo.currentData() or 0)
        since = int(time.time()) - secs if secs > 0 else None
        sort_by, descending = self.sort_combo.currentData() or ("ts", True)
        return {
            "search": q,
            "category": cat,
            "since": since,
            "sort_by": sort_by,
            "descending": descending,
        }

    def refresh(self) -> None:
        filters = self._current_filters()
        rows = self.service.activity_feed(**filters, limit=300)
        filtered = bool(filters["search"] or filters["category"] or filters["since"])
        self.results_status.setText(
            f"{len(rows)} matching event(s)" if rows else "No activity matches these filters" if filtered else "No activity recorded yet"
        )
        self.table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            self.table.setItem(i, 0, QTableWidgetItem(_fmt_ts(r["ts"])))
            self.table.setItem(i, 1, QTableWidgetItem(str(r.get("category") or "connection")))
            self.table.setItem(i, 2, QTableWidgetItem(str(r.get("device_name") or "")))
            self.table.setItem(i, 3, QTableWidgetItem(str(r["event"])))
            self.table.setItem(i, 4, QTableWidgetItem(str(r.get("ip") or "-")))
            self.table.setItem(i, 5, QTableWidgetItem(str(r.get("detail") or "")))

    def _clear_history(self) -> None:
        cat = str(self.cat_combo.currentData() or "") or None
        msg = f"Clear {cat} activity history?" if cat else "Clear all activity history?"
        if QMessageBox.question(self, "Clear Activity History", msg) == QMessageBox.StandardButton.Yes:
            self.service.activity.clear(category=cat)
            self.refresh()

    def _export(self, fmt: str) -> None:
        suffix = "json" if fmt == "json" else "csv"
        path, _ = QFileDialog.getSaveFileName(self, f"Export Activity ({suffix.upper()})", f"netbridge_activity.{suffix}")
        if not path:
            return
        flt = self._current_filters()
        if fmt == "json":
            self.service.activity.export_json(path, **flt)
        else:
            self.service.activity.export_csv(path, **flt)


class SettingsPage(QWidget):
    theme_changed = Signal(str)
    notifications_toggled = Signal(bool)

    def __init__(self, service: DesktopService, parent: QWidget | None = None):
        super().__init__(parent)
        self.service = service
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(14)

        t = QLabel("Settings")
        t.setObjectName("pageTitle")
        layout.addWidget(t)

        card = QFrame()
        card.setObjectName("card")
        form = QFormLayout(card)
        form.setSpacing(12)

        def section(name: str) -> QLabel:
            label = QLabel(name)
            label.setObjectName("sectionTitle")
            return label

        form.addRow(section("General"))

        # Download directory
        dl_row = QHBoxLayout()
        self.dl_edit = QLineEdit(str(self.service.settings.download_dir()))
        dl_browse = QPushButton("Browse…")
        dl_browse.clicked.connect(self._browse_dl)
        dl_save = QPushButton("Apply")
        dl_save.clicked.connect(self._save_dl)
        dl_row.addWidget(self.dl_edit, 1)
        dl_row.addWidget(dl_browse)
        dl_row.addWidget(dl_save)
        form.addRow("Download directory:", dl_row)

        # Theme
        self.theme_combo = QComboBox()
        self.theme_combo.addItem("Dark", "dark")
        self.theme_combo.addItem("Light", "light")
        self.theme_combo.addItem("System", "system")
        cur_theme = self.service.settings.get("theme", "dark")
        self.theme_combo.setCurrentIndex(max(0, self.theme_combo.findData(cur_theme)))
        self.theme_combo.currentIndexChanged.connect(self._on_theme_changed)
        form.addRow("Theme:", self.theme_combo)

        # Auto-accept files
        form.addRow(section("File Transfers"))
        self.auto_accept_cb = QCheckBox("Auto-accept files from paired devices with 'files' permission")
        self.auto_accept_cb.setChecked(self.service.settings.get("auto_accept_files") == "1")
        self.auto_accept_cb.toggled.connect(lambda c: self.service.settings.set("auto_accept_files", "1" if c else "0"))
        form.addRow("Receive confirmation:", self.auto_accept_cb)

        # Advanced transfer settings (Phase 12)
        self.chunk_combo = QComboBox()
        for label, val in [("64 KiB", 64 * 1024), ("256 KiB (default)", 256 * 1024), ("1 MiB", 1024 * 1024), ("4 MiB", 4 * 1024 * 1024)]:
            self.chunk_combo.addItem(label, val)
        cur_chunk = self.service.settings.chunk_size()
        idx_c = self.chunk_combo.findData(cur_chunk)
        if idx_c >= 0:
            self.chunk_combo.setCurrentIndex(idx_c)
        self.chunk_combo.currentIndexChanged.connect(self._on_transfer_cfg_changed)
        form.addRow("Transfer chunk size:", self.chunk_combo)

        self.bw_combo = QComboBox()
        for label, bps in [("Unlimited", 0), ("512 KiB/s", 512 * 1024), ("2 MiB/s", 2 * 1024 * 1024), ("10 MiB/s", 10 * 1024 * 1024)]:
            self.bw_combo.addItem(label, bps)
        cur_bw = self.service.settings.bandwidth_limit_bps()
        idx_b = self.bw_combo.findData(cur_bw)
        if idx_b >= 0:
            self.bw_combo.setCurrentIndex(idx_b)
        self.bw_combo.currentIndexChanged.connect(self._on_transfer_cfg_changed)
        form.addRow("Bandwidth limit:", self.bw_combo)

        self.dedup_cb = QCheckBox("Skip duplicate files already completed (SHA-256 match)")
        self.dedup_cb.setChecked(self.service.settings.skip_duplicates())
        self.dedup_cb.toggled.connect(self._on_transfer_cfg_changed)
        form.addRow("Duplicate detection:", self.dedup_cb)

        self.retries_combo = QComboBox()
        for r_cnt in (0, 1, 2, 3, 5):
            self.retries_combo.addItem(f"{r_cnt}", r_cnt)
        idx_r = self.retries_combo.findData(self.service.settings.max_retries())
        if idx_r >= 0:
            self.retries_combo.setCurrentIndex(idx_r)
        self.retries_combo.currentIndexChanged.connect(self._on_transfer_cfg_changed)
        form.addRow("Auto-retry attempts:", self.retries_combo)

        # Desktop notifications
        form.addRow(section("Notifications"))
        self.notify_cb = QCheckBox("Enable desktop notifications")
        self.notify_cb.setChecked(self.service.settings.get("notifications_enabled", "1") == "1")
        self.notify_cb.toggled.connect(self._on_notify_toggled)
        form.addRow("Notifications:", self.notify_cb)

        self.notify_event_checks: dict[str, QCheckBox] = {}
        ev_grid = QGridLayout()
        ev_prefs = self.service.settings.notification_event_prefs()
        for idx, (ev_key, ev_label) in enumerate(NOTIFICATION_EVENTS.items()):
            cb = QCheckBox(ev_label)
            cb.setChecked(ev_prefs.get(ev_key, True))
            cb.toggled.connect(lambda c, k=ev_key: self.service.settings.set_notification_event_pref(k, c))
            ev_grid.addWidget(cb, idx // 3, idx % 3)
            self.notify_event_checks[ev_key] = cb
        form.addRow("Notification events:", ev_grid)

        # Remote device info sharing controls (Phase 15)
        form.addRow(section("Privacy and Sharing"))
        self.share_checks: dict[str, QCheckBox] = {}
        share_row = QHBoxLayout()
        prefs = self.service.settings.info_sharing_prefs()
        for fld in ("battery", "storage", "os", "name", "app_version", "connectivity"):
            cb = QCheckBox(fld.replace("_", " ").title())
            cb.setChecked(prefs.get(fld, True))
            cb.toggled.connect(lambda c, k=fld: self.service.settings.set_info_sharing_pref(k, c))
            share_row.addWidget(cb)
            self.share_checks[fld] = cb
        form.addRow("Remote info sharing:", share_row)

        self.remote_notify_cb = QCheckBox("Allow paired devices to send notifications")
        self.remote_notify_cb.setChecked(self.service.settings.allow_remote_notify())
        self.remote_notify_cb.toggled.connect(self.service.settings.set_allow_remote_notify)
        form.addRow("Remote alerts:", self.remote_notify_cb)

        # Autostart
        form.addRow(section("Startup and Storage"))
        startup_mechanism = "Windows current-user startup" if sys.platform.startswith("win") else "XDG autostart"
        self.autostart_cb = QCheckBox(f"Start NetBridge automatically on login ({startup_mechanism})")
        self.autostart_cb.setChecked(is_autostart_enabled())
        self.autostart_cb.toggled.connect(self._on_autostart_toggled)
        form.addRow("Startup:", self.autostart_cb)

        if sys.platform.startswith("win"):
            self.firewall_help_btn = QPushButton("Windows Firewall guidance")
            self.firewall_help_btn.clicked.connect(
                lambda: QMessageBox.information(self, "Windows Firewall", windows_firewall_guidance())
            )
            form.addRow("Local network access:", self.firewall_help_btn)

        # Paths info
        form.addRow("Data directory:", QLabel(str(self.service.data_dir)))
        form.addRow("Config directory:", QLabel(str(default_config_dir())))

        layout.addWidget(card)
        layout.addStretch(1)

    def _browse_dl(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "Choose Download Directory", self.dl_edit.text())
        if chosen:
            self.dl_edit.setText(chosen)
            self._save_dl()

    def _save_dl(self) -> None:
        try:
            saved = self.service.settings.set_download_dir(self.dl_edit.text())
            self.dl_edit.setText(str(saved))
        except ValueError as e:
            QMessageBox.warning(self, "Invalid Directory", str(e))

    def _on_theme_changed(self) -> None:
        theme = str(self.theme_combo.currentData())
        self.service.settings.set("theme", theme)
        self.theme_changed.emit(theme)

    def _on_notify_toggled(self, checked: bool) -> None:
        self.service.settings.set("notifications_enabled", "1" if checked else "0")
        self.notifications_toggled.emit(checked)

    def _on_autostart_toggled(self, checked: bool) -> None:
        set_autostart_enabled(checked)

    def _on_transfer_cfg_changed(self) -> None:
        self.service.settings.set_chunk_size(int(self.chunk_combo.currentData()))
        self.service.settings.set_bandwidth_limit_bps(int(self.bw_combo.currentData()))
        self.service.settings.set_skip_duplicates(self.dedup_cb.isChecked())
        self.service.settings.set_max_retries(int(self.retries_combo.currentData()))
        self.service.apply_transfer_settings()


class AboutPage(QWidget):
    def __init__(self, info: Any, parent: QWidget | None = None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(14)

        t = QLabel("About NetBridge")
        t.setObjectName("pageTitle")
        layout.addWidget(t)

        card = QFrame()
        card.setObjectName("card")
        form = QFormLayout(card)
        form.setSpacing(10)
        form.addRow("Application:", QLabel(f"NetBridge v{info.version}"))
        form.addRow("Tagline:", QLabel(TAGLINE))
        form.addRow("Protocol Version:", QLabel(f"v{PROTOCOL_VERSION}"))
        id_lbl = QLabel(info.device_id)
        id_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        id_lbl.setWordWrap(True)
        form.addRow("Device ID:", id_lbl)
        form.addRow("Operating System:", QLabel(info.platform))
        form.addRow("Python / Qt:", QLabel(f"{info.python} / {info.qt}"))
        form.addRow("License:", QLabel("MIT License (Open Source, Offline-First, Zero Cloud)"))
        layout.addWidget(card)
        layout.addStretch(1)
