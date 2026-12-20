from __future__ import annotations

from datetime import datetime
from typing import Callable

import cv2
import numpy as np
import pytest

from camera import (
    CAPTURE_HEIGHT,
    CAPTURE_WIDTH,
    DARK_BRIGHTNESS_THRESHOLD,
    CameraError,
    CameraNotColorError,
    CameraOpenError,
    CameraReadError,
    CameraSession,
    CapturedPhoto,
    encode_jpeg,
    ensure_color_frame,
    enumerate_color_cameras,
    event_folder_path,
    measure_brightness,
    photo_filename,
    save_captured_frame,
)
from tests.helpers import TAIPEI, FakeClock


def _frame(value: int = 100, width: int = 24, height: int = 16) -> np.ndarray:
    return np.full((height, width, 3), value, dtype=np.uint8)


class FakeCapture:
    """不碰硬體的 OpenCV VideoCapture 替身。"""

    def __init__(
        self,
        responses: list[tuple[bool, object]] | None = None,
        *,
        provider: Callable[[int], tuple[bool, object]] | None = None,
        opened: bool = True,
        clock: FakeClock | None = None,
        seconds_per_read: float = 0.0,
        release_closes: bool = True,
    ) -> None:
        self._responses = responses or []
        self._provider = provider
        self._opened = opened
        self._clock = clock
        self._seconds_per_read = seconds_per_read
        self._release_closes = release_closes
        self.read_calls = 0
        self.release_calls = 0
        self.settings: dict[int, float] = {}

    def isOpened(self) -> bool:
        return self._opened

    def set(self, prop: int, value: float) -> bool:
        self.settings[prop] = value
        return True

    def read(self) -> tuple[bool, object]:
        index = self.read_calls
        self.read_calls += 1
        if self._clock is not None and self._seconds_per_read:
            self._clock.advance(self._seconds_per_read)
        if self._provider is not None:
            return self._provider(index)
        if index < len(self._responses):
            return self._responses[index]
        if self._responses:
            return self._responses[-1]
        return False, None

    def release(self) -> None:
        self.release_calls += 1
        if self._release_closes:
            self._opened = False


def _open_session(fake: FakeCapture, *, clock: FakeClock | None = None) -> CameraSession:
    session = CameraSession(
        0,
        clock=clock or FakeClock(),
        capture_factory=lambda index, backend: fake,
    )
    session.open()
    return session


def test_open_uses_cap_dshow_and_requests_1280x720():
    fake = FakeCapture()
    calls: list[tuple[int, int]] = []
    session = CameraSession(
        1,
        capture_factory=lambda index, backend: (
            calls.append((index, backend)) or fake
        ),
    )
    session.open()
    try:
        assert calls == [(1, cv2.CAP_DSHOW)]
        assert fake.settings[cv2.CAP_PROP_FRAME_WIDTH] == CAPTURE_WIDTH == 1280
        assert fake.settings[cv2.CAP_PROP_FRAME_HEIGHT] == CAPTURE_HEIGHT == 720
        assert session.is_open is True
    finally:
        assert session.release() is True
    assert session.is_open is False


def test_open_failure_raises_clear_error_and_releases_candidate():
    fake = FakeCapture(opened=False)
    session = CameraSession(
        0, capture_factory=lambda index, backend: fake
    )
    with pytest.raises(CameraOpenError) as excinfo:
        session.open()
    assert "占用" in str(excinfo.value)
    assert "隱私權" in str(excinfo.value)
    assert fake.release_calls == 1
    assert session.release() is True

    def raising_factory(index, backend):
        raise OSError("driver error")

    raising = CameraSession(0, capture_factory=raising_factory)
    with pytest.raises(CameraOpenError):
        raising.open()
    assert raising.release() is True


def test_warmup_waits_at_least_1_5_seconds_even_if_frames_are_fast():
    clock = FakeClock()
    fake = FakeCapture(
        clock=clock,
        seconds_per_read=0.01,
        provider=lambda index: (True, _frame()),
    )
    session = _open_session(fake, clock=clock)
    try:
        warmup = session.warm_up()
    finally:
        session.release()
    assert warmup.discarded_frames >= 30
    assert warmup.discarded_frames > 30
    assert warmup.elapsed_seconds >= 1.5
    assert fake.read_calls == warmup.discarded_frames


