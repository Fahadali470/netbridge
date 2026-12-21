"""NetBridge desktop application shell (8 sections, tray, notifications, background service)."""

from __future__ import annotations

import argparse
import platform
import socket
import sys
from dataclasses import dataclass
from pathlib import Path

from PySide6 import __version__ as pyside_version
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QIcon, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from netbridge import __version__
from netbridge.clipboard.monitor import QtClipboardMonitor
from netbridge.clipboard.sync import ClipboardError
from netbridge.core.paths import default_data_dir
from netbridge.core.service import DesktopService
from netbridge.db.database import Database
from netbridge.db.devices import DeviceStore
from netbridge.platform.notifications import DesktopNotifier, NotificationCenter
from netbridge.security import identity as idm
from netbridge.ui.dialogs import IncomingTransferDialog, PairingRequestDialog, PairPeerDialog
from netbridge.ui.pages import (
    TAGLINE,
    AboutPage,
    ActivityHistoryPage,
    ClipboardPage,
    DashboardPage,
    DevicesPage,
    FileTransferPage,
    NetworkMonitorPage,
    SettingsPage,
)
from netbridge.ui.i18n import install_translation
from netbridge.ui.theme import build_stylesheet

NAV_TITLES = [
    "Dashboard",
    "Devices",
    "File Transfer",
    "Clipboard",
    "Network Monitor",
    "Activity History",
    "Settings",
    "About NetBridge",
]


@dataclass(frozen=True)
class InstallInfo:
    device_name: str
    device_id: str
    paired_devices: int
    version: str
    platform: str
    python: str
    qt: str
    data_dir: str


def load_info(data_dir: Path, device_name: str | None = None) -> InstallInfo:
    """Reads (and on first run creates) the identity, and counts paired devices from the database."""
    name = device_name or socket.gethostname()
    ident = idm.load_or_create(data_dir, name)
    db = Database(data_dir / "netbridge.db")
    try:
        count = len(DeviceStore(db).list())
    finally:
        db.close()
    return InstallInfo(
        device_name=name,
        device_id=ident.device_id,
        paired_devices=count,
        version=__version__,
        platform=platform.platform(),
        python=platform.python_version(),
        qt=pyside_version,
        data_dir=str(data_dir),
    )


def _brand_icon() -> QIcon:
    pix = QPixmap(32, 32)
    pix.fill(Qt.GlobalColor.transparent)
    from PySide6.QtGui import QColor, QPainter

    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QColor("#38BDF8"))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawRoundedRect(2, 2, 28, 28, 7, 7)
    p.setPen(QColor("#0B1120"))
    p.drawText(pix.rect(), Qt.AlignmentFlag.AlignCenter, "NB")
    p.end()
    return QIcon(pix)


