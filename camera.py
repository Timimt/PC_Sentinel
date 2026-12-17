"""攝影機開啟、暖機、拍攝、存檔與釋放（OpenCV）。

這個模組只處理攝影機本身與影像檔，不知道事件狀態或資料庫。
攝影機必須在事件期間開啟；呼叫端負責在事件結束時呼叫 release() 並確認回傳值。

本機的 ACER FHD 攝影機以 CAP_DSHOW 開啟時會忽略 1280×720 的要求，實際回傳
1920×1080；使用者已於 2026-12-17 確認接受此筆電以原生解析度拍攝，並同意
在文件註明。CapturedPhoto.width / height 會記錄實際解析度。
"""

from __future__ import annotations

import logging
import os
import queue
import threading
import time
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Sequence

import cv2

from clock import Clock, SystemClock
from event_engine import OpenCamera, PhotoResult, ReleaseCamera, TakePhoto

CAPTURE_WIDTH = 1280
CAPTURE_HEIGHT = 720
JPEG_QUALITY = 90
WARMUP_DISCARD_FRAMES = 30
WARMUP_MIN_SECONDS = 1.5
DARK_BRIGHTNESS_THRESHOLD = 15.0
DEFAULT_CAMERA_INDICES = (0, 1, 2, 3)
ENUMERATION_READ_ATTEMPTS = 5

CaptureFactory = Callable[[int, int], Any]

logger = logging.getLogger(__name__)


class CameraError(RuntimeError):
    """攝影機的一般錯誤。"""


class CameraOpenError(CameraError):
    """無法開啟攝影機（占用、隱私權限或裝置不存在）。"""


class CameraReadError(CameraError):
    """開啟後讀取畫面失敗。"""


class CameraNotColorError(CameraError):
    """攝影機沒有提供 3 通道彩色影像（可能是紅外線攝影機）。"""


class CameraSaveError(CameraError):
    """JPEG 編碼或檔案寫入失敗。"""


class CameraCancelledError(CameraError):
    """事件已結束或停止，攝影機操作被取消。"""


@dataclass(frozen=True, slots=True)
class CameraDeviceInfo:
    index: int
    width: int
    height: int


@dataclass(frozen=True, slots=True)
class WarmupResult:
    discarded_frames: int
    elapsed_seconds: float


@dataclass(frozen=True, slots=True)
class CapturedPhoto:
    taken_at: datetime
    file_path: Path
    is_dark: bool
    brightness: float
    file_size: int
    width: int
    height: int
    taken_at_monotonic: float | None = None


@dataclass(frozen=True, slots=True)
class CameraReleaseResult:
    event_id: str
    reason: str
    released: bool


def default_capture_factory(index: int, backend: int) -> Any:
    """使用 OpenCV 的 CAP_DSHOW 開啟指定索引。"""
    return cv2.VideoCapture(index, backend)


def ensure_color_frame(frame: Any) -> tuple[int, int]:
    """確認是 3 通道彩色影像，回傳 (width, height)。"""
    shape = getattr(frame, "shape", None)
    if frame is None or not shape or len(shape) != 3 or shape[2] != 3:
        raise CameraNotColorError("攝影機影像不是 3 通道彩色畫面")
    return int(shape[1]), int(shape[0])


def measure_brightness(frame: Any) -> float:
    """計算灰階平均亮度（0–255）。"""
    shape = getattr(frame, "shape", None)
    if frame is None or not shape:
        raise ValueError("沒有可計算亮度的影像")
    if len(shape) == 2:
        gray = frame
    elif len(shape) == 3 and shape[2] == 3:
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    elif len(shape) == 3 and shape[2] == 4:
        gray = cv2.cvtColor(frame, cv2.COLOR_BGRA2GRAY)
    else:
        raise ValueError("不支援的影像格式")
    return float(gray.mean())


