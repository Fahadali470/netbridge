import pytest

from netbridge.db.database import Database
from netbridge.db.devices import DeviceError, DeviceStore
from netbridge.security import identity as idm


def test_device_groups_tags_and_cascade(tmp_path):
    db = Database(tmp_path / "devices.db")
    store = DeviceStore(db)
    identity = idm.load_or_create(tmp_path / "identity", "Phone")
    fp = store.add({"name": "Phone"}, identity.cert_pem)

    group_id = store.create_group("Family")
    store.add_to_group(group_id, fp)
    store.add_to_group(group_id, fp)
    assert store.groups(fp) == [{"group_id": group_id, "name": "Family", "device_count": 1}]
    assert store.groups()[0]["device_count"] == 1
    assert store.set_tags(fp, ["Mobile", "travel", "mobile"]) == ["Mobile", "travel"]
    assert store.list()[fp]["tags"] == ["Mobile", "travel"]
    assert store.remove_from_group(group_id, fp)
    assert not store.remove_from_group(group_id, fp)

    with pytest.raises(DeviceError):
        store.create_group("family")
    with pytest.raises(DeviceError):
        store.set_tags(fp, ["bad\ntag"])
    with pytest.raises(DeviceError):
        store.set_tags(fp, [f"tag-{n}" for n in range(21)])

    store.add_to_group(group_id, fp)
    store.remove(fp)
    assert store.groups()[0]["device_count"] == 0
    db.close()
