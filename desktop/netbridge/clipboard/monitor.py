"""Desktop clipboard monitor adapter (Windows & Linux X11/Wayland)."""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping

from PySide6.QtCore import QMimeData, QObject, Signal
from PySide6.QtGui import QClipboard
from PySide6.QtWidgets import QApplication


def detect_clipboard_environment(
    env: Mapping[str, str] | None = None,
    platform: str | None = None,
) -> dict[str, str]:
    """Describe the active desktop clipboard backend and Wayland/X11 behavior."""
    env = os.environ if env is None else env
    plat = sys.platform if platform is None else platform
    if plat.startswith("win"):
        return {
            "backend": "windows",
            "mode": "automatic",
            "note": "Windows clipboard notifications work automatically in the background.",
        }
    session_type = env.get("XDG_SESSION_TYPE", "").lower()
    if session_type == "wayland" or env.get("WAYLAND_DISPLAY"):
        return {
            "backend": "linux-wayland",
            "mode": "focus-or-manual",
            "note": "Wayland restricts background clipboard reads when unfocused; manual send and focused sync remain active.",
        }
    if env.get("DISPLAY") or session_type == "x11":
        return {
            "backend": "linux-x11",
            "mode": "automatic",
            "note": "X11 supports automatic background clipboard monitoring via QClipboard.",
        }
    return {
        "backend": "headless",
        "mode": "manual",
        "note": "No graphical display detected; manual and programmatic clipboard sync only.",
    }


def _has_sensitive_mime_hint(mime: QMimeData | None) -> bool:
    if mime is None:
        return False
    for fmt in ("x-kde-passwordManagerHint", "application/x-nspasteboard-concealed-type"):
        if mime.hasFormat(fmt):
            raw = bytes(mime.data(fmt)).strip().lower()
            if raw in (b"", b"secret", b"true", b"1"):
                return True
    return False


class QtClipboardMonitor(QObject):
    """Wraps QClipboard with echo suppression during programmatic writes."""

    local_changed = Signal(str, bool)  # text, sensitive_hint

    def __init__(self, clipboard: QClipboard | None = None, parent: QObject | None = None):
        super().__init__(parent)
        self._clipboard = clipboard if clipboard is not None else QApplication.clipboard()
        self._writing = False
        if self._clipboard is not None:
            self._clipboard.dataChanged.connect(self._on_data_changed)

    def read_text(self) -> tuple[str, bool]:
        if self._clipboard is None:
            return "", False
        mime = self._clipboard.mimeData()
        sensitive = _has_sensitive_mime_hint(mime)
        return self._clipboard.text() or "", sensitive

    def write_text(self, text: str) -> None:
        if self._clipboard is None:
            return
        self._writing = True
        try:
            self._clipboard.setText(text)
        finally:
            self._writing = False

    def _on_data_changed(self) -> None:
        if self._writing:
            return
        text, sensitive = self.read_text()
        if text:
            self.local_changed.emit(text, sensitive)
