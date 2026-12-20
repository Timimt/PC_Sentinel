from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from event_engine import (
    CreateEvent,
    DISK_LOW_THRESHOLD_BYTES,
    EngineSettings,
    EventEngine,
    FinishEvent,
    InputKind,
    Notify,
    NOTIFY_DISK_LOW,
    OpenCamera,
    PhotoResult,
    RecordPhoto,
    RecordPhotoFailure,
    ReleaseCamera,
    SentinelState,
    SetPowerKeepAwake,
    TakePhoto,
    WriteActivity,
    WriteInputBucket,
)
from tests.helpers import (
    TAIPEI,
    FakeClock,
    actions_of,
    report_photo_ok,
)


def _start_first_event(engine: EventEngine, clock: FakeClock):
    actions = engine.arm()
    assert engine.state is SentinelState.ARMED
    assert actions_of(actions, SetPowerKeepAwake)[0].enabled is True
    clock.advance(1.0)
    actions = engine.handle_input(InputKind.KEY_DOWN)
    assert engine.state is SentinelState.CAPTURING
    event = engine.current_event
    assert event is not None
    return actions, event


def test_first_input_starts_capturing_and_requests_first_photo():
    clock = FakeClock()
    engine = EventEngine(clock)
    assert engine.state is SentinelState.IDLE
    assert engine.current_event is None

    actions = engine.arm()
    assert engine.state is SentinelState.ARMED
    assert any(a.enabled is True for a in actions_of(actions, SetPowerKeepAwake))
    armed = actions_of(actions, WriteActivity)
    assert len(armed) == 1
    assert armed[0].kind == "sentinel_armed"
    assert armed[0].event_id is None

    clock.advance(1.0)
    actions = engine.handle_input(InputKind.MOUSE_MOVE)
    assert engine.state is SentinelState.CAPTURING
    event = engine.current_event
    assert event is not None
    assert event.camera_status == "unavailable"
    assert event.photo_count == 0

    created = actions_of(actions, CreateEvent)
    opened = actions_of(actions, OpenCamera)
    taken = actions_of(actions, TakePhoto)
    assert len(created) == len(opened) == len(taken) == 1
    assert created[0].event_id == event.event_id
    assert opened[0].event_id == event.event_id
    assert taken[0].event_id == event.event_id
    assert taken[0].reason == "initial"

    notices = [a for a in actions if isinstance(a, Notify)]
    assert len(notices) == 1
    assert notices[0].kind == "event_start"
    assert notices[0].message == "哨兵偵測到操作，正在拍攝"
    # 通知必須在第一張照片的動作之前。
    assert actions.index(notices[0]) < actions.index(taken[0])

    result_actions = report_photo_ok(
        engine, clock, is_dark=True, file_size=150_000
    )
    event = engine.current_event
    assert event is not None
    assert event.photo_count == 1
    assert event.camera_status == "ok"
    assert engine.daily_photo_count == 1
    recorded = actions_of(result_actions, RecordPhoto)
    assert len(recorded) == 1
    assert recorded[0].event_id == event.event_id
    assert recorded[0].is_dark is True
    assert recorded[0].file_size == 150_000


def test_inputs_within_one_second_after_arming_are_ignored():
    clock = FakeClock()
    engine = EventEngine(clock)
    engine.arm()

    clock.advance(0.5)
    assert engine.handle_input(InputKind.MOUSE_MOVE) == []
    assert engine.state is SentinelState.ARMED
    assert engine.current_event is None
    assert engine.daily_photo_count == 0

    clock.advance(0.25)
    assert engine.handle_input(InputKind.KEY_DOWN) == []
    assert engine.state is SentinelState.ARMED

    # 啟動後剛好 1 秒的輸入算有效。
    clock.advance(0.25)
    actions = engine.handle_input(InputKind.KEY_DOWN)
    assert engine.state is SentinelState.CAPTURING
    assert len(actions_of(actions, TakePhoto)) == 1


