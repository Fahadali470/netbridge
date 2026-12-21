import csv
import json
import os
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from netbridge.db.activity import ActivityStore
from netbridge.db.database import Database
from netbridge.monitor import NetworkEvent
from netbridge.security import identity as idm


def test_activity_store_query_filter_sort_date_clear_export(tmp_path):
    db = Database(tmp_path / "act.db")
    store = ActivityStore(db)

    store.log("connection", "connected", device_id="d1", device_name="Alpha", ip="10.0.0.1", ts=1000)
    store.log("transfer", "file_sent_done", device_id="d1", device_name="Alpha", detail="report.pdf", ts=2000)
    store.log("clipboard", "clipboard_sent", device_id="d2", device_name="Beta", detail="42 B", ts=3000)
    store.log("pairing", "paired", device_id="d2", device_name="Beta", ts=4000)
    store.log("permission", "permission_changed", device_id="d2", device_name="Beta", detail="clipboard=on", ts=5000)
    store.log("network", "ip_changed", detail="10.0.0.1 -> 10.0.0.2", ts=6000)
    store.log("security", "untrusted_connection", detail="unknown cert", severity="warning", ts=7000)

    # Search
    assert len(store.query(search="report")) == 1
    assert len(store.query(search="Beta")) == 3

    # Category & date range filter
    assert [r["event"] for r in store.query(since=2000, until=4000, descending=False)] == [
        "file_sent_done",
        "clipboard_sent",
        "paired",
    ]
    assert [r["event"] for r in store.query(category="network")] == ["ip_changed"]
    assert [r["event"] for r in store.query(severity="warning")] == ["untrusted_connection"]

    # Sort by event ascending
    ev_sorted = [r["event"] for r in store.query(sort_by="event", descending=False)]
    assert ev_sorted == sorted(ev_sorted)

    # Export JSON & CSV
    jp = tmp_path / "out.json"
    cp = tmp_path / "out.csv"
    store.export_json(jp, category="transfer")
    store.export_csv(cp, since=5000)
    parsed_json = json.loads(jp.read_text(encoding="utf-8"))
    assert len(parsed_json) == 1 and parsed_json[0]["detail"] == "report.pdf"
    with open(cp, encoding="utf-8") as fh:
        csv_rows = list(csv.DictReader(fh))
    assert [r["event"] for r in csv_rows] == ["untrusted_connection", "ip_changed", "permission_changed"]

    # Partial clear by category, then full clear
    assert store.clear(category="network") == 1
    assert store.query(category="network") == []
    assert store.clear() == 6
    assert store.query() == []
    db.close()


def test_desktop_service_logs_all_categories_and_ui_filters(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

    from netbridge.core.service import DesktopService
    from netbridge.ui.app import MainWindow, load_info

    app = QApplication.instance() or QApplication([])
    assert app is not None

    peer_id = idm.load_or_create(tmp_path / "peer", "Phone")
    svc = DesktopService(tmp_path / "svc", "Laptop", enable_network=False)
    fp = svc.devices.add({"name": "Phone", "os": "android"}, peer_id.cert_pem)
    svc._log_activity("pairing", "paired", device_id=fp, device_name="Phone")
    svc.set_permission(fp, "clipboard", True)
    svc.set_blocked(fp, True)
    svc.set_blocked(fp, False)
    svc._on_security_alert("untrusted_connection", "blocked cert")
    svc._on_monitor_event(NetworkEvent(ts=int(time.time()), event="ip_changed", detail="192.168.1.2 -> 192.168.1.5"))
    svc.start()

    win = MainWindow(load_info(tmp_path / "svc", "Laptop"), service=svc, enable_tray=False, enable_notifications=False)
    try:
        win.switch_page(5)  # ActivityHistoryPage
        hp = win.history_page
        assert hp.table.rowCount() >= 6

        # Filter by category = permission
        idx_perm = hp.cat_combo.findData("permission")
        hp.cat_combo.setCurrentIndex(idx_perm)
        assert hp.table.rowCount() == 3  # permission_changed, blocked, unblocked

        # Search filter
        hp.cat_combo.setCurrentIndex(0)
        hp.search_edit.setText("192.168.1.5")
        assert hp.table.rowCount() == 1 and hp.table.item(0, 3).text() == "ip_changed"
        hp.search_edit.clear()

        # Export via UI dialog hook
        out_json = tmp_path / "ui_export.json"
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **kw: (str(out_json), "json"))
        hp._export("json")
        assert out_json.is_file() and len(json.loads(out_json.read_text(encoding="utf-8"))) >= 6

        # Clear via UI
        monkeypatch.setattr(QMessageBox, "question", lambda *a, **kw: QMessageBox.StandardButton.Yes)
        hp._clear_history()
        assert svc.activity.query() == []
    finally:
        win.close()
        svc.stop()


def test_cli_activity_query_export_clear(tmp_path):
    from test_cli_e2e import cli

    d = tmp_path / "cli_act"
    db = Database(d / "netbridge.db")
    st = ActivityStore(db)
    st.log("transfer", "file_sent_done", device_name="PeerX", detail="notes.txt", ts=1000)
    st.log("network", "local_only", detail="192.168.1.10", ts=2000)
    db.close()

    r = cli(d, "Host", "activity", "--category", "transfer")
    assert r.returncode == 0 and "file_sent_done" in r.stdout and "local_only" not in r.stdout

    exp_csv = tmp_path / "cli.csv"
    r2 = cli(d, "Host", "activity", "--export-csv", str(exp_csv))
    assert r2.returncode == 0 and exp_csv.is_file() and "notes.txt" in exp_csv.read_text(encoding="utf-8")

    r3 = cli(d, "Host", "activity", "--clear")
    assert r3.returncode == 0 and "CLEARED 2" in r3.stdout
