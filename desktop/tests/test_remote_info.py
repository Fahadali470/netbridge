import os
import time
import uuid

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from netbridge.core.remote_info import (
    INFO_FIELDS,
    RemoteInfoError,
    build_info_request,
    build_notify_payload,
    process_info_request,
    validate_incoming_notify,
)
from netbridge.db.database import Database
from netbridge.db.settings import SettingsStore


def test_info_allowlist_denies_shell_and_control_requests(tmp_path):
    prefs = {k: True for k in INFO_FIELDS}
    net = {"hostname": "kali", "primary_ip": "192.168.1.10", "local_up": True, "internet_up": False, "network_state": "local_only"}

    # Disallowed fields (e.g. shell execution / remote control) are always rejected
    for bad_field in ("shell", "exec", "command", "run_script", "mouse_click", "filesystem_read"):
        with pytest.raises(RemoteInfoError):
            build_info_request([bad_field])
        resp = process_info_request(
            {"request_id": str(uuid.uuid4()), "fields": [bad_field]},
            allowed=True,
            sharing_prefs=prefs,
            device_name="Kali",
            storage_dir=tmp_path,
            network_snapshot=net,
        )
        assert resp["ok"] is False and resp["error"] == "unsupported_field"

    # Extra keys like {"cmd": "id"} are also rejected
    resp_extra = process_info_request(
        {"request_id": str(uuid.uuid4()), "fields": ["name"], "cmd": "id"},
        allowed=True,
        sharing_prefs=prefs,
        device_name="Kali",
        storage_dir=tmp_path,
        network_snapshot=net,
    )
    assert resp_extra["ok"] is False and resp_extra["error"] == "unsupported_field"


def test_info_permission_and_sharing_preferences_enforced(tmp_path):
    req = build_info_request()
    net = {"hostname": "kali", "primary_ip": "192.168.1.10", "local_up": True, "internet_up": None, "network_state": "local_network_up"}

    # 1. Peer without info permission is denied completely
    denied = process_info_request(
        req,
        allowed=False,
        sharing_prefs={k: True for k in INFO_FIELDS},
        device_name="Kali",
        storage_dir=tmp_path,
        network_snapshot=net,
    )
    assert denied["ok"] is False and denied["error"] == "not_permitted" and "info" not in denied

    # 2. Partial sharing preferences filter out disabled fields
    partial_prefs = {"battery": False, "storage": True, "os": False, "name": True, "app_version": True, "connectivity": True}
    ok_resp = process_info_request(
        req,
        allowed=True,
        sharing_prefs=partial_prefs,
        device_name="Kali",
        storage_dir=tmp_path,
        network_snapshot=net,
    )
    assert ok_resp["ok"] is True
    assert set(ok_resp["info"].keys()) == {"storage", "name", "app_version", "protocol_version", "connectivity"}
    assert set(ok_resp["denied_fields"]) == {"battery", "os"}
    assert ok_resp["info"]["name"] == "Kali"
    assert ok_resp["info"]["storage"]["total_bytes"] > 0

    # 3. All fields disabled returns sharing_disabled
    none_resp = process_info_request(
        req,
        allowed=True,
        sharing_prefs={k: False for k in INFO_FIELDS},
        device_name="Kali",
        storage_dir=tmp_path,
        network_snapshot=net,
    )
    assert none_resp["ok"] is False and none_resp["error"] == "sharing_disabled"

    # 4. SettingsStore persistence for sharing prefs & remote notify
    db = Database(tmp_path / "s.db")
    st = SettingsStore(db)
    assert all(st.info_sharing_prefs().values())
    st.set_info_sharing_pref("battery", False)
    assert st.info_sharing_prefs()["battery"] is False
    assert st.allow_remote_notify() is True
    st.set_allow_remote_notify(False)
    assert st.allow_remote_notify() is False
    db.close()


def test_notify_validation_and_permission():
    payload = build_notify_payload("Build Complete", "Tests passed on Desktop", "normal")
    assert validate_incoming_notify(payload, allowed=True)["title"] == "Build Complete"
    assert validate_incoming_notify(payload, allowed=False) is None
    assert validate_incoming_notify({"notify_id": "bad", "title": "x", "body": "y"}, allowed=True) is None
    with pytest.raises(RemoteInfoError):
        build_notify_payload("", "body")