def test_photo_requested_every_ten_seconds_while_input_continues():
    clock = FakeClock()
    engine = EventEngine(clock)
    actions, _ = _start_first_event(engine, clock)
    assert len(actions_of(actions, TakePhoto)) == 1
    report_photo_ok(engine, clock)  # t=1，下一張排程 t=11

    clock.advance(9.5)  # t=10.5
    actions = engine.handle_input(InputKind.MOUSE_MOVE)
    assert actions_of(actions, TakePhoto) == []

    clock.advance(0.5)  # t=11.0
    actions = engine.tick()
    taken = actions_of(actions, TakePhoto)
    assert len(taken) == 1
    assert taken[0].reason == "interval"
    report_photo_ok(engine, clock)

    clock.advance(9.75)  # t=20.75，尚未滿 10 秒
    assert actions_of(engine.tick(), TakePhoto) == []
    assert actions_of(engine.handle_input(InputKind.MOUSE_MOVE), TakePhoto) == []
    assert actions_of(engine.tick(), TakePhoto) == []

    clock.advance(0.25)  # t=21.0
    actions = engine.tick()
    assert len(actions_of(actions, TakePhoto)) == 1
    report_photo_ok(engine, clock)
    assert engine.current_event is not None
    assert engine.current_event.photo_count == 3
    assert engine.state is SentinelState.CAPTURING


def test_input_at_29_seconds_resets_inactivity_timeout():
    clock = FakeClock()
    engine = EventEngine(clock)
    _, event = _start_first_event(engine, clock)  # 事件開始 t=1.0
    report_photo_ok(engine, clock)

    clock.advance(10.0)  # t=11
    assert len(actions_of(engine.tick(), TakePhoto)) == 1
    report_photo_ok(engine, clock)
    clock.advance(10.0)  # t=21
    assert len(actions_of(engine.tick(), TakePhoto)) == 1
    report_photo_ok(engine, clock)

    clock.advance(9.0)  # t=30.0，事件開始後第 29 秒
    engine.handle_input(InputKind.MOUSE_CLICK)
    assert engine.state is SentinelState.CAPTURING

    clock.advance(1.0)  # t=31.0，原本會逾時的時刻；最後輸入在 t=30
    actions = engine.tick()
    assert engine.state is SentinelState.CAPTURING
    assert actions_of(actions, FinishEvent) == []

    clock.advance(29.0)  # t=60.0，距離最後輸入剛好 30 秒
    actions = engine.tick()
    assert engine.state is SentinelState.ARMED
    finished = actions_of(actions, FinishEvent)
    assert len(finished) == 1
    assert finished[0].event_id == event.event_id
    assert finished[0].end_reason == "inactive_timeout"


def test_inactivity_timeout_ends_event_and_releases_camera():
    clock = FakeClock()
    engine = EventEngine(clock)
    _, event = _start_first_event(engine, clock)  # t=1.0
    report_photo_ok(engine, clock)
    assert engine.current_event is not None
    assert engine.current_event.camera_status == "ok"

    clock.advance(29.75)  # t=30.75
    actions = engine.tick()
    assert engine.state is SentinelState.CAPTURING
    assert actions_of(actions, FinishEvent) == []

    clock.advance(0.25)  # t=31.0 = 事件開始後 30 秒
    actions = engine.tick()
    assert engine.state is SentinelState.ARMED
    assert engine.current_event is None
    released = actions_of(actions, ReleaseCamera)
    assert len(released) == 1
    assert released[0].event_id == event.event_id
    assert released[0].reason == "inactive_timeout"
    finished = actions_of(actions, FinishEvent)
    assert len(finished) == 1
    assert finished[0].end_reason == "inactive_timeout"
    assert finished[0].end_time == clock.now()
    assert finished[0].photo_count == 1
    assert finished[0].photo_fail_count == 0
    assert finished[0].camera_status == "ok"
    # 回到 ARMED 仍要防止閒置睡眠，不發出停用電源要求的動作。
    assert actions_of(actions, SetPowerKeepAwake) == []


def test_new_event_after_timeout_has_different_id():
    clock = FakeClock()
    engine = EventEngine(clock)
    _, first_event = _start_first_event(engine, clock)  # t=1.0
    clock.advance(30.0)  # t=31.0
    assert engine.state is SentinelState.CAPTURING
    engine.tick()
    assert engine.state is SentinelState.ARMED

    clock.advance(0.5)
    actions = engine.handle_input(InputKind.KEY_DOWN)
    assert engine.state is SentinelState.CAPTURING
    created = actions_of(actions, CreateEvent)
    assert len(created) == 1
    assert created[0].event_id != first_event.event_id
    assert engine.current_event is not None
    assert engine.current_event.event_id == created[0].event_id
    assert len(actions_of(actions, TakePhoto)) == 1


