"""Minimal desktop window (Phase 2). It only shows facts that are real for this installation.
The full dashboard, navigation and settings come in later phases."""

from __future__ import annotations

import argparse
import platform
import socket
import sys
from dataclasses import dataclass
from pathlib import Path

from PySide6 import __version__ as pyside_version
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QFrame, QGridLayout, QLabel, QMainWindow, QVBoxLayout, QWidget

from netbridge import __version__
from netbridge.core.paths import default_data_dir
from netbridge.db.database import Database
from netbridge.db.devices import DeviceStore
from netbridge.security import identity as idm

TAGLINE = "Your Devices. Your Network. Your Data. No Cloud Required."

# Design tokens from the specification (refined in Phase 19)
PRIMARY, PRIMARY_SOFT, BACKGROUND, SURFACE, TEXT, MUTED = (
    "#38BDF8",
    "#BAE6FD",
    "#0B1120",
    "#111827",
    "#F8FAFC",
    "#94A3B8",
)

STYLE = f"""
QMainWindow, QWidget#root {{ background: {BACKGROUND}; }}
QLabel {{ color: {TEXT}; font-size: 14px; }}
QLabel#title {{ font-size: 32px; font-weight: 700; color: {PRIMARY}; }}
QLabel#tagline {{ color: {MUTED}; font-size: 14px; }}
QLabel#key {{ color: {MUTED}; }}
QLabel#value {{ color: {TEXT}; }}
QFrame#card {{ background: {SURFACE}; border-radius: 14px; }}
"""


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


class MainWindow(QMainWindow):
    def __init__(self, info: InstallInfo) -> None:
        super().__init__()
        self.info = info
        self.setWindowTitle("NetBridge")
        self.setMinimumSize(720, 460)
        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(32, 28, 32, 28)
        layout.setSpacing(18)

        title = QLabel("NetBridge")
        title.setObjectName("title")
        tagline = QLabel(TAGLINE)
        tagline.setObjectName("tagline")
        layout.addWidget(title)
        layout.addWidget(tagline)

        card = QFrame()
        card.setObjectName("card")
        grid = QGridLayout(card)
        grid.setContentsMargins(24, 20, 24, 20)
        grid.setHorizontalSpacing(24)
        grid.setVerticalSpacing(10)
        rows = [
            ("This device", info.device_name),
            ("Device ID", info.device_id[:16] + "…"),
            ("Paired devices", str(info.paired_devices)),
            ("Version", info.version),
            ("System", info.platform),
            ("Python / Qt", f"{info.python} / {info.qt}"),
            ("Data folder", info.data_dir),
        ]
        self.values: dict[str, QLabel] = {}
        for i, (k, v) in enumerate(rows):
            key = QLabel(k)
            key.setObjectName("key")
            val = QLabel(v)
            val.setObjectName("value")
            val.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            val.setWordWrap(True)
            if k == "Device ID":
                val.setToolTip(info.device_id)
            grid.addWidget(key, i, 0, Qt.AlignmentFlag.AlignTop)
            grid.addWidget(val, i, 1)
            self.values[k] = val
        grid.setColumnStretch(1, 1)
        layout.addWidget(card)
        layout.addStretch(1)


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
    app.setStyleSheet(STYLE)
    win = MainWindow(info)
    win.show()
    if args.smoke_test:
        state: dict[str, bool] = {}

        def check() -> None:  # evaluated while the event loop is running and the window is up
            state["visible"] = win.isVisible()
            state["count_ok"] = win.values["Paired devices"].text() == str(info.paired_devices)
            state["id_ok"] = win.values["Device ID"].toolTip() == info.device_id
            app.quit()

        QTimer.singleShot(300, check)
        app.exec()
        ok = all(state.get(k) for k in ("visible", "count_ok", "id_ok"))
        print(
            f"GUI_SMOKE_{'OK' if ok else 'FAILED'} version={info.version} id={info.device_id[:12]} paired={info.paired_devices}"
        )
        return 0 if ok else 1
    return int(app.exec())


if __name__ == "__main__":
    sys.exit(main())
