from __future__ import annotations

import threading
import time

import numpy as np

from config import ConfigStore
from event_engine import InputKind, SentinelState
from runtime import SentinelRuntime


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


def test_runtime_arm_input_photo_foreground_and_manual_stop(tmp_path):
    config_store = ConfigStore(tmp_path / "PC_Sentinel")
    config = config_store.defaults()
    states: list[SentinelState] = []
    notifications: list[tuple[str, str]] = []
    errors: list[str] = []
    releases = []
    data_changes = []
    captures: list[SlowFakeCapture] = []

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
    remaining = [
        thread.name
        for thread in threading.enumerate()
        if thread.name.startswith("PC-Sentinel-") and thread.is_alive()
    ]
    assert remaining == []
