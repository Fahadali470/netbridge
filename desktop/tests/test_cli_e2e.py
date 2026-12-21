"""End-to-end: three real OS processes (two pairing, then a pinned session) through the CLI."""

import os
import re
import subprocess
import sys
import threading
import time

PY = sys.executable
ENV = {**os.environ, "PYTHONPATH": os.path.dirname(os.path.dirname(__file__))}


def spawn(data_dir, name, *args):
    return subprocess.Popen(
        [PY, "-m", "netbridge.cli", "--data-dir", str(data_dir), "--name", name, *args],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=ENV,
        bufsize=1,
    )


def stop(proc):
    """Terminate (if still running) and close every pipe so no file handles leak."""
    if proc.poll() is None:
        proc.terminate()
    try:
        proc.wait(5)
    finally:
        for f in (proc.stdin, proc.stdout):
            if f:
                try:
                    f.close()
                except OSError:
                    pass


class Reader:
    def __init__(self, proc):
        self.proc, self.lines = proc, []
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        try:
            for line in self.proc.stdout:
                self.lines.append(line.rstrip())
        except ValueError:  # pipe closed by stop()
            pass

    def wait_for(self, pattern, timeout=15):
        end = time.time() + timeout
        while time.time() < end:
            for line in self.lines:
                m = re.search(pattern, line)
                if m:
                    return m
            time.sleep(0.05)
        raise AssertionError(f"timeout waiting for {pattern!r}; got {self.lines}")


def test_pair_then_ping_via_cli(tmp_path):
    da, db = tmp_path / "a", tmp_path / "b"
    ida = subprocess.run(
        [PY, "-m", "netbridge.cli", "--data-dir", str(da), "--name", "A", "id"], capture_output=True, text=True, env=ENV
    ).stdout.strip()
    assert len(ida) == 64
    listener = spawn(da, "A", "pair-listen", "--host", "127.0.0.1", "--timeout", "30")
    rl = Reader(listener)
    port = rl.wait_for(r"PAIRING_PORT (\d+)").group(1)
    pairer = spawn(db, "B", "pair", "127.0.0.1", port, "--timeout", "30")
    rp = Reader(pairer)
    sas_a = rl.wait_for(r"SAS (\d{6})").group(1)
    sas_b = rp.wait_for(r"SAS (\d{6})").group(1)
    assert sas_a == sas_b
    listener.stdin.write("y\n")
    listener.stdin.flush()
    pairer.stdin.write("y\n")
    pairer.stdin.flush()
    rl.wait_for(r"PAIRED ")
    rp.wait_for(r"PAIRED ")
    assert pairer.wait(10) == 0
    stop(pairer)
    stop(listener)

    devs = subprocess.run(
        [PY, "-m", "netbridge.cli", "--data-dir", str(db), "--name", "B", "devices"],
        capture_output=True,
        text=True,
        env=ENV,
    ).stdout
    assert ida in devs
    # B's identity persisted on disk by pairing; A must trust B in a fresh process too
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
        "20",
    )
    rs = Reader(srv)
    lport = rs.wait_for(r"LISTENING (\d+)").group(1)
    res = subprocess.run(
        [PY, "-m", "netbridge.cli", "--data-dir", str(db), "--name", "B", "ping", "127.0.0.1", lport, ida],
        capture_output=True,
        text=True,
        env=ENV,
        timeout=30,
    )
    assert re.search(r"RTT [\d.]+ ms peer=A", res.stdout), res.stdout + res.stderr
    rs.wait_for(r"SESSION B ")
    stop(srv)

    # an unpaired third process must be refused
    res = subprocess.run(
        [PY, "-m", "netbridge.cli", "--data-dir", str(tmp_path / "c"), "--name", "C", "ping", "127.0.0.1", lport, ida],
        capture_output=True,
        text=True,
        env=ENV,
        timeout=30,
    )
    assert "UNKNOWN_DEVICE" in res.stdout


def cli(d, name, *args):
    return subprocess.run(
        [PY, "-m", "netbridge.cli", "--data-dir", str(d), "--name", name, *args],
        capture_output=True,
        text=True,
        env=ENV,
        timeout=30,
    )


def test_device_management_commands_and_legacy_import(tmp_path):
    from netbridge.security import identity as idm
    from netbridge.security.trust import TrustStore

    d = tmp_path / "d"
    peer = idm.load_or_create(tmp_path / "peer", "p")
    TrustStore(d / "trust.json").add({"name": "Old", "os": "linux"}, peer.cert_pem)  # Phase 4 format
    r = cli(d, "A", "devices")
    assert "IMPORTED 1" in r.stdout and peer.device_id in r.stdout and "Old" in r.stdout
    pid = peer.device_id[:10]
    assert "OK" in cli(d, "A", "rename", pid, "Kitchen PC").stdout
    assert "Kitchen PC" in cli(d, "A", "devices").stdout
    assert "clipboard=off" in cli(d, "A", "perm", pid).stdout
    assert "OK" in cli(d, "A", "perm", pid, "clipboard", "on").stdout
    assert "clipboard=on" in cli(d, "A", "perm", pid).stdout
    assert "BLOCKED" in (cli(d, "A", "block", pid), cli(d, "A", "devices"))[1].stdout
    assert "ok" in (cli(d, "A", "unblock", pid), cli(d, "A", "devices"))[1].stdout
    assert "permission clipboard=on" in cli(d, "A", "history", pid).stdout
    assert "UNKNOWN_DEVICE" in cli(d, "A", "block", "abc").stdout  # too short a prefix
    assert "UNKNOWN_DEVICE" in cli(d, "A", "block", "f" * 10).stdout
    assert "OK" in cli(d, "A", "remove", pid).stdout
    assert peer.device_id not in cli(d, "A", "devices").stdout


