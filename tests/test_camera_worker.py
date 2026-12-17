from __future__ import annotations

import queue
import threading

import cv2
import pytest

from camera import (
    CameraError,
    CameraReleaseResult,
    CameraWorker,
)
from event_engine import OpenCamera, ReleaseCamera, TakePhoto
from tests.helpers import FakeClock
from tests.test_camera import FakeCapture, _frame


def _make_worker(tmp_path, fake, clock, results, releases):
    return CameraWorker(
        root_dir=tmp_path,
        photos_root=tmp_path / "Photos",
        camera_index=0,
        clock=clock,
        capture_factory=lambda index, backend: fake,
        on_photo_result=results.put,
        on_release_result=releases.put,
    )


def test_worker_open_take_and_release_flow(tmp_path):
    clock = FakeClock()
    fake = FakeCapture(
        clock=clock,
        seconds_per_read=0.06,
        provider=lambda index: (True, _frame(100)),
    )
    results: "queue.Queue" = queue.Queue()
    releases: "queue.Queue" = queue.Queue()
    worker = _make_worker(tmp_path, fake, clock, results, releases)
    try:
        start_time = clock.now()
        worker.submit_action(OpenCamera("evt-1", start_time=start_time))
        worker.submit_action(TakePhoto("evt-1", "initial"))
        result = results.get(timeout=5.0)

        assert result.event_id == "evt-1"
        assert result.ok is True
        assert result.phase == "capture"
        assert result.file_path.startswith(
            "Photos/2026-12-16/Event_20261216_221000/"
        )
        assert result.file_path.endswith(".jpg")
        saved_path = tmp_path / result.file_path
        assert saved_path.is_file()
        assert saved_path.stat().st_size == result.file_size > 0
        assert result.is_dark is False
        assert result.taken_at_monotonic == pytest.approx(clock.monotonic())
        assert fake.settings[cv2.CAP_PROP_FRAME_WIDTH] == 1280
        assert fake.settings[cv2.CAP_PROP_FRAME_HEIGHT] == 720
        assert fake.read_calls == 31  # 30 張暖機丟棄 + 1 張照片
        assert worker.wait_idle(2.0) is True

        worker.submit_action(ReleaseCamera("evt-1", "manual_stop"))
        release = releases.get(timeout=5.0)
        assert isinstance(release, CameraReleaseResult)
        assert release.event_id == "evt-1"
        assert release.reason == "manual_stop"
        assert release.released is True
        assert fake.release_calls == 1
        assert worker.wait_idle(2.0) is True
    finally:
        worker.close()
    assert worker.is_alive is False
    assert fake.release_calls == 1


def test_worker_open_failure_is_phase_open_and_paired_take_is_skipped(tmp_path):
    clock = FakeClock()
    fake = FakeCapture(opened=False)
    results: "queue.Queue" = queue.Queue()
    releases: "queue.Queue" = queue.Queue()
    worker = _make_worker(tmp_path, fake, clock, results, releases)
    try:
        worker.submit_action(
            OpenCamera("evt-fail", start_time=clock.now())
        )
        worker.submit_action(TakePhoto("evt-fail", "initial"))
        result = results.get(timeout=5.0)
        assert result.ok is False
        assert result.phase == "open"
        assert "無法開啟" in (result.error or "")
        assert worker.wait_idle(2.0) is True
        # 開啟失敗不會再為同一組請求多回報一次 capture 失敗。
        assert results.empty()
        assert fake.read_calls == 0
        assert fake.release_calls == 1

        worker.submit_action(ReleaseCamera("evt-fail", "inactive_timeout"))
        release = releases.get(timeout=5.0)
        assert release.released is True
        assert worker.wait_idle(2.0) is True
        assert fake.release_calls == 1
    finally:
        worker.close()


