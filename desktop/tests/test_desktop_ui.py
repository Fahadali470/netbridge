import os
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QLabel, QMessageBox, QInputDialog

from netbridge.core.service import DesktopService
from netbridge.discovery.announce import Announce
from netbridge.security import identity as idm
from netbridge.ui.app import NAV_TITLES, MainWindow, load_info
from netbridge.ui.dialogs import IncomingTransferDialog, PairingRequestDialog, PairPeerDialog


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def _pump(ms: int = 50) -> None:
    app = QApplication.instance()
    assert app is not None
    end = time.monotonic() + ms / 1000.0
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.005)


def test_main_window_8_sections_and_device_actions(qapp, tmp_path, monkeypatch):
    # Keep startup changes inside the test profile on every host.
    from netbridge.platform import autostart

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setattr("netbridge.ui.pages.is_autostart_enabled", lambda: autostart.is_autostart_enabled(platform="linux"))
    monkeypatch.setattr(
        "netbridge.ui.pages.set_autostart_enabled",
        lambda enabled: autostart.set_autostart_enabled(enabled, platform="linux"),
    )
    peer_id = idm.load_or_create(tmp_path / "peer", "Phone")
    svc = DesktopService(tmp_path / "data", "Laptop", enable_network=False)
    fp = svc.devices.add(
        {"name": "Pixel", "os": "android", "device_type": "mobile", "app_version": "0.1.0"},
        peer_id.cert_pem,
    )
    svc.registry.seen(
        Announce(
            device_id=fp,
            name="Pixel",
            os="android",
            device_type="mobile",
            app_version="0.1.0",
            port=47832,
            hostname="pixel.local",
        ),
        "192.168.1.50",
    )
    svc.monitor.on_peer_rtt(fp, 24.5)
    svc._log_activity("transfer", "file_sent_done", device_id=fp, device_name="Pixel", detail="demo.txt")
    svc.start()
    info = load_info(tmp_path / "data", "Laptop")
    win = MainWindow(info, service=svc, enable_tray=False, enable_notifications=False)
    try:
        assert len(win.nav_buttons) == 8 and win.stack.count() == 8
        assert win.nav_buttons[0].accessibleName() == "Dashboard page"
        assert "Ctrl+1" in win.nav_buttons[0].toolTip()
        for idx, title in enumerate(NAV_TITLES):
            win.switch_page(idx)
            assert win.stack.currentIndex() == idx, title

        # Dashboard reflects real paired & online device
        win.switch_page(0)
        assert win.dashboard.values["Paired devices"].text() == "1"
        assert win.dashboard.values["Online devices"].text() == "1"
        expected_network = str(svc.local_network_info()["network_state"]).replace("_", " ").title()
        assert win.dashboard.values["Network status"].text().startswith(expected_network)

        # Devices page: details + every action
        win.switch_page(1)
        dp = win.devices_page
        assert dp.device_list.count() == 1
        assert dp.fld_hostname.text() == "pixel.local"
        assert dp.fld_endpoint.text() == "192.168.1.50:47832"
        assert dp.fld_status.text() == "Online"
        assert dp.fld_version.text() == "0.1.0"
        assert "24.5 ms" in dp.fld_quality.text()
        assert any("file_sent_done" in dp.history_list.item(i).text() for i in range(dp.history_list.count()))
        win.switch_page(4)
        assert win.network_page.topology_view.accessibleName() == "Local network device topology"
        assert len(win.network_page.topology_scene.items()) >= 5

        # Rename locally
        dp.alias_edit.setText("My Phone")
        dp.rename_btn.click()
        assert svc.devices.get(fp)["display_name"] == "My Phone"

        # Favorite
        dp.fav_btn.click()
        assert svc.devices.get(fp)["favorite"] is True

        dp.tags_edit.setText("mobile, personal")
        dp.tags_save_btn.click()
        assert svc.devices.get(fp) is not None and svc.devices.list()[fp]["tags"] == ["mobile", "personal"]
        monkeypatch.setattr(QInputDialog, "getText", lambda *a, **kw: ("Family", True))
        dp.group_create_btn.click()
        assert [g["name"] for g in svc.devices.groups(fp)] == ["Family"]

        # Permission editor
        dp.perm_editor.checks["clipboard"].setChecked(True)
        dp.perm_editor.checks["info"].setChecked(True)
        assert svc.devices.permissions(fp)["clipboard"] is True
        assert svc.devices.permissions(fp)["info"] is True

        # Block / Unblock
        dp.block_btn.click()
        assert svc.devices.get(fp)["blocked"] is True
        assert not svc.node.is_allowed(fp)
        dp.block_btn.click()
        assert svc.devices.get(fp)["blocked"] is False
        assert svc.node.is_allowed(fp)

        # Settings page: download dir + theme + autostart
        win.switch_page(6)
        assert ":focus" in QApplication.instance().styleSheet()
        sp = win.settings_page
        section_names = {label.text() for label in sp.findChildren(QLabel, "sectionTitle")}
        assert {"General", "File Transfers", "Notifications", "Privacy and Sharing", "Startup and Storage"} <= section_names
        new_dl = tmp_path / "dl"
        sp.dl_edit.setText(str(new_dl))
        sp._save_dl()
        assert svc.settings.download_dir() == new_dl
        sp.theme_combo.setCurrentIndex(1)  # light
        assert svc.settings.get("theme") == "light"
        sp.theme_combo.setCurrentIndex(sp.theme_combo.findData("system"))
        assert svc.settings.get("theme") == "system"
        assert "background: #" in QApplication.instance().styleSheet()
        sp.autostart_cb.setChecked(True)
        assert (tmp_path / "xdg" / "autostart" / "netbridge.desktop").is_file()
        sp.autostart_cb.setChecked(False)
        assert not (tmp_path / "xdg" / "autostart" / "netbridge.desktop").exists()

        # Remove device (still discovered in registry, so moves from paired to discovered)
        win.switch_page(1)
        monkeypatch.setattr(QMessageBox, "question", lambda *a, **kw: QMessageBox.StandardButton.Yes)
        dp.remove_btn.click()
        assert svc.devices.get(fp) is None
        assert dp.device_list.count() == 1 and "[Discovered]" in dp.device_list.item(0).text()
    finally:
        win.close()
        svc.stop()


