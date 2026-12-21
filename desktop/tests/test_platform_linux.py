import shutil

from pathlib import Path

from netbridge.core.paths import default_config_dir
from netbridge.platform.autostart import (
    is_autostart_enabled,
    linux_autostart_file,
    set_autostart_enabled,
    windows_run_command,
)
from netbridge.platform.firewall import windows_firewall_guidance
from netbridge.platform.notifications import DesktopNotifier


def test_default_config_dir_xdg_and_windows(tmp_path):
    assert default_config_dir(env={"XDG_CONFIG_HOME": "/tmp/xcfg"}, platform="linux") == Path("/tmp/xcfg/netbridge")
    assert str(default_config_dir(env={"APPDATA": "C:\\Users\\A\\AppData\\Roaming"}, platform="win32")).endswith("NetBridge")
    assert default_config_dir(env={"NETBRIDGE_HOME": str(tmp_path)}, platform="linux") == tmp_path


def test_linux_autostart_enable_and_disable(tmp_path):
    env = {"XDG_CONFIG_HOME": str(tmp_path)}
    assert not is_autostart_enabled(env=env, platform="linux")
    assert set_autostart_enabled(True, env=env, platform="linux", exec_cmd="/usr/bin/python3 -m netbridge")
    desktop_file = linux_autostart_file(env=env)
    assert desktop_file.is_file()
    txt = desktop_file.read_text(encoding="utf-8")
    assert "Name=NetBridge" in txt and "Exec=/usr/bin/python3 -m netbridge" in txt
    assert is_autostart_enabled(env=env, platform="linux")
    assert set_autostart_enabled(False, env=env, platform="linux")
    assert not is_autostart_enabled(env=env, platform="linux")


def test_windows_autostart_registry_and_guidance(monkeypatch):
    import sys

    values = {}

    class Registry:
        HKEY_CURRENT_USER = object()
        REG_SZ = 1

        @staticmethod
        def OpenKey(_root, _path):
            return Registry()

        CreateKey = OpenKey

        @staticmethod
        def SetValueEx(_key, name, _reserved, _kind, value):
            values[name] = value

        @staticmethod
        def QueryValueEx(_key, name):
            if name not in values:
                raise FileNotFoundError(name)
            return values[name], 1

        @staticmethod
        def DeleteValue(_key, name):
            values.pop(name)

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

    monkeypatch.setitem(sys.modules, "winreg", Registry)
    assert set_autostart_enabled(True, platform="win32", exec_cmd=r"C:\Python\python.exe")
    assert is_autostart_enabled(platform="win32")
    assert values["NetBridge"] == r'"C:\Python\python.exe" -m netbridge'
    assert set_autostart_enabled(False, platform="win32")
    assert not is_autostart_enabled(platform="win32")
    assert windows_run_command(r"C:\NetBridge\NetBridge.exe") == r'"C:\NetBridge\NetBridge.exe" -m netbridge'
    guidance = windows_firewall_guidance()
    assert "UDP 47831" in guidance and "Private networks only" in guidance


def test_desktop_notifier_linux_and_fallbacks(monkeypatch):
    calls: list[list[str]] = []

    def fake_which(name):
        if name == "notify-send":
            return "/usr/bin/notify-send"
        if name == "gdbus":
            return "/usr/bin/gdbus"
        return None

    monkeypatch.setattr(shutil, "which", fake_which)
    n = DesktopNotifier(platform_override="linux", enabled=True, runner=lambda cmd: (calls.append(cmd), 0)[1])
    assert n.notify("Hello", "World", urgency="normal")
    assert calls and calls[0][0] == "/usr/bin/notify-send"

    # Disabled notifier does nothing
    n_off = DesktopNotifier(platform_override="linux", enabled=False, runner=lambda cmd: (calls.append(cmd), 0)[1])
    assert not n_off.notify("No", "Op")
    assert len(calls) == 1

    # Fallback to gdbus if notify-send fails, then tray fallback if both fail
    tray_msgs: list[tuple[str, str]] = []
    n_tray = DesktopNotifier(
        platform_override="linux",
        enabled=True,
        tray_fallback=lambda t, b: tray_msgs.append((t, b)),
        runner=lambda cmd: (calls.append(cmd), 1)[1],
    )
    assert n_tray.notify("Title", "Body")
    assert tray_msgs == [("Title", "Body")]