def test_camera_open_failure_keeps_event_and_marks_camera_failed():
    clock = FakeClock()
    engine = EventEngine(clock)
    _, event = _start_first_event(engine, clock)  # t=1.0

    actions = engine.handle_photo_result(
        PhotoResult(
            event_id=event.event_id,
            ok=False,
            phase="open",
            error="camera busy",
        )
    )
    assert engine.state is SentinelState.ERROR
    snapshot = engine.current_event
    assert snapshot is not None
    assert snapshot.event_id == event.event_id
    assert snapshot.camera_status == "failed"
    assert snapshot.photo_count == 0
    assert snapshot.photo_fail_count == 1

    assert len(actions_of(actions, RecordPhotoFailure)) == 1
    error_logs = [
        a
        for a in actions_of(actions, WriteActivity)
        if a.kind == "camera_error"
    ]
    assert len(error_logs) == 1
    assert error_logs[0].event_id == event.event_id
    assert error_logs[0].detail == "camera busy"
    notices = [
        a for a in actions_of(actions, Notify) if a.kind == "camera_error"
    ]
    assert len(notices) == 1
    assert "攝影機目前無法使用" in notices[0].message
    released = actions_of(actions, ReleaseCamera)
    assert released and released[0].reason == "camera_error"

    # 事件仍在進行：輸入仍會重置無輸入計時。
    clock.advance(5.0)  # t=6.0
    actions = engine.handle_input(InputKind.KEY_DOWN)
    assert engine.state is SentinelState.ERROR
    assert actions_of(actions, TakePhoto) == []
    assert actions_of(actions, OpenCamera) == []

    clock.advance(11.0)  # t=17.0，新事件初次開啟失敗後不重試
    actions = engine.tick()
    assert engine.state is SentinelState.ERROR
    assert actions_of(actions, OpenCamera) == []
    assert actions_of(actions, TakePhoto) == []

    foreground = engine.handle_foreground_change(
        "chrome.exe", "Example", window_key=77
    )
    assert len(actions_of(foreground, WriteActivity)) == 1
    assert foreground[0].kind == "foreground_change"
    assert foreground[0].event_id == event.event_id

    clock.advance(19.0)  # t=36.0 = 最後輸入 t=6 + 30 秒
    actions = engine.tick()
    assert engine.state is SentinelState.ARMED
    finished = actions_of(actions, FinishEvent)
    assert len(finished) == 1
    assert finished[0].event_id == event.event_id
    assert finished[0].end_reason == "inactive_timeout"
    assert finished[0].camera_status == "failed"
    assert finished[0].photo_fail_count == 1
    assert finished[0].photo_count == 0
    assert finished[0].end_time == clock.now()