def test_dialogs_pairing_and_incoming_transfer(qapp):
    dlg = PairingRequestDialog({"name": "Laptop", "os": "linux", "device_type": "desktop", "device_id": "abcd" * 16}, "123456")
    dlg.confirm_btn.click()
    assert dlg.result() == PairingRequestDialog.DialogCode.Accepted

    dlg2 = PairingRequestDialog({"name": "Laptop", "os": "linux", "device_type": "desktop", "device_id": "abcd" * 16}, "123456")
    dlg2.reject_btn.click()
    assert dlg2.result() == PairingRequestDialog.DialogCode.Rejected

    pp = PairPeerDialog("192.168.1.10", "192.168.1.20")
    emitted: list[tuple[str, int]] = []
    pp.pair_requested.connect(lambda h, p: emitted.append((h, p)))
    pp.port_spin.setValue(49000)
    pp.pair_btn.click()
    assert emitted == [("192.168.1.20", 49000)]

    inc = IncomingTransferDialog({"name": "report.pdf", "size": 4096, "peer": {"name": "Phone"}})
    assert any("report.pdf" in lbl.text() for lbl in inc.findChildren(QLabel))
    inc.accept()
    assert inc.result() == IncomingTransferDialog.DialogCode.Accepted


def test_desktop_service_live_pair_and_file_transfer(qapp, tmp_path):
    svc_a = DesktopService(tmp_path / "a", "HostA", enable_mdns=False, listen_host="127.0.0.1", listen_port=0, udp_port=0)
    svc_b = DesktopService(tmp_path / "b", "HostB", enable_mdns=False, listen_host="127.0.0.1", listen_port=0, udp_port=0)
    dl_a = tmp_path / "dl_a"
    svc_a.settings.set_download_dir(dl_a)
    svc_a.settings.set("auto_accept_files", "1")

    sas_seen: list[str] = []
    paired_msgs: list[tuple[bool, str]] = []
    listener_ports: list[int] = []

    svc_a.pairing_listener_changed.connect(lambda active, p: listener_ports.append(p) if active else None)
    svc_a.pairing_requested.connect(lambda rid, _info, sas: (sas_seen.append(sas), svc_a.resolve_prompt(rid, True)))
    svc_b.pairing_requested.connect(lambda rid, _info, sas: (sas_seen.append(sas), svc_b.resolve_prompt(rid, True)))
    svc_b.pairing_finished.connect(lambda ok, msg: paired_msgs.append((ok, msg)))

    svc_a.start()
    svc_b.start()
    try:
        svc_a.start_pairing_listener("127.0.0.1", 0)
        deadline = time.monotonic() + 5.0
        while not listener_ports and time.monotonic() < deadline:
            _pump(20)
        assert listener_ports
        svc_b.pair_with("127.0.0.1", listener_ports[0])
        deadline = time.monotonic() + 10.0
        while not paired_msgs and time.monotonic() < deadline:
            _pump(20)
        assert paired_msgs and paired_msgs[0][0] is True
        assert len(sas_seen) == 2 and sas_seen[0] == sas_seen[1]

        # Send a file from B to A through DesktopService
        src = tmp_path / "hello.txt"
        src.write_text("NetBridge GUI transfer test!", encoding="utf-8")
        svc_b.send_paths(svc_a.identity.device_id, [src], host="127.0.0.1", port=svc_a.tcp_port)
        deadline = time.monotonic() + 10.0
        while not (dl_a / "hello.txt").exists() and time.monotonic() < deadline:
            _pump(20)
        assert (dl_a / "hello.txt").read_text(encoding="utf-8") == "NetBridge GUI transfer test!"
        _pump(50)
        assert any(r["state"] == "done" and r["name"] == "hello.txt" for r in svc_a.transfers.list())
        assert any(r["state"] == "done" and r["name"] == "hello.txt" for r in svc_b.transfers.list())
    finally:
        svc_b.stop()
        svc_a.stop()


