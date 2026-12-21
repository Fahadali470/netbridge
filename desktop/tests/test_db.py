import json
import threading

import pytest

from netbridge.db.database import MIGRATIONS, Database, DatabaseError
from netbridge.db.devices import DEFAULT_PERMISSIONS, DeviceError, DeviceStore
from netbridge.net.node import Node
from netbridge.security import identity as idm
from netbridge.security.trust import TrustStore


@pytest.fixture()
def ids(tmp_path):
    return [idm.load_or_create(tmp_path / "id" / n, n) for n in ("a", "b", "c")]


@pytest.fixture()
def store(tmp_path):
    return DeviceStore(Database(tmp_path / "nb.db"))


def test_fresh_db_version_and_reopen(tmp_path):
    p = tmp_path / "x.db"
    db = Database(p)
    assert db.version == len(MIGRATIONS)
    db.close()
    assert Database(p).version == len(MIGRATIONS)  # re-open: nothing re-applied, no error


def test_upgrade_from_old_version_keeps_data(tmp_path):
    p = tmp_path / "x.db"
    db = Database(p)
    db.execute("INSERT INTO devices (device_id,pem,paired_at) VALUES ('d','p',1)")
    db.close()
    extra = [*MIGRATIONS, ["ALTER TABLE devices ADD COLUMN note TEXT"]]
    db2 = Database(p, migrations=extra)
    assert db2.version == len(extra)
    row = db2.query("SELECT device_id, note FROM devices")[0]
    assert row["device_id"] == "d" and row["note"] is None


def test_failed_migration_rolls_back(tmp_path):
    p = tmp_path / "x.db"
    Database(p).close()
    bad = [*MIGRATIONS, ["CREATE TABLE t1 (a)", "THIS IS NOT SQL"]]
    with pytest.raises(DatabaseError):
        Database(p, migrations=bad)
    db = Database(p)
    assert db.version == len(MIGRATIONS)
    assert not db.query("SELECT name FROM sqlite_master WHERE name='t1'")  # partial change undone


def test_newer_database_refused(tmp_path):
    p = tmp_path / "x.db"
    db = Database(p, migrations=[*MIGRATIONS, ["CREATE TABLE z (a)"]])
    db.close()
    with pytest.raises(DatabaseError, match="newer"):
        Database(p)


def test_add_get_list_and_defaults(store, ids):
    fp = store.add({"name": "Phone", "os": "android", "device_type": "mobile", "app_version": "0.1"}, ids[1].cert_pem)
    d = store.get(fp)
    assert d["name"] == "Phone" and d["display_name"] == "Phone" and not d["blocked"] and d["paired_at"] > 0
    assert store.pem(fp) == ids[1].cert_pem
    assert store.permissions(fp) == DEFAULT_PERMISSIONS
    assert list(store.list()) == [fp] and store.get("nope") is None
    with pytest.raises(KeyError):
        store.pem("nope")


def test_rename_alias_validation(store, ids):
    fp = store.add({"name": "Phone"}, ids[1].cert_pem)
    store.rename(fp, "  My Pixel ")
    assert store.get(fp)["display_name"] == "My Pixel" and store.get(fp)["name"] == "Phone"
    store.rename(fp, "")
    assert store.get(fp)["alias"] is None and store.get(fp)["display_name"] == "Phone"
    with pytest.raises(DeviceError):
        store.rename(fp, "bad\nname")
    with pytest.raises(DeviceError):
        store.rename(fp, "x" * 65)
    with pytest.raises(KeyError):
        store.rename("nope", "x")


def test_block_unblock_and_permission_gate(store, ids):
    fp = store.add({"name": "P"}, ids[1].cert_pem)
    assert store.has_permission(fp, "files") and not store.has_permission(fp, "clipboard")
    store.set_permission(fp, "clipboard", True)
    assert store.has_permission(fp, "clipboard")
    store.set_blocked(fp, True)
    assert not store.has_permission(fp, "files") and not store.has_permission(fp, "clipboard")  # blocked: nothing
    store.set_blocked(fp, False)
    assert store.has_permission(fp, "clipboard")
    assert not store.has_permission("unknown", "files")
    assert not store.has_permission(fp, "shell")  # unknown permission name never granted
    with pytest.raises(DeviceError):
        store.set_permission(fp, "shell", True)
    with pytest.raises(KeyError):
        store.set_blocked("nope", True)


def test_repair_keeps_choices_but_unblocks_and_updates_cert(store, ids):
    fp = store.add({"name": "P"}, ids[1].cert_pem)
    store.set_permission(fp, "files", False)
    store.set_blocked(fp, True)
    store.add({"name": "P2"}, ids[1].cert_pem)
    assert not store.get(fp)["blocked"] and store.get(fp)["name"] == "P2"
    assert store.permissions(fp)["files"] is False  # earlier user choice kept


def test_remove_cascades(store, ids):
    fp = store.add({"name": "P"}, ids[1].cert_pem)
    store.record_event(fp, "connected", ip="1.2.3.4")
    assert store.remove(fp) and not store.remove(fp)
    assert not store.db.query("SELECT * FROM permissions") and not store.db.query("SELECT * FROM connection_history")