class MainWindow(QMainWindow):
    def __init__(
        self,
        info: InstallInfo,
        service: DesktopService | None = None,
        *,
        enable_tray: bool = True,
        enable_notifications: bool = True,
    ) -> None:
        super().__init__()
        self.info = info
        self._owns_service = service is None
        self.service = service or DesktopService(Path(info.data_dir), info.device_name)
        self._quitting = False
        self._pair_dialog: PairPeerDialog | None = None

        self.setWindowTitle("NetBridge")
        self.setWindowIcon(_brand_icon())
        self.setMinimumSize(1024, 660)

        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        outer = QHBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # Sidebar
        sidebar = QWidget()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(220)
        sl = QVBoxLayout(sidebar)
        sl.setContentsMargins(14, 20, 14, 16)
        sl.setSpacing(6)

        brand = QLabel("NetBridge")
        brand.setObjectName("brandTitle")
        sl.addWidget(brand)
        ver = QLabel(f"v{info.version} · Offline-First")
        ver.setObjectName("muted")
        sl.addWidget(ver)
        sl.addSpacing(12)

        self.nav_buttons: list[QPushButton] = []
        for idx, label in enumerate(NAV_TITLES):
            btn = QPushButton(label)
            btn.setObjectName("navBtn")
            btn.setAccessibleName(f"{label} page")
            btn.setToolTip(f"Open {label} (Ctrl+{idx + 1})")
            btn.setProperty("active", idx == 0)
            btn.clicked.connect(lambda _=False, i=idx: self.switch_page(i))
            sl.addWidget(btn)
            self.nav_buttons.append(btn)
            QShortcut(QKeySequence(f"Ctrl+{idx + 1}"), self, activated=lambda i=idx: self.switch_page(i))

        sl.addStretch(1)
        self.sidebar_status = QLabel("Starting service…")
        self.sidebar_status.setObjectName("muted")
        self.sidebar_status.setWordWrap(True)
        sl.addWidget(self.sidebar_status)
        outer.addWidget(sidebar)

        # Stacked content pages
        self.stack = QStackedWidget()
        self.dashboard = DashboardPage(self.service, info)
        self.devices_page = DevicesPage(self.service)
        self.transfer_page = FileTransferPage(self.service)
        self.clipboard_page = ClipboardPage(self.service)
        self.network_page = NetworkMonitorPage(self.service)
        self.history_page = ActivityHistoryPage(self.service)
        self.settings_page = SettingsPage(self.service)
        self.about_page = AboutPage(info)

        self.pages = [
            self.dashboard,
            self.devices_page,
            self.transfer_page,
            self.clipboard_page,
            self.network_page,
            self.history_page,
            self.settings_page,
            self.about_page,
        ]
        for p in self.pages:
            self.stack.addWidget(p)
        outer.addWidget(self.stack, 1)

        # Preserve .values for existing smoke tests
        self.values = self.dashboard.values

        # Tray + Notifier + Clipboard monitor
        self.tray: QSystemTrayIcon | None = None
        if enable_tray and QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = QSystemTrayIcon(_brand_icon(), self)
            menu = QMenu(self)
            show_act = QAction("Open NetBridge", self)
            show_act.triggered.connect(self._show_from_tray)
            quit_act = QAction("Quit", self)
            quit_act.triggered.connect(self.quit_app)
            menu.addAction(show_act)
            menu.addSeparator()
            menu.addAction(quit_act)
            self.tray.setContextMenu(menu)
            self.tray.setToolTip("NetBridge — Offline Device Ecosystem")
            self.tray.show()

        notify_enabled = enable_notifications and self.service.settings.get("notifications_enabled", "1") == "1"
        self.notifier = DesktopNotifier(
            enabled=notify_enabled,
            tray_fallback=(lambda t, b: self.tray.showMessage(t, b)) if self.tray else None,
        )
        self.notification_center = NotificationCenter(self.notifier, self.service.settings)
        self.clipboard_monitor = QtClipboardMonitor(parent=self)

        # Wire UI <-> Service signals
        self.dashboard.navigate_to.connect(self.switch_page)
        self.dashboard.pair_requested.connect(lambda: self.open_pair_dialog(""))
        self.devices_page.pair_requested.connect(self.open_pair_dialog)
        self.devices_page.send_to_device.connect(self._jump_to_send)
        self.clipboard_page.send_current_requested.connect(self._send_current_clipboard)
        self.clipboard_page.copy_history_requested.connect(self._copy_to_clipboard)
        self.clipboard_monitor.local_changed.connect(self.service.on_local_clipboard_changed)
        self.settings_page.theme_changed.connect(self._apply_theme)
        self.settings_page.notifications_toggled.connect(lambda on: setattr(self.notifier, "enabled", on))

        self.service.service_ready.connect(self._on_service_ready)
        self.service.service_error.connect(self._on_service_error)
        self.service.devices_changed.connect(self._refresh_all)
        self.service.discovery_changed.connect(self._refresh_all)
        self.service.transfer_updated.connect(self.transfer_page.on_transfer_update)
        self.service.transfer_updated.connect(lambda _s: self.dashboard.refresh())
        self.service.clipboard_received.connect(self._on_clipboard_received)
        self.service.clipboard_changed.connect(self.clipboard_page.refresh)
        self.service.network_changed.connect(self.network_page.refresh)
        self.service.network_changed.connect(self.dashboard.refresh)
        self.service.remote_info_received.connect(self.devices_page.on_remote_info_received)
        self.service.activity_changed.connect(self.history_page.refresh)
        self.service.pairing_requested.connect(self._on_pairing_requested)
        self.service.pairing_listener_changed.connect(self._on_pairing_listener_changed)
        self.service.pairing_finished.connect(self._on_pairing_finished)
        self.service.incoming_offer.connect(self._on_incoming_offer)
        self.service.notification_event.connect(self._on_notify)

        self._apply_theme(self.service.settings.get("theme", "dark"))
        app = QApplication.instance()
        if isinstance(app, QApplication):
            app.paletteChanged.connect(self._on_system_palette_changed)
        if self._owns_service:
            self.service.start()

    def switch_page(self, index: int) -> None:
        self.stack.setCurrentIndex(index)
        for i, btn in enumerate(self.nav_buttons):
            btn.setProperty("active", i == index)
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        page = self.pages[index]
        if hasattr(page, "refresh"):
            page.refresh()

    def _apply_theme(self, theme: str) -> None:
        app = QApplication.instance()
        if isinstance(app, QApplication):
            resolved = theme
            if theme == "system":
                from PySide6.QtGui import QPalette

                resolved = "light" if app.palette().color(QPalette.ColorRole.Window).lightness() >= 128 else "dark"
            app.setStyleSheet(build_stylesheet(resolved))

    def _on_system_palette_changed(self, _palette) -> None:
        if self.service.settings.get("theme", "dark") == "system":
            self._apply_theme("system")

    def _refresh_all(self) -> None:
        for page in (self.dashboard, self.devices_page, self.transfer_page, self.clipboard_page, self.network_page, self.history_page):
            page.refresh()

    def _on_service_ready(self, tcp_port: int, udp_port: int) -> None:
        self.sidebar_status.setText(f"TCP :{tcp_port} · UDP :{udp_port}" if tcp_port else "Offline / local DB")
        self._refresh_all()

    def _on_service_error(self, msg: str) -> None:
        QMessageBox.warning(self, "NetBridge Service", msg)

    def _on_notify(self, event_key: str, title: str, body: str, urgency: str) -> None:
        self.notification_center.dispatch(event_key, title, body, urgency=urgency)

    def _on_clipboard_received(self, item: dict) -> None:
        self.clipboard_monitor.write_text(item["text"])
        self.clipboard_page.refresh()

    def _send_current_clipboard(self, target_fp: str) -> None:
        text, sensitive = self.clipboard_monitor.read_text()
        try:
            self.service.send_clipboard(text, target_fp=target_fp or None, sensitive_hint=sensitive, manual=True)
        except ClipboardError as e:
            QMessageBox.warning(self, "Clipboard Sync", str(e))

    def _copy_to_clipboard(self, text: str) -> None:
        self.service.clipboard.mark_applied(text)
        self.clipboard_monitor.write_text(text)

    def _jump_to_send(self, fp: str) -> None:
        self.transfer_page.select_device(fp)
        self.switch_page(2)

    def open_pair_dialog(self, initial_host: str = "") -> None:
        net = self.service.local_network_info()
        dlg = PairPeerDialog(net["ip"], initial_host, self)
        self._pair_dialog = dlg
        dlg.start_listener_clicked.connect(lambda: self.service.start_pairing_listener())
        dlg.stop_listener_clicked.connect(lambda: self.service.stop_pairing_listener())
        dlg.pair_requested.connect(self.service.pair_with)
        if net["pairing_port"]:
            dlg.set_listener_state(True, net["pairing_port"], net["ip"])
        dlg.exec()
        self._pair_dialog = None

    def _on_pairing_listener_changed(self, active: bool, port: int) -> None:
        if self._pair_dialog is not None:
            self._pair_dialog.set_listener_state(active, port, self.service.local_network_info()["ip"])

    def _on_pairing_finished(self, ok: bool, message: str) -> None:
        if self._pair_dialog is not None:
            self._pair_dialog.feedback.setText(message)
        if ok:
            self._refresh_all()

    def _on_pairing_requested(self, req_id: str, info: dict, sas: str) -> None:
        dlg = PairingRequestDialog(info, sas, self)
        accepted = dlg.exec() == PairingRequestDialog.DialogCode.Accepted
        self.service.resolve_prompt(req_id, accepted)

    def _on_incoming_offer(self, req_id: str, info: dict) -> None:
        dlg = IncomingTransferDialog(info, self)
        accepted = dlg.exec() == IncomingTransferDialog.DialogCode.Accepted
        self.service.resolve_prompt(req_id, accepted)

    def _show_from_tray(self) -> None:
        self.showNormal()
        self.activateWindow()

    def quit_app(self) -> None:
        self._quitting = True
        self.shutdown()
        app = QApplication.instance()
        if isinstance(app, QApplication):
            app.quit()

    def shutdown(self) -> None:
        if self.tray is not None:
            self.tray.hide()
        if self._owns_service:
            self.service.stop()

    def closeEvent(self, event) -> None:  # noqa: N802
        if self.tray is not None and self.tray.isVisible() and not self._quitting:
            self.hide()
            self.tray.showMessage("NetBridge", "Running in the background tray.")
            event.ignore()
            return
        self.shutdown()
        super().closeEvent(event)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="netbridge", description="NetBridge desktop app")
    p.add_argument("--version", action="store_true")
    p.add_argument("--data-dir", default=str(default_data_dir()))
    p.add_argument("--name", default=None, help="device name (default: host name)")
    p.add_argument("--smoke-test", action="store_true", help="open the window, check it, quit (for CI)")
    args = p.parse_args(argv)
    if args.version:
        print(f"NetBridge {__version__}")
        return 0
    data_dir = Path(args.data_dir).expanduser()
    info = load_info(data_dir, args.name)
    existing = QApplication.instance()
    app = existing if isinstance(existing, QApplication) else QApplication(sys.argv[:1])
    app.setApplicationName("NetBridge")
    app.setApplicationVersion(__version__)
    translator = install_translation(app)
    svc = DesktopService(data_dir, info.device_name, enable_network=not args.smoke_test)
    if not args.smoke_test:
        svc.start()
    else:
        svc.start()
    win = MainWindow(info, service=svc, enable_tray=not args.smoke_test, enable_notifications=not args.smoke_test)
    win.translator = translator  # Keep the Qt translator alive for the application lifetime.
    win.show()
    if args.smoke_test:
        state: dict[str, bool] = {}

        def check() -> None:  # evaluated while the event loop is running and the window is up
            state["visible"] = win.isVisible()
            state["count_ok"] = win.values["Paired devices"].text() == str(info.paired_devices)
            state["id_ok"] = win.values["Device ID"].toolTip() == info.device_id
            state["nav_ok"] = len(win.nav_buttons) == 8 and win.stack.count() == 8
            win.shutdown()
            svc.stop()
            app.quit()

        QTimer.singleShot(300, check)
        app.exec()
        ok = all(state.get(k) for k in ("visible", "count_ok", "id_ok", "nav_ok"))
        print(
            f"GUI_SMOKE_{'OK' if ok else 'FAILED'} version={info.version} id={info.device_id[:12]} paired={info.paired_devices}"
        )
        return 0 if ok else 1
    app.aboutToQuit.connect(svc.stop)
    return int(app.exec())


if __name__ == "__main__":
    sys.exit(main())