def test_live_desktop_service_remote_info_notify_and_ui(tmp_path):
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

    svc_a = DesktopService(tmp_path / "a", "HostA", enable_mdns=False, listen_host="127.0.0.1", listen_port=0, udp_port=0)
    svc_b = DesktopService(tmp_path / "b", "HostB", enable_mdns=False, listen_host="127.0.0.1", listen_port=0, udp_port=0)
    svc_a.devices.add({"name": "HostB", "os": "linux"}, svc_b.identity.cert_pem)
    svc_b.devices.add({"name": "HostA", "os": "linux"}, svc_a.identity.cert_pem)
    svc_a.node.trust(svc_b.identity.cert_pem)
    svc_b.node.trust(svc_a.identity.cert_pem)

    notes: list[dict] = []
    svc_a.remote_notification_received.connect(lambda _fp, item: notes.append(item))

    svc_a.start()
    svc_b.start()
    win_b = MainWindow(load_info(tmp_path / "b", "HostB"), service=svc_b, enable_tray=False, enable_notifications=False)
    try:
        # By default, info permission is OFF -> request is denied cleanly
        fut1 = svc_b.request_device_info(svc_a.identity.device_id, host="127.0.0.1", port=svc_a.tcp_port)
        assert fut1 is not None
        resp_denied = fut1.result(timeout=8)
        assert resp_denied["ok"] is False and resp_denied["error"] == "not_permitted"

        # Enable info on A for B, disable battery sharing locally on A
        svc_a.devices.set_permission(svc_b.identity.device_id, "info", True)
        svc_a.settings.set_info_sharing_pref("battery", False)

        win_b.switch_page(1)  # DevicesPage
        win_b.devices_page.fetch_info_btn.setEnabled(True)
        fut2 = svc_b.request_device_info(svc_a.identity.device_id, host="127.0.0.1", port=svc_a.tcp_port)
        assert fut2 is not None
        resp_ok = fut2.result(timeout=8)
        pump(30)
        assert resp_ok["ok"] is True
        assert resp_ok["info"]["name"] == "HostA"
        assert "battery" in resp_ok["denied_fields"] and "battery" not in resp_ok["info"]
        assert "HostA" in win_b.devices_page.remote_info_label.text()

        # Send notification B -> A (notifications permission is ON by default)
        fut_n = svc_b.send_peer_notification(
            svc_a.identity.device_id,
            "Sync Ready",
            "Transfer finished",
            host="127.0.0.1",
            port=svc_a.tcp_port,
        )
        assert fut_n is not None
        fut_n.result(timeout=8)
        deadline = time.monotonic() + 5.0
        while not notes and time.monotonic() < deadline:
            pump(20)
        assert notes and notes[0]["title"] == "Sync Ready"

        # Revoke notifications on A -> incoming notify is ignored
        svc_a.devices.set_permission(svc_b.identity.device_id, "notifications", False)
        svc_b.send_peer_notification(
            svc_a.identity.device_id,
            "Blocked Alert",
            "Should not arrive",
            host="127.0.0.1",
            port=svc_a.tcp_port,
        ).result(timeout=8)
        pump(150)
        assert len(notes) == 1
    finally:
        win_b.close()
        svc_b.stop()
        svc_a.stop()


def test_cli_remote_info_and_notify_e2e(tmp_path):
    from test_cli_e2e import Reader, cli, pair_via_cli, spawn, stop

    da, db = tmp_path / "ra", tmp_path / "rb"
    ida = pair_via_cli(da, db)
    idb = cli(db, "B", "id").stdout.strip()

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

    # Denied by default
    r_denied = cli(db, "B", "info", "127.0.0.1", port, ida)
    assert r_denied.returncode == 1 and "INFO_DENIED not_permitted" in r_denied.stdout

    # Grant info permission and retry
    assert "OK" in cli(da, "A", "perm", idb[:10], "info", "on").stdout
    r_ok = cli(db, "B", "info", "127.0.0.1", port, ida)
    assert r_ok.returncode == 0 and "INFO_OK" in r_ok.stdout and '"name":"A"' in r_ok.stdout

    # Send notification
    r_not = cli(db, "B", "notify", "127.0.0.1", port, ida, "Hello", "From CLI")
    assert r_not.returncode == 0 and "NOTIFY_SENT Hello" in r_not.stdout
    rs.wait_for(r"NOTIFY normal Hello: From CLI")
    stop(srv)
