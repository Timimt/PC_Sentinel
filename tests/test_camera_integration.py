from __future__ import annotations

import queue
from datetime import datetime

from camera import CameraWorker
from event_engine import (
    EngineSettings,
    EventEngine,
    InputKind,
    OpenCamera,
    RecordPhoto,
    ReleaseCamera,
    SentinelState,
    TakePhoto,
)
from tests.helpers import TAIPEI, FakeClock, actions_of
from tests.test_camera import FakeCapture, _frame


def test_event_engine_to_camera_worker_initial_interval_and_manual_stop(tmp_path):
    clock = FakeClock(wall=datetime(2026, 12, 17, 10, 0, 0, tzinfo=TAIPEI))
    engine = EventEngine(clock, EngineSettings())
    photo_results: "queue.Queue" = queue.Queue()
    release_results: "queue.Queue" = queue.Queue()
    fake = FakeCapture(
        clock=clock,
        seconds_per_read=0.06,
        provider=lambda index: (True, _frame(100)),
    )
    worker = CameraWorker(
        root_dir=tmp_path,
        photos_root=tmp_path / "Photos",
        camera_index=0,
        clock=clock,
        capture_factory=lambda index, backend: fake,
        on_photo_result=photo_results.put,
        on_release_result=release_results.put,
    )

    def dispatch_camera_actions(actions):
        for action in actions:
            if isinstance(action, (OpenCamera, TakePhoto, ReleaseCamera)):
                worker.submit_action(action)

    try:
        engine.arm()
        clock.advance(1.0)
        actions = engine.handle_input(InputKind.KEY_DOWN)
        assert engine.state is SentinelState.CAPTURING
        assert len(actions_of(actions, OpenCamera)) == 1
        assert len(actions_of(actions, TakePhoto)) == 1
        # 引擎交給協調層的 OpenCamera 帶著事件開始時間，攝影機執行緒可據此建資料夾。
        assert actions_of(actions, OpenCamera)[0].start_time == clock.now()
        dispatch_camera_actions(actions)

        first = photo_results.get(timeout=5.0)
        assert first.ok is True
        assert first.event_id == engine.current_event.event_id
        first_file = tmp_path / first.file_path
        assert first_file.is_file()
        assert first.file_path.startswith(
            "Photos/2026-12-17/Event_20261217_100001/"
        )
        result_actions = engine.handle_photo_result(first)
        recorded = actions_of(result_actions, RecordPhoto)
        assert len(recorded) == 1
        assert recorded[0].file_path == first.file_path
        assert engine.current_event.photo_count == 1
        assert engine.current_event.camera_status == "ok"
        assert worker.wait_idle(2.0) is True

        # 下一次拍攝排程以實際拍攝的 monotonic 時間 + 10 秒為準。
        clock.advance(10.0)
        actions = engine.tick(clock.monotonic())
        assert len(actions_of(actions, OpenCamera)) == 0
        assert len(actions_of(actions, TakePhoto)) == 1
        dispatch_camera_actions(actions)

        second = photo_results.get(timeout=5.0)
        assert second.ok is True
        assert second.event_id == first.event_id
        assert (tmp_path / second.file_path).is_file()
        engine.handle_photo_result(second)
        assert engine.current_event.photo_count == 2
        assert worker.wait_idle(2.0) is True

        actions = engine.stop(clock.monotonic())
        assert engine.state is SentinelState.IDLE
        dispatch_camera_actions(actions)
        release = release_results.get(timeout=5.0)
        assert release.event_id == first.event_id
        assert release.reason == "manual_stop"
        assert release.released is True
        assert fake.release_calls == 1
        assert worker.wait_idle(2.0) is True
    finally:
        worker.close()