def test_history_touch_favorite(store, ids):
    fp = store.add({"name": "P"}, ids[1].cert_pem)
    store.record_event(fp, "connected", ip="10.0.0.2", detail="v1")
    store.record_event(fp, "disconnected")
    h = store.history(fp)
    assert [e["event"] for e in h] == ["disconnected", "connected", "paired"]
    assert h[1]["ip"] == "10.0.0.2"
    store.touch(fp, "10.0.0.3", 5000)
    store.touch(fp)  # second touch keeps ip/port
    d = store.get(fp)
    assert d["last_ip"] == "10.0.0.3" and d["last_port"] == 5000 and d["last_seen"]
    store.set_favorite(fp, True)
    assert store.get(fp)["favorite"] is True


def test_sql_injection_is_inert(store, ids):
    fp = store.add({"name": "x'); DROP TABLE devices;--"}, ids[1].cert_pem)
    store.rename(fp, "'; DROP TABLE devices;--")
    assert store.get(fp)["alias"].startswith("'; DROP")
    assert store.db.query("SELECT COUNT(*) c FROM devices")[0]["c"] == 1


def test_apply_to_node_respects_block(store, ids):
    fa = store.add({"name": "B"}, ids[1].cert_pem)
    fb = store.add({"name": "C"}, ids[2].cert_pem)
    store.set_blocked(fb, True)
    node = Node(ids[0], "A")
    store.apply_to(node)
    assert node.is_allowed(fa) and not node.is_allowed(fb)


def test_concurrent_writers(store, ids):
    fp = store.add({"name": "P"}, ids[1].cert_pem)
    errs = []

    def work(n):
        try:
            for i in range(50):
                store.record_event(fp, f"e{n}-{i}")
                store.touch(fp, "1.1.1.1", n)
        except Exception as e:
            errs.append(e)

    ts = [threading.Thread(target=work, args=(n,)) for n in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not errs and len(store.history(fp, 1000)) == 1 + 400


def test_import_legacy_json(tmp_path, store, ids):
    legacy = tmp_path / "trust.json"
    ts = TrustStore(legacy)
    ts.add({"name": "Old", "os": "linux"}, ids[1].cert_pem)
    fb = ts.add({"name": "Blocked"}, ids[2].cert_pem)
    ts.set_blocked(fb, True)
    assert store.import_legacy_json(legacy) == 2
    assert store.get(ids[1].device_id)["name"] == "Old" and store.get(fb)["blocked"]
    assert not legacy.exists() and (tmp_path / "trust.json.imported").exists()
    assert store.import_legacy_json(legacy) == 0


def test_import_legacy_rejects_tampered(tmp_path, store, ids):
    legacy = tmp_path / "trust.json"
    ts = TrustStore(legacy)
    fp = ts.add({"name": "x"}, ids[1].cert_pem)
    data = json.loads(legacy.read_text())
    data["devices"][fp]["pem"] = ids[2].cert_pem.decode()
    legacy.write_text(json.dumps(data))
    with pytest.raises(DeviceError):
        store.import_legacy_json(legacy)
    assert store.list() == {}


def test_transfer_store_and_settings_store(tmp_path, ids):
    from netbridge.db.settings import SettingsStore
    from netbridge.db.transfers import TransferStore
    from netbridge.transfer.engine import TransferState

    db = Database(tmp_path / "nb.db")
    tstore = TransferStore(db)
    sstore = SettingsStore(db)

    st1 = TransferState("11111111-1111-1111-1111-111111111111", "photo.png", 2048, "send", ids[1].device_id, "active")
    st1.bytes_done = 1024
    tstore.upsert(st1, resumable=True)
    row = tstore.get(st1.transfer_id)
    assert row is not None
    assert row["file_type"] == "Image" and row["mime_type"] == "image/png"
    assert row["size_human"] == "2.0 KiB" and row["resumable"] is True and row["finished_at"] is None

    st1.state = "done"
    st1.bytes_done = 2048
    tstore.upsert(st1, local_path="/tmp/photo.png")
    row2 = tstore.get(st1.transfer_id)
    assert row2["state"] == "done" and row2["finished_at"] is not None and row2["local_path"] == "/tmp/photo.png"

    st2 = TransferState(
        "22222222-2222-2222-2222-222222222222", "archive.tar.gz", 512, "receive", ids[2].device_id, "failed", error="lost"
    )
    tstore.upsert(st2)
    assert len(tstore.list()) == 2
    assert len(tstore.list(direction="receive", state="failed")) == 1
    assert tstore.clear(state="failed") == 1
    assert len(tstore.list()) == 1

    # SettingsStore
    assert sstore.download_dir(tmp_path / "default_dl") == tmp_path / "default_dl"
    custom = tmp_path / "custom_dl"
    assert sstore.set_download_dir(custom) == custom
    assert sstore.download_dir() == custom
    sstore.set("theme", "dark")
    assert sstore.all()["theme"] == "dark"
    assert sstore.delete("theme") and sstore.get("theme") is None
    with pytest.raises(ValueError):
        sstore.set_download_dir("")
    db.close()
