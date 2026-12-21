"""Desktop autostart management (XDG autostart on Linux)."""

from __future__ import annotations

import os
import shlex
import sys
from collections.abc import Mapping
from pathlib import Path


def linux_autostart_file(env: Mapping[str, str] | None = None, home: Path | None = None) -> Path:
    env = os.environ if env is None else env
    home = Path.home() if home is None else home
    cfg = Path(env.get("XDG_CONFIG_HOME") or home / ".config").expanduser()
    return cfg / "autostart" / "netbridge.desktop"


def render_desktop_entry(exec_cmd: str | None = None) -> str:
    if exec_cmd is None:
        if getattr(sys, "frozen", False):
            exec_cmd = shlex.quote(sys.executable)
        else:
            exec_cmd = f"{shlex.quote(sys.executable)} -m netbridge"
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=NetBridge\n"
        "Comment=Offline-first local network device ecosystem\n"
        f"Exec={exec_cmd}\n"
        "Terminal=false\n"
        "Categories=Network;Utility;\n"
        "X-GNOME-Autostart-enabled=true\n"
    )


def windows_run_command(executable: str | None = None) -> str:
    executable = executable or sys.executable
    if getattr(sys, "frozen", False):
        return f'"{executable}"'
    return f'"{executable}" -m netbridge'


def is_autostart_enabled(
    *,
    env: Mapping[str, str] | None = None,
    platform: str | None = None,
    home: Path | None = None,
) -> bool:
    plat = sys.platform if platform is None else platform
    if plat.startswith("linux"):
        return linux_autostart_file(env=env, home=home).is_file()
    if plat.startswith("win"):
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run") as key:
                winreg.QueryValueEx(key, "NetBridge")
                return True
        except (ImportError, FileNotFoundError, OSError):
            return False
    return False


def set_autostart_enabled(
    enabled: bool,
    *,
    env: Mapping[str, str] | None = None,
    platform: str | None = None,
    home: Path | None = None,
    exec_cmd: str | None = None,
) -> bool:
    plat = sys.platform if platform is None else platform
    if not plat.startswith("linux"):
        if not plat.startswith("win"):
            return False
        try:
            import winreg

            path = r"Software\Microsoft\Windows\CurrentVersion\Run"
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, path) as key:
                if enabled:
                    winreg.SetValueEx(key, "NetBridge", 0, winreg.REG_SZ, windows_run_command(exec_cmd))
                else:
                    try:
                        winreg.DeleteValue(key, "NetBridge")
                    except FileNotFoundError:
                        pass
            return True
        except (ImportError, OSError):
            return False
    target = linux_autostart_file(env=env, home=home)
    if enabled:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(render_desktop_entry(exec_cmd), encoding="utf-8")
        return True
    target.unlink(missing_ok=True)
    return True