def encode_jpeg(frame: Any, *, quality: int = JPEG_QUALITY) -> bytes:
    """以 cv2.imencode 編碼為 JPEG bytes；不使用 cv2.imwrite。"""
    ok, buffer = cv2.imencode(
        ".jpg",
        frame,
        [cv2.IMWRITE_JPEG_QUALITY, int(quality)],
    )
    if not ok or buffer is None:
        raise CameraSaveError("JPEG 編碼失敗")
    data = buffer.tobytes()
    if not data:
        raise CameraSaveError("JPEG 編碼結果為空")
    return data


def photo_filename(taken_at: datetime) -> str:
    """實際拍攝時間檔名：YYYYMMDD_HHMMSS_mmm.jpg。"""
    return (
        f"{taken_at:%Y%m%d_%H%M%S}_"
        f"{taken_at.microsecond // 1000:03d}.jpg"
    )


def event_folder_path(photos_root: str | Path, start_time: datetime) -> Path:
    """Photos/<YYYY-MM-DD>/Event_<YYYYMMDD_HHMMSS>。"""
    return (
        Path(photos_root)
        / f"{start_time:%Y-%m-%d}"
        / f"Event_{start_time:%Y%m%d_%H%M%S}"
    )


def save_captured_frame(
    frame: Any,
    output_path: str | Path,
    taken_at: datetime,
    *,
    quality: int = JPEG_QUALITY,
) -> CapturedPhoto:
    """檢查亮度、以 cv2.imencode 編碼後用 Python open(..., "wb") 寫入。"""
    width, height = ensure_color_frame(frame)
    brightness = measure_brightness(frame)
    is_dark = brightness < DARK_BRIGHTNESS_THRESHOLD
    data = encode_jpeg(frame, quality=quality)
    path = Path(output_path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        # 必須用 Python 的 open 寫入，避免 cv2.imwrite 在中文路徑失敗。
        with open(path, "wb") as handle:
            handle.write(data)
        file_size = path.stat().st_size
    except OSError as exc:
        raise CameraSaveError(f"無法寫入照片：{exc}") from exc
    if file_size <= 0:
        raise CameraSaveError("照片寫入後檔案大小為 0")
    return CapturedPhoto(
        taken_at=taken_at,
        file_path=path,
        is_dark=is_dark,
        brightness=brightness,
        file_size=file_size,
        width=width,
        height=height,
    )


class CameraSession:
    """一次開啟到釋放的攝影機工作階段。

    同一個物件只應由一個執行緒使用。open() → warm_up() → capture_photo() →
    release()；release() 回傳 True 才代表已確認關閉。
    """

    def __init__(
        self,
        index: int,
        *,
        clock: Clock | None = None,
        capture_factory: CaptureFactory | None = None,
    ) -> None:
        if index not in DEFAULT_CAMERA_INDICES:
            raise ValueError("攝影機索引必須是 0 到 3")
        self.index = int(index)
        self.clock = clock or SystemClock()
        self._capture_factory = capture_factory or default_capture_factory
        self._capture: Any | None = None
        self._warmed_up = False

    @property
    def is_open(self) -> bool:
        if self._capture is None:
            return False
        try:
            return bool(self._capture.isOpened())
        except Exception:
            return False

    def open(self) -> None:
        """以 CAP_DSHOW 開啟，並要求 1280 × 720。"""
        if self._capture is not None:
            raise CameraError("攝影機工作階段已開啟")
        try:
            capture = self._capture_factory(self.index, cv2.CAP_DSHOW)
        except Exception as exc:
            raise CameraOpenError(
                f"開啟攝影機索引 {self.index} 失敗：{exc}"
            ) from exc
        if capture is None or not capture.isOpened():
            if capture is not None:
                try:
                    capture.release()
                except Exception:
                    pass
            raise CameraOpenError(
                f"攝影機索引 {self.index} 無法開啟："
                "可能被其他程式占用，或 Windows 隱私權設定不允許桌面應用程式使用攝影機"
            )
        self._capture = capture
        self._warmed_up = False
        try:
            capture.set(cv2.CAP_PROP_FRAME_WIDTH, CAPTURE_WIDTH)
            capture.set(cv2.CAP_PROP_FRAME_HEIGHT, CAPTURE_HEIGHT)
        except Exception as exc:
            self.release()
            raise CameraOpenError(f"設定攝影機解析度失敗：{exc}") from exc

    def _require_capture(self) -> Any:
        if self._capture is None or not self._capture.isOpened():
            raise CameraError("攝影機尚未開啟或已釋放")
        return self._capture

    def _read_frame(self) -> Any:
        capture = self._require_capture()
        try:
            ok, frame = capture.read()
        except Exception as exc:
            raise CameraReadError(f"讀取攝影機畫面失敗：{exc}") from exc
        if not ok or frame is None:
            raise CameraReadError("攝影機讀取失敗")
        ensure_color_frame(frame)
        return frame

    def warm_up(
        self,
        *,
        cancel_check: Callable[[], bool] | None = None,
    ) -> WarmupResult:
        """丟棄前 30 個畫面，且至少經過 1.5 秒（以單調時鐘計）。"""
        self._require_capture()
        started = self.clock.monotonic()
        discarded = 0
        while (
            discarded < WARMUP_DISCARD_FRAMES
            or (self.clock.monotonic() - started) < WARMUP_MIN_SECONDS
        ):
            if cancel_check is not None and cancel_check():
                raise CameraCancelledError("攝影機暖機已取消")
            # 每次重新 read；不保存舊畫面，暖機期間的畫面全部丟棄。
            self._read_frame()
            discarded += 1
        elapsed = self.clock.monotonic() - started
        self._warmed_up = True
        return WarmupResult(discarded_frames=discarded, elapsed_seconds=elapsed)

    def capture_photo(
        self,
        event_dir: str | Path,
        *,
        cancel_check: Callable[[], bool] | None = None,
    ) -> CapturedPhoto:
        """暖機後讀取全新畫面，存成 JPEG 並回傳中繼資料。"""
        if not self._warmed_up:
            raise CameraError("拍攝前必須先完成暖機")
        if cancel_check is not None and cancel_check():
            raise CameraCancelledError("拍攝已取消")
        frame = self._read_frame()
        if cancel_check is not None and cancel_check():
            raise CameraCancelledError("拍攝已取消")
        taken_at = self.clock.now()
        taken_at_monotonic = self.clock.monotonic()
        output_path = Path(event_dir) / photo_filename(taken_at)
        captured = save_captured_frame(frame, output_path, taken_at)
        return replace(
            captured,
            taken_at_monotonic=taken_at_monotonic,
        )

    def release(self) -> bool:
        """呼叫 release() 並以 isOpened() 確認；確認後才回傳 True。"""
        capture = self._capture
        if capture is None:
            return True
        try:
            capture.release()
            still_open = bool(capture.isOpened())
        except Exception as exc:
            raise CameraError(f"釋放攝影機失敗：{exc}") from exc
        if still_open:
            return False
        self._capture = None
        self._warmed_up = False
        return True


def enumerate_color_cameras(
    indices: Sequence[int] = DEFAULT_CAMERA_INDICES,
    *,
    capture_factory: CaptureFactory | None = None,
) -> list[CameraDeviceInfo]:
    """嘗試索引 0–3，列出能讀到 3 通道彩色影像的攝影機。

    紅外線攝影機通常是單通道灰階，會被排除。列舉時不記錄任何畫面內容。
    """
    factory = capture_factory or default_capture_factory
    devices: list[CameraDeviceInfo] = []
    for index in indices:
        capture: Any | None = None
        try:
            capture = factory(int(index), cv2.CAP_DSHOW)
            if capture is None or not capture.isOpened():
                continue
            capture.set(cv2.CAP_PROP_FRAME_WIDTH, CAPTURE_WIDTH)
            capture.set(cv2.CAP_PROP_FRAME_HEIGHT, CAPTURE_HEIGHT)
            info: CameraDeviceInfo | None = None
            for _attempt in range(ENUMERATION_READ_ATTEMPTS):
                ok, frame = capture.read()
                if (
                    ok
                    and frame is not None
                    and getattr(frame, "ndim", 0) == 3
                    and frame.shape[2] == 3
                ):
                    info = CameraDeviceInfo(
                        index=int(index),
                        width=int(frame.shape[1]),
                        height=int(frame.shape[0]),
                    )
                    break
            if info is not None:
                devices.append(info)
        except Exception:
            continue
        finally:
            if capture is not None:
                try:
                    capture.release()
                except Exception:
                    pass
    return devices


class CameraWorker:
    """執行緒 D：以單一 queue 依序處理 OpenCamera / TakePhoto / ReleaseCamera。

    * OpenCamera：開啟攝影機並完成暖機（阻塞都在這個執行緒，不阻塞 GUI）。
    * TakePhoto：拍攝一張、存檔，並以 on_photo_result 回報 PhotoResult。
    * ReleaseCamera：release 並以 on_release_result 回報是否確認釋放。
    * 回呼都在攝影機執行緒被呼叫，應保持簡短（正式架構只把結果放進 queue）。
    * 送出 ReleaseCamera 時會同步標記取消，讓仍在暖機或排隊中的拍攝儘快停止。
    """

    def __init__(
        self,
        *,
        root_dir: str | Path,
        photos_root: str | Path | None = None,
        camera_index: int = 0,
        clock: Clock | None = None,
        capture_factory: CaptureFactory | None = None,
        on_photo_result: Callable[[PhotoResult], None] | None = None,
        on_release_result: Callable[[CameraReleaseResult], None] | None = None,
        on_error: Callable[[str], None] | None = None,
    ) -> None:
        if camera_index not in DEFAULT_CAMERA_INDICES:
            raise ValueError("攝影機索引必須是 0 到 3")
        self.root_dir = Path(root_dir)
        self.photos_root = (
            Path(photos_root)
            if photos_root is not None
            else self.root_dir / "Photos"
        )
        self.camera_index = int(camera_index)
        self.clock = clock or SystemClock()
        self._capture_factory = capture_factory
        self._on_photo_result = on_photo_result
        self._on_release_result = on_release_result
        self._on_error = on_error
        self._queue: queue.Queue[Any] = queue.Queue()
        self._stop = object()
        self._lock = threading.Lock()
        self._accepting = True
        self._cancelled: set[str] = set()
        self._skip_take: set[str] = set()
        self._session: CameraSession | None = None
        self._current_event_id: str | None = None
        self._current_event_dir: Path | None = None
        self._thread = threading.Thread(
            target=self._run,
            name="PC-Sentinel-Camera",
            daemon=True,
        )
        self._thread.start()

    @property
    def is_alive(self) -> bool:
        return self._thread.is_alive()

    def configure(
        self,
        *,
        camera_index: int | None = None,
        photos_root: str | Path | None = None,
    ) -> None:
        """套用新設定；下一次 OpenCamera 起生效，不影響目前進行中的 session。"""
        with self._lock:
            if camera_index is not None:
                if camera_index not in DEFAULT_CAMERA_INDICES:
                    raise ValueError("攝影機索引必須是 0 到 3")
                self.camera_index = int(camera_index)
            if photos_root is not None:
                self.photos_root = Path(photos_root)

    def _report_error(self, message: str) -> None:
        if self._on_error is not None:
            try:
                self._on_error(message)
                return
            except Exception:
                logger.exception("攝影機錯誤回呼失敗")
        logger.error("%s", message)

    def _emit_photo_result(self, result: PhotoResult) -> None:
        if self._on_photo_result is None:
            return
        try:
            self._on_photo_result(result)
        except Exception as exc:
            self._report_error(
                f"攝影機拍照結果回呼失敗：{type(exc).__name__}: {exc}"
            )

    def _emit_release_result(self, result: CameraReleaseResult) -> None:
        if self._on_release_result is None:
            return
        try:
            self._on_release_result(result)
        except Exception as exc:
            self._report_error(
                f"攝影機釋放結果回呼失敗：{type(exc).__name__}: {exc}"
            )

    def _is_cancelled(self, event_id: str) -> bool:
        with self._lock:
            return event_id in self._cancelled

    def _mark_skip_take(self, event_id: str) -> None:
        with self._lock:
            self._skip_take.add(event_id)

    def _consume_skip_take(self, event_id: str) -> bool:
        with self._lock:
            if event_id not in self._skip_take:
                return False
            self._skip_take.discard(event_id)
            return True

    def submit_action(
        self,
        action: OpenCamera | TakePhoto | ReleaseCamera,
    ) -> None:
        """由引擎／協調執行緒呼叫；不阻塞等待攝影機。"""
        if not isinstance(action, (OpenCamera, TakePhoto, ReleaseCamera)):
            raise TypeError("CameraWorker 只接受 OpenCamera、TakePhoto、ReleaseCamera")
        with self._lock:
            if not self._accepting:
                raise CameraError("攝影機執行緒已關閉")
            if isinstance(action, OpenCamera):
                # 重試或跨日重新開啟同一個事件是合法的，清掉先前的取消標記。
                self._cancelled.discard(action.event_id)
                self._skip_take.discard(action.event_id)
            elif isinstance(action, ReleaseCamera):
                # 讓已在暖機或排隊中的拍攝儘快停止。
                self._cancelled.add(action.event_id)
            self._queue.put(action)

    def _run(self) -> None:
        try:
            while True:
                item = self._queue.get()
                try:
                    if item is self._stop:
                        return
                    if isinstance(item, OpenCamera):
                        self._handle_open(item)
                    elif isinstance(item, TakePhoto):
                        self._handle_take(item)
                    elif isinstance(item, ReleaseCamera):
                        self._handle_release(item)
                except Exception as exc:
                    self._report_error(
                        f"攝影機執行緒處理動作失敗：{type(exc).__name__}: {exc}"
                    )
                finally:
                    self._queue.task_done()
        finally:
            self._release_active_session()

    def _release_active_session(self) -> bool:
        session = self._session
        self._session = None
        self._current_event_id = None
        self._current_event_dir = None
        if session is None:
            return True
        try:
            released = session.release()
        except Exception as exc:
            self._report_error(
                f"釋放攝影機時發生錯誤：{type(exc).__name__}: {exc}"
            )
            return False
        if not released:
            self._report_error("無法確認攝影機已釋放")
        return released

    def _handle_open(self, action: OpenCamera) -> None:
        event_id = action.event_id
        if self._is_cancelled(event_id):
            self._mark_skip_take(event_id)
            return
        self._release_active_session()
        start_time = action.start_time or self.clock.now()
        event_dir = event_folder_path(self.photos_root, start_time)
        session = CameraSession(
            self.camera_index,
            clock=self.clock,
            capture_factory=self._capture_factory,
        )
        self._current_event_id = event_id
        self._current_event_dir = event_dir
        try:
            session.open()
            session.warm_up(
                cancel_check=lambda: self._is_cancelled(event_id)
            )
        except CameraCancelledError:
            self._clear_current_event()
            try:
                session.release()
            except Exception:
                pass
            self._mark_skip_take(event_id)
            return
        except CameraOpenError as exc:
            self._clear_current_event()
            self._release_failed_session(session)
            self._mark_skip_take(event_id)
            self._emit_failure(event_id, "open", exc)
            return
        except CameraNotColorError as exc:
            self._clear_current_event()
            self._release_failed_session(session)
            self._mark_skip_take(event_id)
            self._emit_failure(event_id, "open", exc)
            return
        except CameraReadError as exc:
            self._clear_current_event()
            self._release_failed_session(session)
            self._mark_skip_take(event_id)
            self._emit_failure(event_id, "capture", exc)
            return
        except CameraError as exc:
            self._clear_current_event()
            self._release_failed_session(session)
            self._mark_skip_take(event_id)
            self._emit_failure(event_id, "open", exc)
            return
        self._session = session

    def _release_failed_session(self, session: CameraSession) -> None:
        try:
            session.release()
        except Exception:
            pass

    def _clear_current_event(self) -> None:
        self._current_event_id = None
        self._current_event_dir = None

    def _emit_failure(
        self,
        event_id: str,
        phase: str,
        exc: BaseException,
    ) -> None:
        self._emit_photo_result(
            PhotoResult(
                event_id=event_id,
                ok=False,
                phase=phase,
                error=f"{type(exc).__name__}: {exc}",
            )
        )

    def _relative_path(self, file_path: Path) -> str:
        try:
            return Path(
                os.path.relpath(str(file_path), str(self.root_dir))
            ).as_posix()
        except ValueError:
            # 不同磁碟機時無法算出相對路徑；保留絕對路徑讓上層另外處理。
            return str(file_path)

    def _handle_take(self, action: TakePhoto) -> None:
        event_id = action.event_id
        if self._consume_skip_take(event_id):
            return
        if self._is_cancelled(event_id):
            self._release_active_session()
            return
        session = self._session
        event_dir = self._current_event_dir
        if (
            session is None
            or self._current_event_id != event_id
            or event_dir is None
        ):
            self._emit_failure(event_id, "capture", CameraError("攝影機尚未開啟"))
            return
        try:
            captured = session.capture_photo(
                event_dir,
                cancel_check=lambda: self._is_cancelled(event_id),
            )
        except CameraCancelledError:
            self._release_active_session()
            return
        except Exception as exc:
            self._release_active_session()
            self._emit_failure(event_id, "capture", exc)
            return

        self._emit_photo_result(
            PhotoResult(
                event_id=event_id,
                ok=True,
                phase="capture",
                taken_at=captured.taken_at,
                taken_at_monotonic=(
                    captured.taken_at_monotonic
                    if captured.taken_at_monotonic is not None
                    else self.clock.monotonic()
                ),
                file_path=self._relative_path(captured.file_path),
                is_dark=captured.is_dark,
                file_size=captured.file_size,
            )
        )

    def _handle_release(self, action: ReleaseCamera) -> None:
        session = self._session
        confirmed = True
        if session is not None:
            try:
                confirmed = session.release()
            except Exception as exc:
                confirmed = False
                self._report_error(
                    f"釋放攝影機時發生錯誤：{type(exc).__name__}: {exc}"
                )
            if confirmed:
                self._session = None
                self._current_event_id = None
                self._current_event_dir = None
            else:
                self._report_error("無法確認攝影機已釋放")
        with self._lock:
            self._cancelled.discard(action.event_id)
            self._skip_take.discard(action.event_id)
        self._emit_release_result(
            CameraReleaseResult(
                event_id=action.event_id,
                reason=action.reason,
                released=confirmed,
            )
        )

    def close(self, timeout: float = 10.0) -> None:
        """處理完已排入的動作後關閉攝影機執行緒，並確認 session 已釋放。"""
        with self._lock:
            should_signal = self._accepting
            if should_signal:
                self._accepting = False
                self._queue.put(self._stop)
        if self._thread.is_alive():
            self._thread.join(timeout=timeout)
        if self._thread.is_alive():
            raise CameraError("攝影機執行緒未能在時限內結束")

    def wait_idle(self, timeout: float = 5.0) -> bool:
        """等待目前已排入的動作全部處理完（測試與收尾用）。"""
        deadline = time.monotonic() + timeout
        while self._queue.unfinished_tasks:
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.005)
        return True