def test_daily_photo_limit_stops_requests_but_keeps_activity():
    clock = FakeClock()
    engine = EventEngine(
        clock, EngineSettings(daily_photo_limit=2, notify_on_event_start=False)
    )
    _, event = _start_first_event(engine, clock)  # t=1.0
    start_time = event.start_time
    report_photo_ok(engine, clock)  # 第 1 張，t=1.0，下一張 t=11.0

    clock.advance(10.0)  # t=11.0
    actions = engine.tick()
    assert len(actions_of(actions, TakePhoto)) == 1
    actions = report_photo_ok(engine, clock)  # 第 2 張，達到上限
    assert engine.daily_photo_count == 2
    assert len(actions_of(actions, RecordPhoto)) == 1

    cap_logs = [
        a
        for a in actions_of(actions, WriteActivity)
        if a.kind == "photo_skipped_daily_cap"
    ]
    assert len(cap_logs) == 1
    assert cap_logs[0].event_id == event.event_id
    cap_notices = [
        a for a in actions_of(actions, Notify) if a.kind == "daily_photo_cap"
    ]
    assert len(cap_notices) == 1
    released = actions_of(actions, ReleaseCamera)
    assert released and released[0].reason == "daily_cap"
    assert engine.state is SentinelState.CAPTURING

    clock.advance(5.0)  # t=16.0
    actions = engine.handle_input(InputKind.MOUSE_CLICK)
    assert engine.state is SentinelState.CAPTURING
    assert actions_of(actions, TakePhoto) == []
    assert actions_of(actions, OpenCamera) == []

    foreground = engine.handle_foreground_change(
        "chrome.exe", "Example", window_key=10
    )
    assert len(actions_of(foreground, WriteActivity)) == 1
    assert foreground[0].kind == "foreground_change"
    assert foreground[0].event_id == event.event_id

    clock.advance(15.0)  # t=31.0，事件開始後滿 30 秒的統計邊界
    actions = engine.tick()
    assert engine.state is SentinelState.CAPTURING
    assert actions_of(actions, TakePhoto) == []
    buckets = actions_of(actions, WriteInputBucket)
    assert len(buckets) == 1
    assert buckets[0].bucket_start == start_time
    assert buckets[0].key_down_count == 1
    assert buckets[0].mouse_click_count == 1
    assert buckets[0].mouse_move_count == 0

    clock.advance(15.0)  # t=46.0 = 最後輸入 t=16 + 30 秒
    actions = engine.tick()
    assert engine.state is SentinelState.ARMED
    finished = actions_of(actions, FinishEvent)
    assert len(finished) == 1
    assert finished[0].photo_count == 2
    assert finished[0].end_reason == "inactive_timeout"

    # 同一天的新事件：不開啟攝影機、不要求拍照，但仍建立事件與紀錄活動。
    clock.advance(0.5)  # t=46.5
    actions = engine.handle_input(InputKind.KEY_DOWN)
    assert engine.state is SentinelState.CAPTURING
    created = actions_of(actions, CreateEvent)
    assert len(created) == 1
    second_event_id = created[0].event_id
    assert second_event_id != event.event_id
    assert actions_of(actions, OpenCamera) == []
    assert actions_of(actions, TakePhoto) == []
    cap_logs = [
        a
        for a in actions_of(actions, WriteActivity)
        if a.kind == "photo_skipped_daily_cap"
    ]
    assert len(cap_logs) == 1
    assert cap_logs[0].event_id == second_event_id
    assert any(a.kind == "daily_photo_cap" for a in actions_of(actions, Notify))

    foreground = engine.handle_foreground_change(
        "notepad.exe", "New", window_key=11
    )
    assert len(actions_of(foreground, WriteActivity)) == 1
    assert foreground[0].event_id == second_event_id


def test_daily_photo_limit_resets_at_local_midnight():
    wall = datetime(2026, 12, 16, 23, 59, 50, tzinfo=TAIPEI)
    clock = FakeClock(wall=wall)
    engine = EventEngine(clock, EngineSettings(daily_photo_limit=1))
    _, event = _start_first_event(engine, clock)  # 23:59:51，t=1
    actions = report_photo_ok(engine, clock)
    assert engine.daily_photo_count == 1
    assert any(
        a.kind == "daily_photo_cap" for a in actions_of(actions, Notify)
    )
    assert any(
        a.reason == "daily_cap" for a in actions_of(actions, ReleaseCamera)
    )

    clock.advance(4.0)  # t=5，23:59:55
    engine.handle_input(InputKind.MOUSE_MOVE)

    clock.advance(10.0)  # t=15，2026-12-17 00:00:05
    assert clock.now().date().isoformat() == "2026-12-17"
    actions = engine.tick()
    assert engine.state is SentinelState.CAPTURING
    assert engine.daily_photo_count == 0
    assert engine.daily_photo_date.isoformat() == "2026-12-17"
    assert len(actions_of(actions, OpenCamera)) == 1
    taken = actions_of(actions, TakePhoto)
    assert len(taken) == 1
    assert taken[0].reason == "daily_reset"

    actions = report_photo_ok(engine, clock)
    assert engine.daily_photo_count == 1
    assert engine.state is SentinelState.CAPTURING
    assert any(
        a.kind == "daily_photo_cap" for a in actions_of(actions, Notify)
    )
    assert engine.current_event is not None
    assert engine.current_event.event_id == event.event_id


