import asyncio
import os
import socket
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from netbridge.monitor import (
    LocalNetworkSnapshot,
    NetworkMonitor,
    classify_network_state,
    classify_peer_state,
    probe_tcp,
)


def test_network_and_peer_state_classification():
    assert classify_network_state(False, False) == "network_down"
    assert classify_network_state(False, True) == "network_down"
    assert classify_network_state(True, True) == "internet_up"
    assert classify_network_state(True, False) == "local_only"
    assert classify_network_state(True, None) == "local_network_up"

    assert classify_peer_state(connected=True, discovered_online=False, tcp_probe="unreachable") == "connected"
    assert classify_peer_state(connected=False, discovered_online=True, tcp_probe=None) == "discovered"
    assert classify_peer_state(connected=False, discovered_online=False, tcp_probe="refused") == "app_unavailable"
    assert classify_peer_state(connected=False, discovered_online=False, tcp_probe="unreachable") == "device_unreachable"
    assert classify_peer_state(connected=False, discovered_online=False, tcp_probe=None) == "offline"


def test_probe_tcp_distinguishes_reachable_refused_and_unreachable():
    async def go():
        # Open a real listening socket -> reachable
        srv = await asyncio.start_server(lambda _r, _w: None, "127.0.0.1", 0)
        port = srv.sockets[0].getsockname()[1]
        assert await probe_tcp("127.0.0.1", port, timeout=1.0) == "reachable"
        srv.close()
        await srv.wait_closed()

        # Closed port on loopback -> RST -> refused (device reachable, app unavailable)
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        closed_port = sock.getsockname()[1]
        sock.close()
        assert await probe_tcp("127.0.0.1", closed_port, timeout=1.0) == "refused"

    asyncio.run(go())


def test_monitor_detects_disconnect_reconnect_ip_change_and_no_internet():
    async def go():
        snap_state = {
            "snap": LocalNetworkSnapshot("host", "192.168.1.10", ("192.168.1.10",), True, True),
            "inet": True,
            "probes": {"p1": "reachable", "p2": "refused", "p3": "unreachable"},
        }

        async def fake_inet() -> bool:
            return snap_state["inet"]

        async def fake_probe(host: str, port: int) -> str:
            if host == "192.168.1.21":
                return snap_state["probes"]["p1"]
            if host == "192.168.1.22":
                return snap_state["probes"]["p2"]
            return snap_state["probes"]["p3"]

        mon = NetworkMonitor(
            local_inspector=lambda: snap_state["snap"],
            internet_probe=fake_inet,
            peer_probe=fake_probe,
            check_internet_by_default=True,
        )
        events = []
        mon.listeners.append(events.append)

        # 1. Internet up + peer probing distinguishes app_unavailable vs device_unreachable
        s1 = await mon.check_now(
            peer_targets={
                "p1": ("192.168.1.21", 47832),
                "p2": ("192.168.1.22", 47832),
                "p3": ("192.168.1.23", 47832),
            }
        )
        assert s1["network_state"] == "internet_up"
        assert mon.peer_metrics("p1").status == "discovered"
        assert mon.peer_metrics("p2").status == "app_unavailable"
        assert mon.peer_metrics("p3").status == "device_unreachable"

        # 2. Local network stays up while internet drops (local_only)
        snap_state["inet"] = False
        s2 = await mon.check_now()
        assert s2["network_state"] == "local_only" and s2["local_up"] is True and s2["internet_up"] is False

        # 3. Local IP address changes
        snap_state["snap"] = LocalNetworkSnapshot("host", "10.0.0.44", ("10.0.0.44",), True, False)
        s3 = await mon.check_now()
        assert s3["primary_ip"] == "10.0.0.44"
        assert any(e.event == "ip_changed" and "192.168.1.10 -> 10.0.0.44" in e.detail for e in events)

        # 4. Connect, heartbeat RTT samples, transfer activity, disconnect, reconnect
        mon.on_peer_connected("p1", "192.168.1.21", 47832)
        mon.on_peer_rtt("p1", 1.5)
        mon.on_peer_rtt("p1", 2.5)
        mon.on_transfer_activity("p1", 2, bytes_delta=4096)
        pm = mon.peer_metrics("p1")
        assert pm.status == "connected" and pm.avg_rtt_ms == 2.0 and pm.min_rtt_ms == 1.5 and pm.max_rtt_ms == 2.5
        assert pm.active_transfers == 2 and pm.bytes_transferred == 4096

        mon.on_peer_disconnected("p1", "idle timeout")
        assert mon.peer_metrics("p1").status == "offline"
        assert any(e.event == "peer_disconnected" and e.device_id == "p1" for e in events)

        mon.on_discovery_event("updated", "p1", "192.168.1.99", 47832)
        assert any(e.event == "peer_ip_changed" and "192.168.1.21 -> 192.168.1.99" in e.detail for e in events)

        mon.on_peer_connected("p1", "192.168.1.99", 47832)
        assert mon.peer_metrics("p1").connect_count == 2
        assert any(e.event == "peer_reconnected" and e.device_id == "p1" for e in events)

        stats = mon.stats()
        assert stats["connected_peers"] == 1
        assert stats["total_connects"] == 2 and stats["total_disconnects"] == 1
        assert stats["bytes_transferred"] == 4096

        # 5. Pause / resume controls
        mon.pause()
        assert mon.snapshot()["paused"] is True
        mon.resume()
        assert mon.snapshot()["paused"] is False

    asyncio.run(go())


def test_live_desktop_service_monitoring_rtt_and_ui(tmp_path):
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

    svc_a.start()
    svc_b.start()
    win_a = MainWindow(load_info(tmp_path / "a", "A"), service=svc_a, enable_tray=False, enable_notifications=False)
    try:
        # Open session from B -> A and trigger ping/pong RTT
        async def open_and_ping() -> None:
            q = await svc_b._ensure_session(svc_a.identity.device_id, "127.0.0.1", svc_a.tcp_port)
            await q.mgr.s.send_ping()

        fut = svc_b._submit(open_and_ping())
        assert fut is not None
        fut.result(timeout=5)

        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            pm = svc_b.monitor.peer_metrics(svc_a.identity.device_id)
            if pm is not None and pm.last_rtt_ms is not None:
                break
            pump(20)

        pm = svc_b.monitor.peer_metrics(svc_a.identity.device_id)
        assert pm is not None and pm.status == "connected" and pm.last_rtt_ms is not None

        # Verify UI pause/resume & refresh on NetworkMonitorPage
        win_a.switch_page(4)
        np = win_a.network_page
        np.pause_btn.click()
        assert svc_a.monitor.paused is True and np.pause_btn.text() == "Resume Monitor"
        np.pause_btn.click()
        assert svc_a.monitor.paused is False and np.pause_btn.text() == "Pause Monitor"
        assert np.peer_table.rowCount() >= 1
    finally:
        win_a.close()
        svc_b.stop()
        svc_a.stop()


def test_cli_network_diagnostics_command(tmp_path):
    from test_cli_e2e import cli

    r = cli(tmp_path / "cli_net", "Host", "network")
    assert r.returncode == 0
    assert "NETWORK state=" in r.stdout and "local_up=" in r.stdout
