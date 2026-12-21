"""Dialogs and reusable widgets for pairing, transfer confirmation, and device permissions."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from netbridge.db.devices import PERMISSIONS
from netbridge.transfer.metadata import format_size

_PERM_LABELS = {
    "files": "Allow file transfers",
    "clipboard": "Allow clipboard sync",
    "info": "Allow remote device info requests",
    "notifications": "Allow notifications from this device",
}


class PermissionEditor(QWidget):
    """Per-device permission checkboxes wired to DeviceStore."""

    permission_toggled = Signal(str, bool)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.checks: dict[str, QCheckBox] = {}
        self._loading = False
        for perm in PERMISSIONS:
            cb = QCheckBox(_PERM_LABELS.get(perm, perm))
            cb.toggled.connect(lambda checked, p=perm: self._on_toggled(p, checked))
            layout.addWidget(cb)
            self.checks[perm] = cb

    def set_permissions(self, perms: dict[str, bool], enabled: bool = True) -> None:
        self._loading = True
        try:
            for perm, cb in self.checks.items():
                cb.setChecked(bool(perms.get(perm, False)))
                cb.setEnabled(enabled)
        finally:
            self._loading = False

    def _on_toggled(self, perm: str, checked: bool) -> None:
        if not self._loading:
            self.permission_toggled.emit(perm, checked)


class PairingRequestDialog(QDialog):
    """Shows the 6-digit SAS verification code and requires explicit user confirmation."""

    def __init__(self, peer_info: dict, sas: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Verify Pairing Code")
        self.setMinimumWidth(380)
        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        title = QLabel("Confirm Device Pairing")
        title.setObjectName("pageTitle")
        layout.addWidget(title)

        name = peer_info.get("name", "Unknown device")
        os_name = peer_info.get("os", "unknown")
        dev_type = peer_info.get("device_type", "device")
        fp = str(peer_info.get("device_id", ""))[:16]
        details = QLabel(f"Device: {name} ({os_name} / {dev_type})\nID prefix: {fp}…")
        details.setWordWrap(True)
        layout.addWidget(details)

        sas_lbl = QLabel(sas)
        sas_lbl.setObjectName("sasCode")
        sas_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(sas_lbl)

        hint = QLabel("Approve only if the exact same 6-digit code appears on both devices.")
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        btns = QHBoxLayout()
        self.reject_btn = QPushButton("Reject")
        self.reject_btn.setObjectName("dangerBtn")
        self.confirm_btn = QPushButton("Confirm & Pair")
        self.confirm_btn.setObjectName("primaryBtn")
        self.reject_btn.clicked.connect(self.reject)
        self.confirm_btn.clicked.connect(self.accept)
        btns.addStretch(1)
        btns.addWidget(self.reject_btn)
        btns.addWidget(self.confirm_btn)
        layout.addLayout(btns)


class PairPeerDialog(QDialog):
    """Initiate pairing with a peer or open this device's pairing listener."""

    start_listener_clicked = Signal()
    stop_listener_clicked = Signal()
    pair_requested = Signal(str, int)

    def __init__(self, local_ip: str, initial_host: str = "", parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Pair New Device")
        self.setMinimumWidth(420)
        layout = QVBoxLayout(self)
        layout.setSpacing(14)

        listen_card = QFrame()
        listen_card.setObjectName("card")
        ll = QVBoxLayout(listen_card)
        ll.addWidget(QLabel("Accept incoming pairing on this device"))
        self.listener_status = QLabel(f"Listener stopped (local IP: {local_ip})")
        self.listener_status.setObjectName("muted")
        ll.addWidget(self.listener_status)
        lbtns = QHBoxLayout()
        self.start_listen_btn = QPushButton("Start Pairing Listener")
        self.stop_listen_btn = QPushButton("Stop Listener")
        self.stop_listen_btn.setEnabled(False)
        self.start_listen_btn.clicked.connect(self.start_listener_clicked.emit)
        self.stop_listen_btn.clicked.connect(self.stop_listener_clicked.emit)
        lbtns.addWidget(self.start_listen_btn)
        lbtns.addWidget(self.stop_listen_btn)
        ll.addLayout(lbtns)
        layout.addWidget(listen_card)

        connect_card = QFrame()
        connect_card.setObjectName("card")
        cl = QFormLayout(connect_card)
        self.host_edit = QLineEdit(initial_host)
        self.host_edit.setPlaceholderText("192.168.1.42")
        self.port_spin = QSpinBox()
        self.port_spin.setRange(1, 65535)
        self.port_spin.setValue(47832)
        cl.addRow("Peer Host / IP:", self.host_edit)
        cl.addRow("Pairing Port:", self.port_spin)
        self.pair_btn = QPushButton("Pair Now")
        self.pair_btn.setObjectName("primaryBtn")
        self.pair_btn.clicked.connect(self._emit_pair)
        cl.addRow("", self.pair_btn)
        layout.addWidget(connect_card)

        self.feedback = QLabel("")
        self.feedback.setObjectName("muted")
        self.feedback.setWordWrap(True)
        layout.addWidget(self.feedback)

        close_row = QHBoxLayout()
        close_row.addStretch(1)
        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.close)
        close_row.addWidget(close_btn)
        layout.addLayout(close_row)

    def set_listener_state(self, active: bool, port: int, local_ip: str) -> None:
        self.start_listen_btn.setEnabled(not active)
        self.stop_listen_btn.setEnabled(active)
        if active:
            self.listener_status.setText(f"Listening for pairing on {local_ip}:{port}")
        else:
            self.listener_status.setText(f"Listener stopped (local IP: {local_ip})")

    def _emit_pair(self) -> None:
        host = self.host_edit.text().strip()
        if not host:
            self.feedback.setText("Enter the peer IP address or hostname.")
            return
        self.feedback.setText(f"Connecting to {host}:{self.port_spin.value()}…")
        self.pair_requested.emit(host, int(self.port_spin.value()))


class IncomingTransferDialog(QDialog):
    """Explicit receive confirmation prompt for incoming file offers."""

    def __init__(self, info: dict, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Incoming File Transfer")
        self.setMinimumWidth(380)
        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        peer_name = (info.get("peer") or {}).get("name") or str(info.get("peer_id", ""))[:12]
        name = info.get("rel_path") or info.get("name", "file")
        size = format_size(int(info.get("size", 0)))
        action = "Resume" if info.get("resume") else "Receive"

        title = QLabel(f"{action} File from {peer_name}?")
        title.setObjectName("pageTitle")
        layout.addWidget(title)

        body = QLabel(f"File: {name}\nSize: {size}")
        body.setWordWrap(True)
        layout.addWidget(body)

        btns = QHBoxLayout()
        decline_btn = QPushButton("Decline")
        decline_btn.setObjectName("dangerBtn")
        accept_btn = QPushButton("Accept")
        accept_btn.setObjectName("primaryBtn")
        decline_btn.clicked.connect(self.reject)
        accept_btn.clicked.connect(self.accept)
        btns.addStretch(1)
        btns.addWidget(decline_btn)
        btns.addWidget(accept_btn)
        layout.addLayout(btns)