def test_worker_capture_read_failure_releases_and_reports_capture(tmp_path):
    clock = FakeClock()
    ok = (True, _frame(80))
    fake = FakeCapture(
        [ok] * 30 + [(False, None)],
        clock=clock,
        seconds_per_read=0.06,
    )
    results: "queue.Queue" = queue.Queue()
    releases: "queue.Queue" = queue.Queue()
    worker = _make_worker(tmp_path, fake, clock, results, releases)
    try:
        worker.submit_action(OpenCamera("evt-fail", start_time=clock.now()))
        worker.submit_action(TakePhoto("evt-fail", "initial"))
        result = results.get(timeout=5.0)
        assert result.ok is False
        assert result.phase == "capture"
        assert "讀取" in (result.error or "")
        assert fake.release_calls == 1
        assert worker.wait_idle(2.0) is True
        assert list((tmp_path / "Photos").rglob("*.jpg")) == []

        worker.submit_action(ReleaseCamera("evt-fail", "camera_error"))
        release = releases.get(timeout=5.0)
        assert release.released is True
        assert worker.wait_idle(2.0) is True
    finally:
        worker.close()


class BlockingCapture(FakeCapture):
    """第一次 read 先卡住，讓測試可在暖機期間送出 ReleaseCamera。"""

    def __init__(self, clock: FakeClock) -> None:
        super().__init__(clock=clock, seconds_per_read=0.06)
        self.read_started = threading.Event()
        self.gate = threading.Event()

    def read(self):
        self.read_calls += 1
        self.read_started.set()
        if not self.gate.wait(timeout=5.0):
            raise TimeoutError("測試 gate 逾時")
        return True, _frame(100)


def test_worker_release_during_warmup_cancels_photo_promptly(tmp_path):
    clock = FakeClock()
    fake = BlockingCapture(clock)
    results: "queue.Queue" = queue.Queue()
    releases: "queue.Queue" = queue.Queue()
    worker = _make_worker(tmp_path, fake, clock, results, releases)
    try:
        worker.submit_action(OpenCamera("evt-cancel", start_time=clock.now()))
        assert fake.read_started.wait(2.0) is True
        worker.submit_action(TakePhoto("evt-cancel", "initial"))
        worker.submit_action(ReleaseCamera("evt-cancel", "manual_stop"))
        fake.gate.set()

        release = releases.get(timeout=5.0)
        assert release.event_id == "evt-cancel"
        assert release.reason == "manual_stop"
        assert release.released is True
        assert worker.wait_idle(2.0) is True
        assert results.empty() is True
        # 暖機中取消：只讀了那一個已開始的畫面，未產生照片。
        assert fake.read_calls == 1
        assert list((tmp_path / "Photos").rglob("*.jpg")) == []
        assert fake.release_calls == 1
    finally:
        worker.close()


def test_worker_close_releases_leftover_open_session(tmp_path):
    clock = FakeClock()
    fake = FakeCapture(
        clock=clock,
        seconds_per_read=0.06,
        provider=lambda index: (True, _frame(100)),
    )
    results: "queue.Queue" = queue.Queue()
    releases: "queue.Queue" = queue.Queue()
    worker = _make_worker(tmp_path, fake, clock, results, releases)
    worker.submit_action(OpenCamera("evt-left", start_time=clock.now()))
    assert worker.wait_idle(2.0) is True
    assert fake.release_calls == 0
    worker.close()
    assert worker.is_alive is False
    assert fake.release_calls == 1
    with pytest.raises(CameraError):
        worker.submit_action(ReleaseCamera("evt-left", "manual_stop"))


def test_worker_release_without_open_session_confirms_released(tmp_path):
    clock = FakeClock()
    releases: "queue.Queue" = queue.Queue()
    worker = CameraWorker(
        root_dir=tmp_path,
        photos_root=tmp_path / "Photos",
        clock=clock,
        on_release_result=releases.put,
    )
    try:
        worker.submit_action(ReleaseCamera("evt-none", "inactive_timeout"))
        release = releases.get(timeout=5.0)
        assert release.released is True
        assert release.reason == "inactive_timeout"
        assert worker.wait_idle(2.0) is True
    finally:
        worker.close()