def test_manual_stop_ends_event_releases_camera_and_restores_power():
    clock = FakeClock()
    engine = EventEngine(clock)
    _, event = _start_first_event(engine, clock)  # t=1.0
    report_photo_ok(engine, clock)
    clock.advance(4.0)  # t=5.0

    actions = engine.stop()
    assert engine.state is SentinelState.IDLE
    assert engine.current_event is None
    finished = actions_of(actions, FinishEvent)
    assert len(finished) == 1
    assert finished[0].event_id == event.event_id
    assert finished[0].end_reason == "manual_stop"
    assert finished[0].end_time == clock.now()
    assert finished[0].photo_count == 1
    released = actions_of(actions, ReleaseCamera)
    assert released and released[0].reason == "manual_stop"
    power = actions_of(actions, SetPowerKeepAwake)
    assert power and power[-1].enabled is False
    disarmed = [
        a
        for a in actions_of(actions, WriteActivity)
        if a.kind == "sentinel_disarmed"
    ]
    assert len(disarmed) == 1
    assert disarmed[0].event_id is None

    assert engine.handle_input(InputKind.KEY_DOWN) == []
    assert engine.state is SentinelState.IDLE

    # 重新啟動後，1 秒寬限重新計算。
    engine.arm()
    clock.advance(0.5)
    assert engine.handle_input(InputKind.KEY_DOWN) == []
    clock.advance(0.5)
    engine.handle_input(InputKind.KEY_DOWN)
    assert engine.state is SentinelState.CAPTURING


def test_app_exit_stop_uses_app_exit_end_reason():
    clock = FakeClock()
    engine = EventEngine(clock)
    _, event = _start_first_event(engine, clock)
    report_photo_ok(engine, clock)
    clock.advance(2.0)
    actions = engine.stop(end_reason="app_exit")
    assert engine.state is SentinelState.IDLE
    finished = actions_of(actions, FinishEvent)
    assert len(finished) == 1
    assert finished[0].end_reason == "app_exit"
    assert finished[0].event_id == event.event_id


def test_power_suspend_ends_active_event_with_sleep_then_resume_does_not_continue_it():
    clock = FakeClock()
    engine = EventEngine(clock)
    _actions, event = _start_first_event(engine, clock)
    report_photo_ok(engine, clock)
    clock.advance(2.0)
    end_before = clock.now()

    actions = engine.handle_power_suspend()
    assert engine.state is SentinelState.ARMED
    assert engine.current_event is None
    finished = actions_of(actions, FinishEvent)
    assert len(finished) == 1
    assert finished[0].event_id == event.event_id
    assert finished[0].end_reason == "sleep"
    assert finished[0].end_time == end_before
    releases = actions_of(actions, ReleaseCamera)
    assert releases and releases[0].reason == "sleep"
    activities = actions_of(actions, WriteActivity)
    assert any(
        a.kind == "power_suspend" and a.event_id == event.event_id
        for a in activities
    )
    assert actions_of(actions, SetPowerKeepAwake) == []

    clock.advance(5.0)
    resume_actions = engine.handle_power_resume()
    assert engine.state is SentinelState.ARMED
    assert engine.current_event is None
    assert actions_of(resume_actions, OpenCamera) == []
    assert actions_of(resume_actions, TakePhoto) == []
    assert any(
        a.kind == "power_resume" for a in actions_of(resume_actions, WriteActivity)
    )
    assert any(
        a.enabled is True for a in actions_of(resume_actions, SetPowerKeepAwake)
    )


def test_power_suspend_while_armed_and_idle_logs_without_arming_idle():
    clock = FakeClock()
    engine = EventEngine(clock)
    engine.arm()
    clock.advance(3.0)
    suspend_actions = engine.handle_power_suspend()
    assert engine.state is SentinelState.ARMED
    assert any(
        a.kind == "power_suspend" and a.event_id is None
        for a in actions_of(suspend_actions, WriteActivity)
    )
    resume_actions = engine.handle_power_resume()
    assert engine.state is SentinelState.ARMED
    assert any(
        a.enabled is True for a in actions_of(resume_actions, SetPowerKeepAwake)
    )

    idle_engine = EventEngine(clock)
    idle_actions = idle_engine.handle_power_resume()
    assert idle_engine.state is SentinelState.IDLE
    assert actions_of(idle_actions, SetPowerKeepAwake) == []
    assert any(
        a.kind == "power_resume" for a in actions_of(idle_actions, WriteActivity)
    )