def test_file_transfer_page_drag_drop_and_history_ui(qapp, tmp_path):
    from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
    from PySide6.QtGui import QDropEvent

    peer_id = idm.load_or_create(tmp_path / "peer", "Phone")
    svc = DesktopService(tmp_path / "data", "Laptop", enable_network=False)
    fp = svc.devices.add({"name": "Phone", "os": "android"}, peer_id.cert_pem)
    svc.start()
    info = load_info(tmp_path / "data", "Laptop")
    win = MainWindow(info, service=svc, enable_tray=False, enable_notifications=False)
    try:
        win.switch_page(2)
        tp = win.transfer_page
        sent: list[tuple[str, list]] = []
        tp.service.send_paths = lambda target, paths, **kw: sent.append((target, paths))  # type: ignore[method-assign]

        f = tmp_path / "drop.txt"
        f.write_text("hi", encoding="utf-8")
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(f))])
        ev = QDropEvent(QPointF(10, 10), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        tp.drop_zone.dropEvent(ev)
        assert sent == [(fp, [f])]

        # Live transfer update updates progress bar and row
        tp.on_transfer_update(
            {
                "transfer_id": "t-1",
                "name": "drop.txt",
                "rel_path": "",
                "size": 100,
                "size_human": "100 B",
                "file_type": "Document",
                "mime_type": "text/plain",
                "direction": "send",
                "peer_id": fp,
                "state": "active",
                "bytes_done": 50,
                "speed": 50.0,
                "eta": 1.0,
                "error": "",
                "path": str(f),
                "resumable": True,
            }
        )
        assert tp.active_table.rowCount() == 1
        assert tp.active_table.item(0, 4).text() == "active"
        assert tp.transfer_feedback.text() == "Transferring: drop.txt"
        done = {
            "transfer_id": "t-1", "name": "drop.txt", "rel_path": "", "size": 100,
            "size_human": "100 B", "file_type": "Document", "mime_type": "text/plain",
            "direction": "send", "peer_id": fp, "state": "done", "bytes_done": 100,
            "speed": 50.0, "eta": None, "error": "", "path": str(f), "resumable": False,
        }
        tp.on_transfer_update(done)
        assert tp.transfer_feedback.text() == "Transfer complete: drop.txt"
        done["state"] = "failed"
        done["error"] = "peer disconnected"
        tp.on_transfer_update(done)
        assert "peer disconnected" in tp.transfer_feedback.text()
    finally:
        win.close()
        svc.stop()
