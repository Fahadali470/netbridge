"""Cross-platform desktop native notifications & per-event notification center."""

from __future__ import annotations

import logging
import shutil
import subprocess
import sys
from collections.abc import Callable
from typing import TYPE_CHECKING
from xml.sax.saxutils import escape

if TYPE_CHECKING:
    from netbridge.db.settings import SettingsStore

log = logging.getLogger("netbridge.notify")

NOTIFICATION_EVENTS: dict[str, str] = {
    "new_device": "New device detected",
    "pairing_request": "Pairing request received",
    "device_disconnected": "Device disconnected",
    "device_reconnected": "Device reconnected",
    "transfer_done": "Transfer completed",
    "transfer_failed": "Transfer failed",
    "clipboard_synced": "Clipboard synchronized",
    "security_alert": "Security alerts",
    "remote_alert": "Peer alerts",
}


class DesktopNotifier:
    """Sends OS desktop notifications (freedesktop on Linux, Toast on Windows, tray fallback)."""

    def __init__(
        self,
        *,
        enabled: bool = True,
        tray_fallback: Callable[[str, str], None] | None = None,
        runner: Callable[[list[str]], int] | None = None,
        platform_override: str | None = None,
    ):
        self.enabled = enabled
        self.tray_fallback = tray_fallback
        self._runner = runner or self._default_run
        self._platform = platform_override

    @staticmethod
    def _default_run(cmd: list[str]) -> int:
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=3, check=False)
            return proc.returncode
        except (OSError, subprocess.SubprocessError):
            return 1

    @staticmethod
    def _windows_toast_script(title: str, body: str) -> str:
        t_xml = escape(title).replace("'", "''")
        b_xml = escape(body).replace("'", "''")
        return (
            "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null;"
            "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] > $null;"
            "$xml = New-Object Windows.Data.Xml.Dom.XmlDocument;"
            f"$xml.LoadXml('<toast><visual><binding template=\"ToastGeneric\"><text>{t_xml}</text><text>{b_xml}</text></binding></visual></toast>');"
            "$toast = [Windows.UI.Notifications.ToastNotification]::new($xml);"
            "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('NetBridge').Show($toast)"
        )

    def notify(self, title: str, body: str, *, urgency: str = "normal") -> bool:
        if not self.enabled:
            return False
        plat = self._platform or sys.platform
        if plat.startswith("linux"):
            notify_send = shutil.which("notify-send")
            if notify_send:
                urg = urgency if urgency in ("low", "normal", "critical") else "normal"
                rc = self._runner([notify_send, "--app-name=NetBridge", f"--urgency={urg}", title, body])
                if rc == 0:
                    return True
            gdbus = shutil.which("gdbus")
            if gdbus:
                rc = self._runner(
                    [
                        gdbus,
                        "call",
                        "--session",
                        "--dest=org.freedesktop.Notifications",
                        "--object-path=/org/freedesktop/Notifications",
                        "--method=org.freedesktop.Notifications.Notify",
                        "NetBridge",
                        "0",
                        "",
                        title,
                        body,
                        "[]",
                        "{}",
                        "5000",
                    ]
                )
                if rc == 0:
                    return True
        elif plat.startswith("win"):
            ps = shutil.which("powershell") or shutil.which("powershell.exe")
            if ps:
                rc = self._runner(
                    [ps, "-NoProfile", "-NonInteractive", "-Command", self._windows_toast_script(title, body)]
                )
                if rc == 0:
                    return True
        if self.tray_fallback is not None:
            try:
                self.tray_fallback(title, body)
                return True
            except Exception as e:
                log.debug("tray fallback notification failed: %s", e)
        return False


class NotificationCenter:
    """Applies per-event preferences from SettingsStore before dispatching to DesktopNotifier."""

    def __init__(self, notifier: DesktopNotifier, settings: SettingsStore):
        self.notifier = notifier
        self.settings = settings

    def dispatch(self, event_key: str, title: str, body: str, *, urgency: str = "normal") -> bool:
        if not self.notifier.enabled:
            return False
        if not self.settings.is_notification_event_enabled(event_key):
            return False
        return self.notifier.notify(title, body, urgency=urgency)
