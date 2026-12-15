import os
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("PySide6")

from netbridge import __version__
from netbridge.db.database import Database
from netbridge.db.devices import DeviceStore
from netbridge.security import identity as idm
from netbridge.ui.app import load_info

ROOT = Path(__file__).resolve().parents[1]
ENV = {**os.environ, "PYTHONPATH": str(ROOT), "QT_QPA_PLATFORM": "offscreen"}


def run_gui(*args):
    return subprocess.run(
        [sys.executable, "-m", "netbridge", *args], capture_output=True, text=True, env=ENV, timeout=60
    )


def test_version_flag():
    r = run_gui("--version")
    assert r.returncode == 0 and r.stdout.strip() == f"NetBridge {__version__}"


def test_smoke_start_creates_identity_and_is_stable(tmp_path):
    r1 = run_gui("--smoke-test", "--data-dir", str(tmp_path), "--name", "Test PC")
    assert r1.returncode == 0, r1.stdout + r1.stderr
    assert "GUI_SMOKE_OK" in r1.stdout and f"version={__version__}" in r1.stdout and "paired=0" in r1.stdout
    assert (tmp_path / "identity.crt").exists() and (tmp_path / "netbridge.db").exists()
    r2 = run_gui("--smoke-test", "--data-dir", str(tmp_path))
    assert r1.stdout.split("id=")[1].split()[0] == r2.stdout.split("id=")[1].split()[0]  # same identity on 2nd start


def test_window_shows_real_paired_count(tmp_path):
    peer = idm.load_or_create(tmp_path / "peer", "p")
    db = Database(tmp_path / "netbridge.db")
    DeviceStore(db).add({"name": "Phone"}, peer.cert_pem)
    db.close()
    assert load_info(tmp_path, "X").paired_devices == 1
    r = run_gui("--smoke-test", "--data-dir", str(tmp_path))
    assert r.returncode == 0 and "paired=1" in r.stdout, r.stdout + r.stderr


def test_missing_pyside_gives_clear_message(tmp_path):
    # simulate a machine without PySide6 by blocking the import
    code = "import sys; sys.modules['PySide6'] = None; sys.argv=['netbridge']; from netbridge.__main__ import _run; sys.exit(_run())"
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=ENV, timeout=60)
    assert r.returncode == 2 and "pip install PySide6-Essentials" in r.stderr
