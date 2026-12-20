from __future__ import annotations

import device_watch


def test_software_and_root_enumerators_are_ignored():
    assert device_watch._is_watched("USB\\VID_0001&PID_0002\\1")
    assert device_watch._is_watched("HID\\VID_0001&PID_0002\\1")
    assert not device_watch._is_watched("SWD\\DRIVERENUM\\example")
    assert not device_watch._is_watched("ROOT\\example")
    assert not device_watch._is_watched("SW\\example")


def test_pnp_device_ids_are_enumerable_and_have_labels():
    device_ids = device_watch.list_pnp_device_ids()
    assert isinstance(device_ids, frozenset)
    assert all(isinstance(instance_id, str) and instance_id for instance_id in device_ids)
    if device_ids:
        sample = sorted(device_ids)[0]
        assert device_watch.get_pnp_device_label(sample)