def test_warmup_discards_at_least_30_frames_and_first_photo_is_fresh(tmp_path):
    clock = FakeClock()
    fake = FakeCapture(
        clock=clock,
        seconds_per_read=0.06,
        provider=lambda index: (True, _frame(5 if index < 30 else 100)),
    )
    session = _open_session(fake, clock=clock)
    out_dir = tmp_path / "照片_測試"
    try:
        warmup = session.warm_up()
        assert warmup.discarded_frames == 30
        assert warmup.elapsed_seconds >= 1.5
        captured = session.capture_photo(out_dir)
    finally:
        session.release()
    assert fake.read_calls == 31
    assert captured.brightness == pytest.approx(100.0)
    assert captured.is_dark is False
    assert captured.taken_at_monotonic == pytest.approx(clock.monotonic())
    assert captured.file_path.name == photo_filename(captured.taken_at)
    assert (captured.width, captured.height) == (24, 16)


def test_dark_frame_at_threshold_and_unicode_path(tmp_path):
    dark_dir = tmp_path / "使用者_中文" / "照片"
    taken_at = datetime(2026, 12, 17, 9, 8, 7, 654321, tzinfo=TAIPEI)
    dark = save_captured_frame(_frame(10), dark_dir / "暗.jpg", taken_at)
    assert isinstance(dark, CapturedPhoto)
    assert dark.is_dark is True
    assert dark.brightness == pytest.approx(10.0)
    assert dark.file_path.is_file()
    assert dark.file_size > 0
    assert dark.file_size == dark.file_path.stat().st_size
    raw = dark.file_path.read_bytes()
    assert raw[:2] == b"\xff\xd8"
    decoded = cv2.imdecode(np.frombuffer(raw, dtype=np.uint8), cv2.IMREAD_COLOR)
    assert decoded is not None

    # 等於 15 不算「低於 15」。
    brighter = save_captured_frame(_frame(15), dark_dir / "邊界.jpg", taken_at)
    assert brighter.brightness == pytest.approx(DARK_BRIGHTNESS_THRESHOLD)
    assert brighter.is_dark is False
    assert (brighter.width, brighter.height) == (24, 16)


def test_save_uses_python_open_not_cv2_imwrite(tmp_path, monkeypatch):
    def forbidden_imwrite(*args, **kwargs):
        raise AssertionError("不得使用 cv2.imwrite")

    monkeypatch.setattr(cv2, "imwrite", forbidden_imwrite)
    captured = save_captured_frame(
        _frame(80),
        tmp_path / "照片" / "中文檔名.jpg",
        datetime(2026, 12, 17, 9, 8, 7, 123000, tzinfo=TAIPEI),
    )
    assert captured.file_path.is_file()
    assert captured.file_size > 0


def test_capture_read_failure_writes_nothing_and_never_reuses_old_frame(tmp_path):
    clock = FakeClock()
    ok = (True, _frame(80))
    responses = [ok] * 31 + [(False, None)]
    fake = FakeCapture(responses, clock=clock, seconds_per_read=0.06)
    session = _open_session(fake, clock=clock)
    out_dir = tmp_path / "照片_失敗"
    try:
        warmup = session.warm_up()
        assert warmup.discarded_frames == 30
        first = session.capture_photo(out_dir)
        assert first.file_path.is_file()
        assert len(list(out_dir.glob("*.jpg"))) == 1

        with pytest.raises(CameraReadError):
            session.capture_photo(out_dir)
        # 第二張讀取失敗：不新增檔案，也不把第一張舊畫面當成新照片。
        assert len(list(out_dir.glob("*.jpg"))) == 1
        assert fake.read_calls == 32
    finally:
        session.release()


