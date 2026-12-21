import os
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from netbridge.clipboard.monitor import QtClipboardMonitor, detect_clipboard_environment
from netbridge.clipboard.sync import ClipboardError, ClipboardSyncManager, is_sensitive_text
from netbridge.db.clipboard import ClipboardStore
from netbridge.db.database import Database
from netbridge.security import identity as idm


def test_sensitive_content_detection_and_size_limit(tmp_path):
    db = Database(tmp_path / "cb.db")
    store = ClipboardStore(db)
    mgr = ClipboardSyncManager("a" * 64, store=store, max_bytes=1024, block_sensitive=True)

    for secret in (
        "-----BEGIN PRIVATE KEY-----\nMIIE...\n-----END PRIVATE KEY-----",
        "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0In0.signature12345",
        "token=ghp_1234567890abcdef1234567890abcdef1234",
        "password=SuperSecretValue123",
    ):
        assert is_sensitive_text(secret)[0] is True
        assert mgr.prepare_outgoing(secret, manual=False) is None
        with pytest.raises(ClipboardError, match="sensitive content blocked"):
            mgr.prepare_outgoing(secret, manual=True)

    # OS hint blocks even innocent-looking text
    assert mgr.prepare_outgoing("492817", sensitive_hint=True, manual=False) is None
    with pytest.raises(ClipboardError, match="sensitive"):
        mgr.prepare_outgoing("492817", sensitive_hint=True, manual=True)

    # Oversized text rejected
    big = "x" * 2048
    assert mgr.prepare_outgoing(big, manual=False) is None
    with pytest.raises(ClipboardError, match="exceeds"):
        mgr.prepare_outgoing(big, manual=True)

    # Nothing sensitive entered plaintext history
    assert store.list() == []
    db.close()


def test_loop_and_duplicate_prevention_two_managers(tmp_path):
    t = [100.0]
    a_id, b_id = "1" * 64, "2" * 64
    db_a = Database(tmp_path / "a.db")
    db_b = Database(tmp_path / "b.db")
    mgr_a = ClipboardSyncManager(a_id, store=ClipboardStore(db_a), suppress_ttl=10.0, clock=lambda: t[0])
    mgr_b = ClipboardSyncManager(b_id, store=ClipboardStore(db_b), suppress_ttl=10.0, clock=lambda: t[0])

    # 1. A copies "hello" and sends to B
    msg_a = mgr_a.prepare_outgoing("hello", manual=False)
    assert msg_a is not None
    # Duplicate auto-sync of same text on A is ignored
    assert mgr_a.prepare_outgoing("hello", manual=False) is None

    # 2. B receives and applies "hello"
    applied_b = mgr_b.handle_incoming(a_id, msg_a, allowed=True)
    assert applied_b is not None and applied_b["text"] == "hello"

    # 3. B's OS monitor fires for "hello" -> loop guard suppresses re-broadcast back to A
    assert mgr_b.prepare_outgoing("hello", manual=False) is None

    # 4. Self-originated message reflected back to A is dropped
    assert mgr_a.handle_incoming(b_id, msg_a, allowed=True) is None

    # 5. Replay of same content_id to B is dropped
    assert mgr_b.handle_incoming(a_id, msg_a, allowed=True) is None

    # 6. Tampered sha256 or denied permission is rejected
    bad_hash = {**msg_a, "content_id": "11111111-1111-1111-1111-111111111111", "sha256": "0" * 64}
    assert mgr_b.handle_incoming(a_id, bad_hash, allowed=True) is None
    msg_a2 = mgr_a.prepare_outgoing("second note", manual=True)
    assert msg_a2 is not None
    assert mgr_b.handle_incoming(a_id, msg_a2, allowed=False) is None

    db_a.close()
    db_b.close()


def test_clipboard_store_bounded_retention(tmp_path):
    db = Database(tmp_path / "c.db")
    store = ClipboardStore(db, max_entries=3)
    for i in range(5):
        store.add(f"item-{i}", "send")
    rows = store.list()
    assert [r["text"] for r in rows] == ["item-4", "item-3", "item-2"]
    assert store.clear() == 3
    assert store.list() == []
    db.close()


def test_clipboard_environment_detection():
    assert detect_clipboard_environment(env={"XDG_SESSION_TYPE": "wayland"}, platform="linux")["backend"] == "linux-wayland"
    assert detect_clipboard_environment(env={"DISPLAY": ":0"}, platform="linux")["backend"] == "linux-x11"
    assert detect_clipboard_environment(env={}, platform="win32")["backend"] == "windows"
    assert detect_clipboard_environment(env={}, platform="linux")["backend"] == "headless"