def test_session_lock_and_unlock_log_activity_without_changing_state():
    clock = FakeClock()
    engine = EventEngine(clock)
    engine.arm()
    clock.advance(1.0)
    locked = engine.handle_session_lock()
    assert engine.state is SentinelState.ARMED
    activities = actions_of(locked, WriteActivity)
    assert len(activities) == 1
    assert activities[0].kind == "session_lock"
    assert activities[0].event_id is None

    clock.advance(1.0)
    start_actions = engine.handle_input(InputKind.KEY_DOWN)
    assert engine.state is SentinelState.CAPTURING
    event = engine.current_event
    assert event is not None
    assert CreateEvent in [type(action) for action in start_actions]
    unlocked = engine.handle_session_unlock()
    assert engine.state is SentinelState.CAPTURING
    assert engine.current_event is not None
    activities = actions_of(unlocked, WriteActivity)
    assert len(activities) == 1
    assert activities[0].kind == "session_unlock"
    assert activities[0].event_id == event.event_id


def test_disk_low_at_event_start_skips_photos_logs_notifies_and_recovers_next_event():
    clock = FakeClock()
    free_bytes = [DISK_LOW_THRESHOLD_BYTES - 1]
    engine = EventEngine(clock, disk_free_provider=lambda: free_bytes[0])
    engine.arm()
    clock.advance(1.0)
    actions = engine.handle_input(InputKind.KEY_DOWN)
    assert engine.state is SentinelState.ERROR
    event = engine.current_event
    assert event is not None
    assert event.photo_count == 0
    assert actions_of(actions, CreateEvent)
    assert actions_of(actions, OpenCamera) == []
    assert actions_of(actions, TakePhoto) == []
    notices = [a for a in actions if isinstance(a, Notify)]
    assert len(notices) == 1
    assert notices[0].kind == NOTIFY_DISK_LOW
    disk_activity = [
        a
        for a in actions_of(actions, WriteActivity)
        if a.kind == "disk_low"
    ]
    assert len(disk_activity) == 1
    assert disk_activity[0].event_id == event.event_id

    # 事件仍會記錄到無輸入逾時才結束，不會因磁碟不足就提前關閉。
    clock.advance(30.0)
    actions = engine.tick()
    assert engine.state is SentinelState.ARMED
    assert engine.current_event is None
    assert actions_of(actions, FinishEvent)[0].end_reason == "inactive_timeout"

    # 空間恢復後，下一個事件重新嘗試拍照。
    free_bytes[0] = DISK_LOW_THRESHOLD_BYTES
    clock.advance(1.0)
    actions = engine.handle_input(InputKind.MOUSE_MOVE)
    assert engine.state is SentinelState.CAPTURING
    assert actions_of(actions, OpenCamera)
    assert actions_of(actions, TakePhoto)
    assert not any(
        a.kind == "disk_low" for a in actions_of(actions, WriteActivity)
    )


def test_disk_low_before_scheduled_photo_stops_photos_and_releases_camera():
    clock = FakeClock()
    free_bytes = [DISK_LOW_THRESHOLD_BYTES]
    engine = EventEngine(clock, disk_free_provider=lambda: free_bytes[0])
    _actions, event = _start_first_event(engine, clock)
    report_photo_ok(engine, clock)
    assert engine.state is SentinelState.CAPTURING

    free_bytes[0] = DISK_LOW_THRESHOLD_BYTES - 1
    clock.advance(10.0)
    actions = engine.tick()
    assert engine.state is SentinelState.ERROR
    assert engine.current_event is not None
    assert engine.current_event.event_id == event.event_id
    assert actions_of(actions, TakePhoto) == []
    releases = actions_of(actions, ReleaseCamera)
    assert len(releases) == 1
    assert releases[0].reason == "disk_low"
    notices = [a for a in actions if isinstance(a, Notify)]
    assert [n.kind for n in notices] == [NOTIFY_DISK_LOW]
    assert any(
        a.kind == "disk_low" and a.event_id == event.event_id
        for a in actions_of(actions, WriteActivity)
    )

    # 後續 tick 不會重複寫入或再送拍照請求。
    clock.advance(0.5)
    later = engine.tick()
    assert actions_of(later, TakePhoto) == []
    assert [
        a.kind for a in actions_of(later, WriteActivity) if a.kind == "disk_low"
    ] == []