def test_read_failure_during_warmup_is_an_error_and_leaves_no_photo(tmp_path):
    clock = FakeClock()
    fake = FakeCapture([(False, None)], clock=clock, seconds_per_read=0.06)
    session = _open_session(fake, clock=clock)
    out_dir = tmp_path / "照片_暖機失敗"
    try:
        with pytest.raises(CameraReadError):
            session.warm_up()
        with pytest.raises(CameraError):
            session.capture_photo(out_dir)
        assert list(out_dir.glob("*.jpg")) == []
    finally:
        session.release()


def test_grayscale_frame_is_rejected_as_ir_not_color():
    grayscale = np.full((16, 24), 100, dtype=np.uint8)
    with pytest.raises(CameraNotColorError):
        ensure_color_frame(grayscale)
    # 灰階矩陣本身可以量亮度，但不能當成彩色攝影機畫面存檔。
    assert measure_brightness(grayscale) == pytest.approx(100.0)


def test_release_must_confirm_isOpened_false():
    fake = FakeCapture(release_closes=False)
    session = _open_session(fake)
    try:
        assert session.release() is False
        assert session.is_open is True
        assert fake.release_calls == 1
        fake._release_closes = True
        assert session.release() is True
        assert session.is_open is False
        assert fake.release_calls == 2
        # 已釋放後再次呼叫不會重複 release。
        assert session.release() is True
        assert fake.release_calls == 2
    finally:
        fake._release_closes = True
        session.release()


def test_enumerate_color_cameras_skips_grayscale_and_opens_all_with_dshow():
    gray = np.full((16, 24), 100, dtype=np.uint8)
    color_a = _frame(80, width=24, height=16)
    color_b = _frame(90, width=32, height=18)
    captures = {
        0: FakeCapture([(True, gray)]),
        1: FakeCapture([(True, color_a)]),
        2: FakeCapture([(True, color_b)], opened=False),
        3: FakeCapture([(True, color_b)]),
    }
    calls: list[tuple[int, int]] = []

    def factory(index: int, backend: int):
        calls.append((index, backend))
        return captures[index]

    devices = enumerate_color_cameras(capture_factory=factory)
    assert [(d.index, d.width, d.height) for d in devices] == [
        (1, 24, 16),
        (3, 32, 18),
    ]
    assert calls == [(i, cv2.CAP_DSHOW) for i in (0, 1, 2, 3)]
    # 每個被開啟的 capture 最後都呼叫 release()。
    assert captures[0].release_calls == 1
    assert captures[1].release_calls == 1
    assert captures[2].release_calls == 1
    assert captures[3].release_calls == 1


def test_enumerate_forgiving_of_factory_exceptions_and_attempts_multiple_reads():
    color = _frame(100, width=10, height=8)

    class FlakyFake(FakeCapture):
        def read(self):
            self.read_calls += 1
            return (True, color) if self.read_calls >= 2 else (False, None)

    failed = FakeCapture(opened=False)
    flaky = FlakyFake()

    def factory(index, backend):
        if index == 0:
            raise OSError("no device")
        if index == 1:
            return failed
        if index == 2:
            return flaky
        return None

    devices = enumerate_color_cameras(capture_factory=factory)
    assert [(d.index, d.width, d.height) for d in devices] == [(2, 10, 8)]
    assert flaky.release_calls == 1


def test_photo_filename_and_event_folder_path_helpers():
    when = datetime(2026, 12, 17, 9, 8, 7, 654321, tzinfo=TAIPEI)
    assert photo_filename(when) == "20261217_090807_654.jpg"
    folder = event_folder_path(r"C:\Data\Photos", when)
    assert folder.parts[-2:] == ("2026-12-17", "Event_20261217_090807")


def test_encode_jpeg_returns_nonempty_bytes_and_save_rejects_grayscale(tmp_path):
    data = encode_jpeg(_frame(40, width=8, height=6))
    assert data[:2] == b"\xff\xd8"
    with pytest.raises(CameraNotColorError):
        save_captured_frame(
            np.full((5, 5), 20, dtype=np.uint8),
            tmp_path / "gray.jpg",
            datetime(2026, 12, 17, 9, 8, 7, 654000, tzinfo=TAIPEI),
        )