def pair_via_cli(da, db):
    """Pair data dirs da (listener, name A) and db (initiator, name B) through the CLI. Returns A's device id."""
    ida = cli(da, "A", "id").stdout.strip()
    listener = spawn(da, "A", "pair-listen", "--host", "127.0.0.1", "--timeout", "30")
    rl = Reader(listener)
    port = rl.wait_for(r"PAIRING_PORT (\d+)").group(1)
    pairer = spawn(db, "B", "pair", "127.0.0.1", port, "--timeout", "30")
    rp = Reader(pairer)
    assert rl.wait_for(r"SAS (\d{6})").group(1) == rp.wait_for(r"SAS (\d{6})").group(1)
    for p in (listener, pairer):
        p.stdin.write("y\n")
        p.stdin.flush()
    rl.wait_for(r"PAIRED ")
    rp.wait_for(r"PAIRED ")
    assert pairer.wait(10) == 0
    stop(pairer)
    stop(listener)
    return ida


def test_send_file_via_cli_with_permission_enforcement(tmp_path):
    import hashlib

    da, db, dl = tmp_path / "a", tmp_path / "b", tmp_path / "downloads"
    ida = pair_via_cli(da, db)
    idb = cli(db, "B", "id").stdout.strip()
    src = tmp_path / "photo.bin"
    src.write_bytes(os.urandom(3 * 1024 * 1024 + 17))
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
        "--download-dir",
        str(dl),
        "--auto-accept",
        "--duration",
        "60",
    )
    rs = Reader(srv)
    port = rs.wait_for(r"LISTENING (\d+)").group(1)
    res = cli(db, "B", "send", "127.0.0.1", port, ida, str(src))
    assert f"SENT photo.bin {src.stat().st_size}" in res.stdout, res.stdout + res.stderr
    rs.wait_for(r"TRANSFER receive done photo.bin")
    assert hashlib.sha256((dl / "photo.bin").read_bytes()).digest() == hashlib.sha256(src.read_bytes()).digest()
    # same name again: never overwritten
    assert "SENT" in cli(db, "B", "send", "127.0.0.1", port, ida, str(src)).stdout
    rs.wait_for(r"TRANSFER receive done photo.bin")
    time.sleep(0.2)
    assert sorted(p.name for p in dl.iterdir() if p.is_file()) == ["photo (1).bin", "photo.bin"]
    # A removes the files permission for B: the next offer is refused, nothing is written
    assert "OK" in cli(da, "A", "perm", idb[:10], "files", "off").stdout
    srv2 = spawn(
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
        "--download-dir",
        str(dl),
        "--auto-accept",
        "--duration",
        "60",
    )
    stop(srv)
    rs2 = Reader(srv2)
    port2 = rs2.wait_for(r"LISTENING (\d+)").group(1)
    res = cli(db, "B", "send", "127.0.0.1", port2, ida, str(src))
    assert "SEND_FAILED photo.bin not_permitted" in res.stdout and res.returncode == 1, res.stdout
    assert sorted(p.name for p in dl.iterdir() if p.is_file()) == ["photo (1).bin", "photo.bin"]
    stop(srv2)


def test_send_folder_configured_download_dir_and_history_cli(tmp_path):
    da, db, dl = tmp_path / "a", tmp_path / "b", tmp_path / "configured_dl"
    ida = pair_via_cli(da, db)
    assert str(dl) in cli(da, "A", "settings", "set", "download_dir", str(dl)).stdout
    assert str(dl) in cli(da, "A", "settings", "get", "download_dir").stdout

    folder = tmp_path / "Album"
    (folder / "nested").mkdir(parents=True)
    (folder / "note.txt").write_text("hello")
    (folder / "nested" / "pic.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"x" * 200)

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
        "--auto-accept",
        "--duration",
        "60",
    )
    rs = Reader(srv)
    port = rs.wait_for(r"LISTENING (\d+)").group(1)
    res = cli(db, "B", "send", "127.0.0.1", port, ida, str(folder))
    assert "SENT Album/note.txt" in res.stdout and "SENT Album/nested/pic.png" in res.stdout, res.stdout + res.stderr
    rs.wait_for(r"TRANSFER receive done pic\.png")
    time.sleep(0.2)
    stop(srv)

    assert (dl / "Album" / "note.txt").read_text() == "hello"
    assert (dl / "Album" / "nested" / "pic.png").stat().st_size == 208
    hist_a = cli(da, "A", "transfers").stdout
    hist_b = cli(db, "B", "transfers").stdout
    assert "receive done Document" in hist_a and "Album/note.txt" in hist_a
    assert "receive done Image" in hist_a and "Album/nested/pic.png" in hist_a
    assert "send done Image" in hist_b and "Album/nested/pic.png" in hist_b
