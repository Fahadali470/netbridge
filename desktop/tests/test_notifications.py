import asyncio
import os
import shutil
import ssl
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from netbridge.db.database import Database
from netbridge.db.settings import SettingsStore
from netbridge.net.node import Node
from netbridge.net.session import SessionClosed
from netbridge.platform.notifications import NOTIFICATION_EVENTS, DesktopNotifier, NotificationCenter
from netbridge.security import identity as idm


def test_notification_center_per_event_preferences(tmp_path):
    db = Database(tmp_path / "notif.db")
    st = SettingsStore(db)
    sent: list[tuple[str, str]] = []
    notifier = DesktopNotifier(enabled=True, tray_fallback=lambda t, b: sent.append((t, b)), platform_override="other")
    center = NotificationCenter(notifier, st)

    # All core event keys exist and default to enabled
    expected_keys = {
        "new_device",
        "pairing_request",
        "device_disconnected",
        "device_reconnected",
        "transfer_done",
        "transfer_failed",
        "clipboard_synced",
        "security_alert",
    }
    assert expected_keys <= set(NOTIFICATION_EVENTS)
    assert all(st.notification_event_prefs()[k] for k in expected_keys)

    assert center.dispatch("transfer_done", "Done", "file.txt")
    assert len(sent) == 1

    # Disable single event -> suppressed while others still deliver
    st.set_notification_event_pref("transfer_done", False)
    assert not center.dispatch("transfer_done", "Done", "file2.txt")
    assert len(sent) == 1
    assert center.dispatch("security_alert", "Security", "Untrusted peer", urgency="critical")
    assert len(sent) == 2

    # Master toggle off suppresses everything
    st.set("notifications_enabled", "0")
    assert not center.dispatch("security_alert", "Security", "Should not fire")
    assert len(sent) == 2

    with pytest.raises(ValueError):
        st.set_notification_event_pref("nonexistent_event", True)
    db.close()


def test_windows_and_linux_native_notifier(monkeypatch):
    cmds: list[list[str]] = []

    monkeypatch.setattr(shutil, "which", lambda n: "C:\\Windows\\System32\\powershell.exe" if n == "powershell" else None)
    win_notifier = DesktopNotifier(
        enabled=True,
        runner=lambda c: (cmds.append(c), 0)[1],
        platform_override="win32",
    )
    assert win_notifier.notify("NetBridge <Alert>", "Peer 'Phone' connected")
    assert cmds and "powershell" in cmds[0][0].lower()
    script = cmds[0][-1]
    assert "ToastNotificationManager" in script and "NetBridge &lt;Alert&gt;" in script

    cmds.clear()
    monkeypatch.setattr(shutil, "which", lambda n: "/usr/bin/notify-send" if n == "notify-send" else None)
    lin_notifier = DesktopNotifier(
        enabled=True,
        runner=lambda c: (cmds.append(c), 0)[1],
        platform_override="linux",
    )
    assert lin_notifier.notify("Security", "Blocked peer", urgency="critical")
    assert cmds and cmds[0][0] == "/usr/bin/notify-send" and "--urgency=critical" in cmds[0]


def test_node_emits_security_alert_on_blocked_peer(tmp_path):
    async def go():
        a = idm.load_or_create(tmp_path / "a", "A")
        c = idm.load_or_create(tmp_path / "c", "C")
        alerts: list[tuple[str, str]] = []
        na = Node(a, "A")
        na.trust(c.cert_pem)
        na.block(c.device_id)
        na.on_security_alert = lambda kind, detail: alerts.append((kind, detail))
        port = await na.start("127.0.0.1")
        nc = Node(c, "C")
        try:
            with pytest.raises((ssl.SSLError, ConnectionError, SessionClosed, OSError)):
                s = await nc.connect("127.0.0.1", port, a.cert_pem)
                await s.recv(2)
            await asyncio.sleep(0.05)
        finally:
            await na.stop()
        assert alerts and alerts[0][0] == "untrusted_connection"

    asyncio.run(go())


def test_settings_ui_notification_preferences_and_dispatch(tmp_path):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from netbridge.core.service import DesktopService
    from netbridge.ui.app import MainWindow, load_info

    app = QApplication.instance() or QApplication([])
    assert app is not None

    svc = DesktopService(tmp_path / "ui", "Host", enable_network=False)
    svc.start()
    win = MainWindow(load_info(tmp_path / "ui", "Host"), service=svc, enable_tray=False, enable_notifications=True)
    dispatched: list[tuple[str, str]] = []
    win.notifier._platform = "other"
    win.notifier.tray_fallback = lambda t, b: dispatched.append((t, b))
    try:
        win.switch_page(6)
        sp = win.settings_page
        assert set(sp.notify_event_checks) == set(NOTIFICATION_EVENTS)
        sp.notify_event_checks["clipboard_synced"].setChecked(False)
        assert svc.settings.is_notification_event_enabled("clipboard_synced") is False

        win._on_notify("clipboard_synced", "Clipboard", "Suppressed", "low")
        assert dispatched == []
        win._on_notify("transfer_done", "Transfer", "Completed", "normal")
        assert dispatched == [("Transfer", "Completed")]
    finally:
        win.close()
        svc.stop()


def test_android_notification_channels_and_permission_helper():
    kt = (
        Path(__file__).resolve().parents[2]
        / "android/app/src/main/java/org/netbridge/app/notifications/NetBridgeNotifications.kt"
    ).read_text(encoding="utf-8")
    assert "NotificationChannel" in kt
    assert "POST_NOTIFICATIONS" in kt
    for ch in ("CHANNEL_DEVICES", "CHANNEL_TRANSFERS", "CHANNEL_CLIPBOARD", "CHANNEL_SECURITY"):
        assert ch in kt