def test_stop_from_armed_goes_idle_without_finishing_event():
    clock = FakeClock()
    engine = EventEngine(clock)
    engine.arm()
    actions = engine.stop()
    assert engine.state is SentinelState.IDLE
    assert actions_of(actions, FinishEvent) == []
    assert actions_of(actions, ReleaseCamera) == []
    power = actions_of(actions, SetPowerKeepAwake)
    assert power and power[-1].enabled is False
    assert any(
        a.kind == "sentinel_disarmed" for a in actions_of(actions, WriteActivity)
    )


def test_input_buckets_count_types_in_thirty_second_windows():
    clock = FakeClock()
    engine = EventEngine(clock)
    _, event = _start_first_event(engine, clock)  # t=1.0，KEY_DOWN
    start_time = event.start_time

    clock.advance(9.0)  # t=10.0
    engine.handle_input(InputKind.MOUSE_CLICK)
    clock.advance(5.0)  # t=15.0
    engine.handle_input(InputKind.MOUSE_MOVE)
    engine.handle_input(InputKind.MOUSE_MOVE)

    clock.advance(16.0)  # t=31.0，事件開始後滿 30 秒
    actions = engine.tick()
    assert engine.state is SentinelState.CAPTURING
    first = actions_of(actions, WriteInputBucket)
    assert len(first) == 1
    assert first[0].event_id == event.event_id
    assert first[0].bucket_start == start_time
    assert first[0].key_down_count == 1
    assert first[0].mouse_click_count == 1
    assert first[0].mouse_move_count == 2

    clock.advance(1.0)  # t=32.0
    engine.handle_input(InputKind.MOUSE_MOVE)
    clock.advance(1.0)  # t=33.0
    actions = engine.stop()
    second = actions_of(actions, WriteInputBucket)
    assert len(second) == 1
    assert second[0].event_id == event.event_id
    assert second[0].bucket_start == start_time + timedelta(seconds=30)
    assert second[0].key_down_count == 0
    assert second[0].mouse_click_count == 0
    assert second[0].mouse_move_count == 1


def test_foreground_changes_dedupe_and_respect_title_setting():
    clock = FakeClock()
    engine = EventEngine(clock)

    assert engine.handle_foreground_change("chrome.exe", "GitHub", window_key=1) == []
    engine.arm()
    actions = engine.handle_foreground_change("chrome.exe", "GitHub", window_key=1)
    assert len(actions) == 1
    assert actions[0].kind == "foreground_change"
    assert actions[0].event_id is None
    assert actions[0].window_title == "GitHub"

    clock.advance(0.5)
    assert (
        engine.handle_foreground_change(
            "chrome.exe", "GitHub - 通知", window_key=1
        )
        == []
    )
    clock.advance(0.5)  # 距離上次紀錄剛好 1 秒，可以再記。
    actions = engine.handle_foreground_change(
        "chrome.exe", "GitHub - 通知", window_key=1
    )
    assert len(actions) == 1
    clock.advance(0.1)
    assert (
        len(
            engine.handle_foreground_change(
                "notepad.exe", "記事本", window_key=2
            )
        )
        == 1
    )
    long_title_actions = engine.handle_foreground_change(
        "notepad.exe", "標" * 250, window_key=3
    )
    assert len(long_title_actions[0].window_title) == 200

    clock.advance(1.0)  # t=2.1
    engine.handle_input(InputKind.KEY_DOWN)
    assert engine.state is SentinelState.CAPTURING
    event_id = engine.current_event.event_id
    actions = engine.handle_foreground_change(
        "chrome.exe", "Secret Window Title", window_key=4
    )
    assert actions[0].event_id == event_id
    assert actions[0].kind == "foreground_change"

    engine.stop()
    assert engine.handle_foreground_change("chrome.exe", "after", window_key=5) == []

    # 關閉「記錄視窗標題」時，只記錄程序名稱。
    clock2 = FakeClock()
    no_title_engine = EventEngine(
        clock2, EngineSettings(record_window_title=False)
    )
    no_title_engine.arm()
    actions = no_title_engine.handle_foreground_change(
        "chrome.exe", "不應寫入的標題", window_key=1
    )
    assert len(actions) == 1
    assert actions[0].process_name == "chrome.exe"
    assert actions[0].window_title is None