def test_live_desktop_service_clipboard_sync_and_ui(tmp_path):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from netbridge.core.service import DesktopService
    from netbridge.ui.app import MainWindow, load_info

    app = QApplication.instance() or QApplication([])
    assert app is not None

    def pump(ms: int = 30) -> None:
        end = time.monotonic() + ms / 1000.0
        while time.monotonic() < end:
            app.processEvents()
            time.sleep(0.005)

    svc_a = DesktopService(tmp_path / "a", "A", enable_mdns=False, listen_host="127.0.0.1", listen_port=0, udp_port=0)
    svc_b = DesktopService(tmp_path / "b", "B", enable_mdns=False, listen_host="127.0.0.1", listen_port=0, udp_port=0)
    svc_a.devices.add({"name": "B", "os": "linux"}, svc_b.identity.cert_pem)
    svc_b.devices.add({"name": "A", "os": "linux"}, svc_a.identity.cert_pem)
    svc_a.node.trust(svc_b.identity.cert_pem)
    svc_b.node.trust(svc_a.identity.cert_pem)

    # Clipboard permission starts OFF by default -> manual send raises ClipboardError
    with pytest.raises(ClipboardError, match="disabled"):
        svc_b.send_clipboard("hello", target_fp=svc_a.identity.device_id, manual=True)

    # Enable clipboard permission on both sides
    svc_a.devices.set_permission(svc_b.identity.device_id, "clipboard", True)
    svc_b.devices.set_permission(svc_a.identity.device_id, "clipboard", True)

    received: list[str] = []
    svc_a.clipboard_received.connect(lambda item: received.append(item["text"]))

    svc_a.start()
    svc_b.start()
    win_a = MainWindow(load_info(tmp_path / "a", "A"), service=svc_a, enable_tray=False, enable_notifications=False)
    try:
        # QtClipboardMonitor suppresses echo when writing programmatically
        mon = QtClipboardMonitor()
        emitted: list[str] = []
        mon.local_changed.connect(lambda txt, _s: emitted.append(txt))
        mon.write_text("from-remote-suppressed")
        pump(30)
        assert emitted == []

        # Live send over TLS from B -> A
        svc_b.send_clipboard(
            "Copy on B, paste on A!",
            target_fp=svc_a.identity.device_id,
            manual=True,
            host="127.0.0.1",
            port=svc_a.tcp_port,
        )
        deadline = time.monotonic() + 8.0
        while not received and time.monotonic() < deadline:
            pump(20)
        assert received == ["Copy on B, paste on A!"]

        # Verify ClipboardPage shows received entry
        win_a.switch_page(3)
        assert win_a.clipboard_page.history_table.rowCount() >= 1
        assert "Copy on B, paste on A!" in win_a.clipboard_page.history_table.item(0, 3).text()

        # Verify permission revocation on A blocks incoming clipboard_push
        svc_a.devices.set_permission(svc_b.identity.device_id, "clipboard", False)
        svc_b.send_clipboard(
            "Blocked update",
            target_fp=svc_a.identity.device_id,
            manual=True,
            host="127.0.0.1",
            port=svc_a.tcp_port,
        )
        pump(200)
        assert received == ["Copy on B, paste on A!"]
    finally:
        win_a.close()
        svc_b.stop()
        svc_a.stop()


def test_cli_clipboard_end_to_end(tmp_path):
    from test_cli_e2e import Reader, cli, pair_via_cli, spawn, stop

    da, db = tmp_path / "ca", tmp_path / "cb"
    ida = pair_via_cli(da, db)
    idb = cli(db, "B", "id").stdout.strip()

    # Enable clipboard permission on both ends
    assert "OK" in cli(da, "A", "perm", idb[:10], "clipboard", "on").stdout
    assert "OK" in cli(db, "B", "perm", ida[:10], "clipboard", "on").stdout

    srv = spawn(
        da,
        "A",
        "listen",
        "--host",
        "127.0.0.1",
        "--no-mdns",
        "--udp-port",
        "0",
        "--udp-target",
        "127.0.0.1:9",
        "--duration",
        "30",
    )
    rs = Reader(srv)
    port = rs.wait_for(r"LISTENING (\d+)").group(1)
    res = cli(db, "B", "clipboard", "send", "127.0.0.1", port, ida, "CLI clipboard note")
    assert "CLIPBOARD_SENT" in res.stdout, res.stdout + res.stderr
    rs.wait_for(r"CLIPBOARD \d+ CLI clipboard note")
    stop(srv)

    hist = cli(da, "A", "clipboard", "history").stdout
    assert "receive" in hist and "CLI clipboard note" in hist
    assert "CLEARED" in cli(da, "A", "clipboard", "clear").stdout


def test_android_clipboard_helper_respects_official_apis():
    kt_path = Path(__file__).resolve().parents[2] / "android/app/src/main/java/org/netbridge/app/clipboard/ClipboardSyncHelper.kt"
    txt = kt_path.read_text(encoding="utf-8")
    assert "ClipboardManager" in txt
    assert "EXTRA_IS_SENSITIVE" in txt
    assert "AccessibilityService" not in txt
