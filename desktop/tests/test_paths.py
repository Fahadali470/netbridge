from pathlib import Path

from netbridge.core.paths import default_data_dir


def test_env_override_wins(tmp_path):
    assert default_data_dir({"NETBRIDGE_HOME": str(tmp_path / "x")}, "linux", tmp_path) == tmp_path / "x"


def test_legacy_dir_kept_if_it_exists(tmp_path):
    (tmp_path / ".netbridge").mkdir()
    assert default_data_dir({}, "linux", tmp_path) == tmp_path / ".netbridge"
    assert default_data_dir({}, "win32", tmp_path) == tmp_path / ".netbridge"


def test_linux_xdg_and_default(tmp_path):
    assert (
        default_data_dir({"XDG_DATA_HOME": str(tmp_path / "xdg")}, "linux", tmp_path) == tmp_path / "xdg" / "netbridge"
    )
    assert default_data_dir({}, "linux", tmp_path) == tmp_path / ".local" / "share" / "netbridge"


def test_windows_appdata(tmp_path):
    assert default_data_dir({"APPDATA": str(tmp_path / "ad")}, "win32", tmp_path) == tmp_path / "ad" / "NetBridge"
    assert default_data_dir({}, "win32", tmp_path) == Path(tmp_path / "AppData" / "Roaming" / "NetBridge")
