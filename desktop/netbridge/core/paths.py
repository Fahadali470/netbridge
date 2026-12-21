"""Where NetBridge keeps its data on each OS."""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from pathlib import Path


def default_data_dir(
    env: Mapping[str, str] | None = None, platform: str | None = None, home: Path | None = None
) -> Path:
    """NETBRIDGE_HOME wins. An existing ~/.netbridge (used by the first CLI builds) is kept.
    Otherwise: %APPDATA%\\NetBridge on Windows, $XDG_DATA_HOME/netbridge (or ~/.local/share/netbridge) elsewhere."""
    env = os.environ if env is None else env
    platform = sys.platform if platform is None else platform
    home = Path.home() if home is None else home
    if env.get("NETBRIDGE_HOME"):
        return Path(env["NETBRIDGE_HOME"]).expanduser()
    legacy = home / ".netbridge"
    if legacy.exists():
        return legacy
    if platform.startswith("win"):
        return Path(env.get("APPDATA") or home / "AppData" / "Roaming") / "NetBridge"
    return Path(env.get("XDG_DATA_HOME") or home / ".local" / "share") / "netbridge"


def default_config_dir(
    env: Mapping[str, str] | None = None, platform: str | None = None, home: Path | None = None
) -> Path:
    """Where NetBridge keeps desktop config/autostart metadata on each OS."""
    env = os.environ if env is None else env
    platform = sys.platform if platform is None else platform
    home = Path.home() if home is None else home
    if env.get("NETBRIDGE_HOME"):
        return Path(env["NETBRIDGE_HOME"]).expanduser()
    if platform.startswith("win"):
        return Path(env.get("APPDATA") or home / "AppData" / "Roaming") / "NetBridge"
    return Path(env.get("XDG_CONFIG_HOME") or home / ".config") / "netbridge"
