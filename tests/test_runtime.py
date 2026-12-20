from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta

import numpy as np

import power_session
import runtime as runtime_module
from config import ConfigStore
from event_engine import (
    DISK_LOW_THRESHOLD_BYTES,
    MESSAGE_DISK_LOW,
    NOTIFY_DISK_LOW,
    InputKind,
    SentinelState,
)
from foreground import ForegroundChange
from raw_input import RawInputKind
from runtime import SentinelRuntime
from storage import Storage
from tests.helpers import TAIPEI


class SlowFakeCapture:
    """真實時間的假攝影機：每次 read 睡 0.05 秒，讓暖機用真實單調時鐘計時。"""

    def __init__(self) -> None:
        self.opened = True
        self.read_calls = 0
        self.release_calls = 0

    def isOpened(self) -> bool:
        return self.opened

    def set(self, _prop: int, _value: float) -> bool:
        return True

    def read(self):
        time.sleep(0.05)
        self.read_calls += 1
        return True, np.full((36, 64, 3), 120, dtype=np.uint8)

    def release(self) -> None:
        self.release_calls += 1
        self.opened = False


def _wait_until(predicate, timeout: float = 6.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return bool(predicate())


def test_runtime_arm_input_photo_foreground_and_manual_stop(tmp_path, monkeypatch):
    config_store = ConfigStore(tmp_path / "PC_Sentinel")
    config = config_store.defaults()
    states: list[SentinelState] = []
    notifications: list[tuple[str, str]] = []
    errors: list[str] = []
    releases = []
    data_changes = []
    captures: list[SlowFakeCapture] = []
    power_calls: list[bool] = []
    monkeypatch.setattr(
        power_session,
        "set_keep_awake",
        lambda enabled: power_calls.append(enabled) or 1,
    )
    monkeypatch.setattr(
        "runtime.current_foreground_change",
        lambda: ForegroundChange(202, "notepad.exe", "Test Note"),
    )

    def capture_factory(index, backend):
        capture = SlowFakeCapture()
        captures.append(capture)
        return capture

    runtime = SentinelRuntime(
        config_store,
        config,
        capture_factory=capture_factory,
        enable_win32=False,
        on_state_changed=states.append,
        on_data_changed=lambda: data_changes.append(True),
        on_notify=lambda kind, message: notifications.append((kind, message)),
        on_error=errors.append,
        on_release_result=releases.append,
    )
    try:
        runtime.start()
        assert runtime.is_started is True
        assert runtime.state is SentinelState.IDLE
        assert runtime.today_counts() == (0, 0)

        runtime.arm()
        assert _wait_until(lambda: runtime.state is SentinelState.ARMED)
        assert SentinelState.ARMED in states
        assert _wait_until(lambda: power_calls == [True])

        runtime.inject_foreground(
            "chrome.exe",
            "Google Chrome",
            window_key=101,
        )
        storage = runtime._require_storage()
        assert _wait_until(
            lambda: len(storage.list_activity(kind="foreground_change")) == 1
        )
        activity = storage.list_activity(kind="foreground_change")[0]
        assert activity["event_id"] is None
        assert activity["process_name"] == "chrome.exe"
        assert activity["window_title"] == "Google Chrome"

        # 啟動後 1 秒內的輸入不計入事件，因此等寬限期滿再注入第一個輸入。
        time.sleep(1.05)
        runtime.inject_input(InputKind.KEY_DOWN)
        assert _wait_until(lambda: runtime.state is SentinelState.CAPTURING)
        assert _wait_until(
            lambda: any(
                event["photo_count"] == 1 for event in runtime.list_events()
            ),
            timeout=6.0,
        )
        events = runtime.list_events()
        assert len(events) == 1
        event = events[0]
        event_id = event["event_id"]
        assert event["end_time"] is None
        assert event["photo_count"] == 1
        assert event["camera_status"] == "ok"
        assert event["folder_path"].startswith("Photos/")
        assert runtime.state is SentinelState.CAPTURING
        assert any(kind == "event_start" for kind, _ in notifications)
        assert data_changes
        foreground = runtime.list_foreground_activity(event_id)
        assert len(foreground) == 1
        assert foreground[0]["process_name"] == "notepad.exe"
        assert foreground[0]["window_title"] == "Test Note"
        assert foreground[0]["event_id"] == event_id

        photos = runtime.list_photos(event_id, limit=50)
        assert len(photos) == 1
        photo_path = runtime.resolve_photo_path(photos[0]["file_path"])
        assert photo_path.is_file()
        assert photo_path.stat().st_size > 0
        assert photos[0]["is_dark"] == 0
        assert runtime.today_counts()[1] == 1
        assert runtime.today_counts()[0] == 1
        assert len(captures) == 1
        assert captures[0].read_calls >= 31

        runtime.stop()
        assert _wait_until(lambda: runtime.state is SentinelState.IDLE)
        assert _wait_until(lambda: len(releases) == 1)
        assert _wait_until(lambda: len(power_calls) >= 2)
        assert power_calls[-1] is False
        assert releases[0].event_id == event_id
        assert releases[0].reason == "manual_stop"
        assert releases[0].released is True
        assert captures[0].opened is False
        events = runtime.list_events()
        assert events[0]["end_time"] is not None
        assert events[0]["end_reason"] == "manual_stop"
        assert events[0]["photo_count"] == 1
        assert "inactive_timeout" not in (events[0]["end_reason"] or "")
        assert errors == []
    finally:
        runtime.shutdown()

    assert runtime.is_started is False
    assert errors == []
    remaining = [
        thread.name
        for thread in threading.enumerate()
        if thread.name.startswith("PC-Sentinel-") and thread.is_alive()
    ]
    assert remaining == []


def test_runtime_startup_recovers_unfinished_events_and_notifies(tmp_path):
    config_store = ConfigStore(tmp_path / "PC_Sentinel")
    config = config_store.defaults()
    database = config_store.root_dir / "Database" / "sentinel.db"
    start = datetime(2026, 12, 17, 9, 0, 0, tzinfo=TAIPEI)
    photo_time = start + timedelta(seconds=5)
    bucket_time = start + timedelta(seconds=12)
    with Storage(database) as storage:
        storage.create_event("crash-1", start, "Photos/crash/Event_1")
        storage.record_photo(
            "crash-1",
            photo_time,
            "Photos/crash/Event_1/a.jpg",
            False,
            10,
        )
        storage.upsert_input_bucket(
            bucket_time,
            "crash-1",
            key_down_count=2,
            mouse_click_count=1,
            mouse_move_count=3,
        )
        storage.create_event(
            "crash-2",
            start + timedelta(hours=1),
            "Photos/crash/Event_2",
        )

    notifications: list[tuple[str, str]] = []
    errors: list[str] = []
    runtime = SentinelRuntime(
        config_store,
        config,
        enable_win32=False,
        on_notify=lambda kind, message: notifications.append((kind, message)),
        on_error=errors.append,
        disk_free_provider=lambda: DISK_LOW_THRESHOLD_BYTES * 10,
    )
    try:
        runtime.start()
        assert runtime.state is SentinelState.IDLE
        events = {event["event_id"]: event for event in runtime.list_events()}
        assert events["crash-1"]["end_reason"] == "crash_recovered"
        assert events["crash-1"]["end_time"] is not None
        assert datetime.fromisoformat(events["crash-1"]["end_time"]) == bucket_time
        assert events["crash-2"]["end_reason"] == "crash_recovered"
        assert datetime.fromisoformat(events["crash-2"]["end_time"]) == (
            start + timedelta(hours=1)
        )
        storage = runtime._require_storage()
        recovery = storage.list_activity(kind="startup_recovery")
        assert {row["event_id"] for row in recovery} == {"crash-1", "crash-2"}
        assert ("startup_recovery", "上次哨兵異常結束，已還原紀錄") in notifications
        assert errors == []
        # 啟動後仍為 IDLE，不會自動恢復哨兵或自動接續舊事件。
        time.sleep(0.2)
        assert runtime.state is SentinelState.IDLE
    finally:
        runtime.shutdown()


def test_runtime_startup_disk_low_writes_activity_and_notifies(tmp_path):
    config_store = ConfigStore(tmp_path / "PC_Sentinel")
    config = config_store.defaults()
    notifications: list[tuple[str, str]] = []
    errors: list[str] = []
    runtime = SentinelRuntime(
        config_store,
        config,
        enable_win32=False,
        on_notify=lambda kind, message: notifications.append((kind, message)),
        on_error=errors.append,
        disk_free_provider=lambda: 1024,
    )
    try:
        runtime.start()
        assert runtime.state is SentinelState.IDLE
        activities = runtime._require_storage().list_activity(kind="disk_low")
        assert len(activities) == 1
        assert "啟動時" in activities[0]["detail"]
        assert (NOTIFY_DISK_LOW, MESSAGE_DISK_LOW) in notifications
        assert errors == []
    finally:
        runtime.shutdown()


def test_runtime_startup_cleanup_deletes_expired_photos_and_keeps_event(tmp_path):
    config_store = ConfigStore(tmp_path / "PC_Sentinel")
    config = config_store.defaults()
    database = config_store.root_dir / "Database" / "sentinel.db"
    photos_root = config_store.root_dir / "Photos"
    old_start = datetime.now().astimezone() - timedelta(days=101)
    old_time = datetime.now().astimezone() - timedelta(days=100)
    relative = "Photos/2026-09-01/Event_old/photo.jpg"
    old_file = config_store.root_dir / relative
    old_file.parent.mkdir(parents=True, exist_ok=True)
    old_file.write_bytes(b"old-jpeg")
    with Storage(database) as storage:
        storage.create_event("old-event", old_start, "Photos/2026-09-01/Event_old")
        storage.record_photo("old-event", old_time, relative, False, 8)

    runtime = SentinelRuntime(
        config_store,
        config,
        enable_win32=False,
        disk_free_provider=lambda: DISK_LOW_THRESHOLD_BYTES * 10,
    )
    try:
        runtime.start()
        assert not old_file.exists()
        storage = runtime._require_storage()
        row = storage.list_photos(include_deleted=True)[0]
        assert row["deleted"] == 1
        assert runtime.list_photos("old-event") == []
        assert runtime.list_events()[0]["event_id"] == "old-event"
        assert photos_root.is_dir()
    finally:
        runtime.shutdown()


def test_runtime_manual_delete_methods_and_counts(tmp_path):
    config_store = ConfigStore(tmp_path / "PC_Sentinel")
    config = config_store.defaults()
    database = config_store.root_dir / "Database" / "sentinel.db"
    when = datetime.now().astimezone()
    relative = "Photos/today/Event_now/photo.jpg"
    photo_file = config_store.root_dir / relative
    photo_file.parent.mkdir(parents=True, exist_ok=True)
    photo_file.write_bytes(b"jpeg")
    with Storage(database) as storage:
        storage.create_event("evt-now", when, "Photos/today/Event_now")
        storage.record_photo("evt-now", when, relative, False, 4)
    runtime = SentinelRuntime(
        config_store,
        config,
        enable_win32=False,
        disk_free_provider=lambda: DISK_LOW_THRESHOLD_BYTES * 10,
    )
    try:
        runtime.start()
        today = when.date()
        assert runtime.count_active_photos_for_date(today) == 1
        assert runtime.count_all_active_photos() == 1
        report = runtime.delete_photos_for_date(today)
        assert report.removed_files == 1
        assert report.marked_deleted == 1
        assert not photo_file.exists()
        assert runtime.count_active_photos_for_date(today) == 0
        assert runtime.count_all_active_photos() == 0
        assert runtime.list_events()
    finally:
        runtime.shutdown()


def test_runtime_system_event_inbox_wiring(tmp_path, monkeypatch):
    config_store = ConfigStore(tmp_path / "PC_Sentinel")
    config = config_store.defaults()
    notifications: list[tuple[str, str]] = []
    errors: list[str] = []
    show_panel_calls: list[bool] = []
    monkeypatch.setattr(power_session, "set_keep_awake", lambda _enabled: 1)
    runtime = SentinelRuntime(
        config_store,
        config,
        enable_win32=False,
        on_notify=lambda kind, message: notifications.append((kind, message)),
        on_error=errors.append,
        disk_free_provider=lambda: DISK_LOW_THRESHOLD_BYTES * 10,
        on_show_panel_requested=lambda: show_panel_calls.append(True),
    )
    try:
        runtime.start()
        runtime.arm()
        assert _wait_until(lambda: runtime.state is SentinelState.ARMED)
        runtime._inbox.put(("session_lock", None))
        assert _wait_until(
            lambda: bool(runtime._require_storage().list_activity(kind="session_lock"))
        )
        runtime._inbox.put(("session_unlock", None))
        assert _wait_until(
            lambda: bool(runtime._require_storage().list_activity(kind="session_unlock"))
        )
        runtime._inbox.put(("power_suspend", None))
        assert _wait_until(
            lambda: bool(runtime._require_storage().list_activity(kind="power_suspend"))
        )
        assert runtime.state is SentinelState.ARMED
        runtime._inbox.put(("power_resume", None))
        assert _wait_until(
            lambda: bool(runtime._require_storage().list_activity(kind="power_resume"))
        )
        assert runtime.state is SentinelState.ARMED
        runtime._inbox.put(("show_panel", None))
        assert _wait_until(lambda: show_panel_calls == [True])
        runtime._inbox.put(("toggle_hotkey", None))
        assert _wait_until(lambda: runtime.state is SentinelState.IDLE)
        runtime._inbox.put(("toggle_hotkey", None))
        assert _wait_until(lambda: runtime.state is SentinelState.ARMED)
        assert errors == []
    finally:
        runtime.shutdown()


def test_runtime_flags_input_from_device_added_after_arming(tmp_path, monkeypatch):
    config_store = ConfigStore(tmp_path / "PC_Sentinel")
    config = config_store.defaults()
    monkeypatch.setattr(power_session, "set_keep_awake", lambda _enabled: 1)
    monkeypatch.setattr(
        "runtime.current_foreground_change",
        lambda: ForegroundChange(303, "notepad.exe", "Test Note"),
    )
    baseline = {"device-present-at-arm"}
    runtime = SentinelRuntime(
        config_store,
        config,
        capture_factory=lambda _index, _backend: SlowFakeCapture(),
        enable_win32=False,
        raw_input_device_provider=lambda: baseline,
    )
    try:
        runtime.start()
        storage = runtime._require_storage()
        runtime.arm()
        assert _wait_until(lambda: runtime.state is SentinelState.ARMED)
        time.sleep(1.05)

        # 裝置在開啟前就存在：可以開始事件，但不標記。
        runtime.inject_raw_input(
            RawInputKind.MOUSE_MOVE,
            device_path="device-present-at-arm",
        )
        assert _wait_until(lambda: runtime.state is SentinelState.CAPTURING)
        assert _wait_until(lambda: len(runtime.list_events()) == 1)
        event_id = runtime.list_events()[0]["event_id"]
        assert storage.list_activity(kind="external_device_input") == []
        assert runtime.list_events()[0]["external_device_input"] == 0

        # 開啟後才出現的鍵盤、滑鼠：各記錄一次，同一裝置不重複記錄。
        runtime.inject_raw_input(
            RawInputKind.KEY_DOWN,
            device_path="device-new-keyboard",
        )
        assert _wait_until(
            lambda: len(storage.list_activity(kind="external_device_input")) == 1
        )
        runtime.inject_raw_input(
            RawInputKind.KEY_DOWN,
            device_path="device-new-keyboard",
        )
        runtime.inject_raw_input(
            RawInputKind.MOUSE_CLICK,
            device_path="device-new-mouse",
        )
        assert _wait_until(
            lambda: len(storage.list_activity(kind="external_device_input")) == 2
        )
        runtime.stop()
        assert _wait_until(lambda: runtime.state is SentinelState.IDLE)

        activities = storage.list_activity(kind="external_device_input")
        assert [item["event_id"] for item in activities] == [event_id, event_id]
        assert [item["detail"] for item in activities] == [
            "開啟哨兵後才接入的鍵盤輸入",
            "開啟哨兵後才接入的滑鼠輸入",
        ]
        events = runtime.list_events()
        assert events[0]["external_device_input"] == 1
    finally:
        runtime.shutdown()


def test_runtime_logs_pnp_device_attach_and_detach(tmp_path, monkeypatch):
    config_store = ConfigStore(tmp_path / "PC_Sentinel")
    config = config_store.defaults()
    monkeypatch.setattr(power_session, "set_keep_awake", lambda _enabled: 1)
    monkeypatch.setattr(
        "runtime.current_foreground_change",
        lambda: ForegroundChange(404, "notepad.exe", "Test Note"),
    )
    monkeypatch.setattr(runtime_module, "PNP_POLL_INTERVAL_SECONDS", 0.05)
    current_devices = {"device-existing": "既有裝置（ACPI）"}
    monkeypatch.setattr(
        runtime_module,
        "list_pnp_devices",
        lambda: dict(current_devices),
    )
    monkeypatch.setattr(
        runtime_module,
        "list_pnp_device_ids",
        lambda: frozenset(current_devices),
    )
    monkeypatch.setattr(
        runtime_module,
        "get_pnp_device_label",
        lambda instance_id: {"device-usb": "USB 隨身碟（USBSTOR）"}.get(
            instance_id, instance_id
        ),
    )
    runtime = SentinelRuntime(
        config_store,
        config,
        capture_factory=lambda _index, _backend: SlowFakeCapture(),
        enable_win32=False,
        pnp_monitor=True,
        raw_input_device_provider=lambda: frozenset(),
    )
    try:
        runtime.start()
        storage = runtime._require_storage()
        runtime.arm()
        assert _wait_until(lambda: runtime.state is SentinelState.ARMED)
        time.sleep(1.05)
        runtime.inject_raw_input(RawInputKind.KEY_DOWN)
        assert _wait_until(lambda: runtime.state is SentinelState.CAPTURING)
        assert _wait_until(lambda: len(runtime.list_events()) == 1)
        event_id = runtime.list_events()[0]["event_id"]
        assert storage.list_activity(kind="external_device_attached") == []

        current_devices["device-usb"] = "USB 隨身碟（USBSTOR）"
        assert _wait_until(
            lambda: len(storage.list_activity(kind="external_device_attached")) == 1
        )
        attached = storage.list_activity(kind="external_device_attached")[0]
        assert attached["event_id"] == event_id
        assert attached["detail"] == "USB 隨身碟（USBSTOR）"
        assert runtime.list_events()[0]["external_device_activity"] == 1

        del current_devices["device-usb"]
        del current_devices["device-existing"]
        assert _wait_until(
            lambda: len(storage.list_activity(kind="external_device_detached")) == 2
        )
        detached = {
            row["detail"]: row
            for row in storage.list_activity(kind="external_device_detached")
        }
        assert set(detached) == {"USB 隨身碟（USBSTOR）", "既有裝置（ACPI）"}
        assert all(row["event_id"] == event_id for row in detached.values())
        runtime.stop()
        assert _wait_until(lambda: runtime.state is SentinelState.IDLE)

        event = runtime.list_events()[0]
        assert event["external_device_activity"] == 1
        assert event["external_device_input"] == 0
        same_day = runtime.list_external_device_activity(
            runtime.clock.now().date()
        )
        assert [row["kind"] for row in same_day] == [
            "external_device_attached",
            "external_device_detached",
            "external_device_detached",
        ]
    finally:
        runtime.shutdown()