def test_camera_capture_failure_retries_every_ten_seconds():
    clock = FakeClock()
    engine = EventEngine(clock)
    _, event = _start_first_event(engine, clock)  # t=1.0
    report_photo_ok(engine, clock)
    clock.advance(10.0)  # t=11.0
    assert len(actions_of(engine.tick(), TakePhoto)) == 1

    actions = engine.handle_photo_result(
        PhotoResult(
            event_id=event.event_id,
            ok=False,
            phase="capture",
            error="read failed",
        )
    )
    assert engine.state is SentinelState.ERROR
    snapshot = engine.current_event
    assert snapshot is not None
    assert snapshot.camera_status == "failed"
    assert snapshot.photo_fail_count == 1
    assert any(a.reason == "camera_error" for a in actions_of(actions, ReleaseCamera))

    clock.advance(9.5)  # t=20.5
    actions = engine.tick()
    assert engine.state is SentinelState.ERROR
    assert actions_of(actions, TakePhoto) == []
    assert actions_of(actions, OpenCamera) == []

    clock.advance(0.5)  # t=21.0 = 失敗後 10 秒
    actions = engine.tick()
    assert engine.state is SentinelState.ERROR
    assert len(actions_of(actions, OpenCamera)) == 1
    taken = actions_of(actions, TakePhoto)
    assert len(taken) == 1
    assert taken[0].reason == "retry"

    actions = report_photo_ok(engine, clock)  # t=21.0
    assert engine.state is SentinelState.CAPTURING
    snapshot = engine.current_event
    assert snapshot is not None
    assert snapshot.photo_count == 2
    # 本次事件曾失敗，camera_status 保留 failed。
    assert snapshot.camera_status == "failed"
    assert len(actions_of(actions, RecordPhoto)) == 1

    engine.handle_input(InputKind.MOUSE_MOVE)
    clock.advance(10.0)  # t=31.0
    actions = engine.tick()
    assert engine.state is SentinelState.CAPTURING
    assert len(actions_of(actions, TakePhoto)) == 1
    report_photo_ok(engine, clock)
    assert engine.current_event.photo_count == 3
    assert engine.current_event.camera_status == "failed"


def test_daily_count_can_be_seeded_from_storage():
    clock = FakeClock()
    engine = EventEngine(
        clock,
        EngineSettings(daily_photo_limit=1),
        daily_photo_count=1,
    )
    engine.arm()
    clock.advance(1.0)
    actions = engine.handle_input(InputKind.KEY_DOWN)
    assert engine.state is SentinelState.CAPTURING
    assert len(actions_of(actions, CreateEvent)) == 1
    assert actions_of(actions, OpenCamera) == []
    assert actions_of(actions, TakePhoto) == []
    assert any(
        a.kind == "photo_skipped_daily_cap"
        for a in actions_of(actions, WriteActivity)
    )
    assert any(a.kind == "daily_photo_cap" for a in actions_of(actions, Notify))


def test_event_start_notification_can_be_disabled():
    clock = FakeClock()
    engine = EventEngine(
        clock, EngineSettings(notify_on_event_start=False)
    )
    engine.arm()
    clock.advance(1.0)
    actions = engine.handle_input(InputKind.KEY_DOWN)
    assert any(a.kind == "event_start" for a in actions_of(actions, Notify)) is False
    assert len(actions_of(actions, TakePhoto)) == 1


def test_invalid_photo_result_is_rejected():
    with pytest.raises(ValueError):
        PhotoResult(event_id="evt", ok=True)
    with pytest.raises(ValueError):
        PhotoResult(event_id="evt", ok=False, phase="unknown")
