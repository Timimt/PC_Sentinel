"""PC Sentinel 執行期：把事件引擎、攝影機、Raw Input、前景與儲存接起來。

執行緒：
    * 主執行緒（Qt）：系統匣、控制面板、設定。
    * Thread B：Win32 訊息執行緒，接收 Raw Input 與前景事件，只放入 queue。
    * Thread C：引擎執行緒，每 0.5 秒 tick，處理事件與動作。
    * Thread D：CameraWorker（在 camera.py）。
    * Thread E：Storage 的單一寫入執行緒（在 storage.py）。
"""

from __future__ import annotations

import logging
import os
import queue
import threading
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable

from camera import (
    CameraReleaseResult,
    CameraWorker,
    CaptureFactory,
    event_folder_path,
)
from clock import Clock, SystemClock
from config import AppConfig, ConfigStore
from event_engine import (
    CreateEvent,
    END_REASON_APP_EXIT,
    EngineSettings,
    EventEngine,
    FinishEvent,
    InputKind,
    Notify,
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
from foreground import ForegroundChange, ForegroundWatcher
from raw_input import (
    RawInputEvent,
    RawInputKind,
    RawInputWindow,
    run_message_loop,
)
from storage import Storage

logger = logging.getLogger("pc_sentinel.runtime")

TICK_INTERVAL_SECONDS = 0.5

# Raw Input 的滑鼠滾輪也是有效輸入；統計上併入 mouse_click_count。
RAW_TO_INPUT_KIND = {
    RawInputKind.KEY_DOWN: InputKind.KEY_DOWN,
    RawInputKind.MOUSE_CLICK: InputKind.MOUSE_CLICK,
    RawInputKind.MOUSE_MOVE: InputKind.MOUSE_MOVE,
    RawInputKind.MOUSE_WHEEL: InputKind.MOUSE_CLICK,
}


class Win32EventThread(threading.Thread):
    """Thread B：隱藏視窗的訊息迴圈；回呼只把事件放進 inbox。"""

    def __init__(
        self,
        inbox: "queue.Queue[tuple[str, Any]]",
        *,
        raw_enabled: bool = True,
    ) -> None:
        super().__init__(name="PC-Sentinel-Win32", daemon=True)
        self._inbox = inbox
        self._raw_enabled = raw_enabled
        self.ready = threading.Event()
        self.startup_error: BaseException | None = None
        self.window: RawInputWindow | None = None
        self.watcher: ForegroundWatcher | None = None

    def _on_input(self, event: RawInputEvent) -> None:
        self._inbox.put(("raw_input", event))

    def _on_foreground(self, change: ForegroundChange) -> None:
        self._inbox.put(("foreground", change))

    def _on_error(self, message: str) -> None:
        self._inbox.put(("error", message))

    def run(self) -> None:
        try:
            if self._raw_enabled:
                self.window = RawInputWindow(self._on_input, self._on_error)
                self.window.create()
            self.watcher = ForegroundWatcher(
                self._on_foreground,
                self._on_error,
            )
            self.watcher.start()
        except BaseException as exc:
            self.startup_error = exc
            self._cleanup()
            self.ready.set()
            return

        self.ready.set()
        try:
            run_message_loop()
        except BaseException as exc:
            self._on_error(f"Win32 訊息迴圈結束：{type(exc).__name__}: {exc}")
        finally:
            self._cleanup()

    def _cleanup(self) -> None:
        if self.watcher is not None:
            try:
                self.watcher.stop()
            except Exception as exc:
                self._on_error(f"停止前景監聽失敗：{type(exc).__name__}: {exc}")
        if self.window is not None:
            try:
                self.window.destroy()
            except Exception as exc:
                self._on_error(f"關閉 Raw Input 視窗失敗：{type(exc).__name__}: {exc}")

    def request_close(self) -> None:
        window = self.window
        if window is not None:
            try:
                window.request_close()
            except Exception:
                pass


class SentinelRuntime:
    """應用程式的背景執行期；UI 透過這個類別的公開方法操作哨兵。"""

    def __init__(
        self,
        config_store: ConfigStore,
        config: AppConfig | None = None,
        *,
        clock: Clock | None = None,
        capture_factory: CaptureFactory | None = None,
        enable_win32: bool = True,
        enable_raw_input: bool = True,
        on_state_changed: Callable[[SentinelState], None] | None = None,
        on_data_changed: Callable[[], None] | None = None,
        on_notify: Callable[[str, str], None] | None = None,
        on_error: Callable[[str], None] | None = None,
        on_release_result: Callable[[CameraReleaseResult], None] | None = None,
    ) -> None:
        self.config_store = config_store
        self.root_dir = Path(config_store.root_dir)
        self.clock = clock or SystemClock()
        self._capture_factory = capture_factory
        self._enable_win32 = enable_win32
        self._enable_raw_input = enable_raw_input
        self._on_state_changed = on_state_changed
        self._on_data_changed = on_data_changed
        self._on_notify = on_notify
        self._on_error = on_error
        self._on_release_result = on_release_result

        self._config_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._lifecycle_lock = threading.RLock()
        self._config = config if config is not None else config_store.load_or_create()
        self._public_state = SentinelState.IDLE
        self._inbox: "queue.Queue[tuple[str, Any]]" = queue.Queue()
        self._started = False
        self._storage: Storage | None = None
        self._engine: EventEngine | None = None
        self._camera_worker: CameraWorker | None = None
        self._win32_thread: Win32EventThread | None = None
        self._engine_thread: threading.Thread | None = None
        self._keep_awake = False

    # ------------------------------------------------------------------
    # 生命週期
    # ------------------------------------------------------------------

    def start(self) -> None:
        with self._lifecycle_lock:
            if self._started:
                return
            self.root_dir.mkdir(parents=True, exist_ok=True)
            config = self.get_config()
            self._storage = Storage(
                self.root_dir / "Database" / "sentinel.db"
            )
            try:
                self._camera_worker = CameraWorker(
                    root_dir=self.root_dir,
                    photos_root=Path(config.photos_dir),
                    camera_index=config.camera_index,
                    clock=self.clock,
                    capture_factory=self._capture_factory,
                    on_photo_result=lambda result: self._inbox.put(
                        ("photo_result", result)
                    ),
                    on_release_result=lambda result: self._inbox.put(
                        ("release_result", result)
                    ),
                    on_error=lambda message: self._inbox.put(
                        ("error", message)
                    ),
                )
                if self._enable_win32:
                    self._win32_thread = Win32EventThread(
                        self._inbox,
                        raw_enabled=self._enable_raw_input,
                    )
                    self._win32_thread.start()
                    if not self._win32_thread.ready.wait(timeout=10.0):
                        raise RuntimeError("Win32 訊息執行緒啟動逾時")
                    if self._win32_thread.startup_error is not None:
                        raise RuntimeError(
                            "Win32 訊息執行緒啟動失敗："
                            f"{self._win32_thread.startup_error}"
                        )
                engine = EventEngine(
                    self.clock,
                    self._engine_settings(config),
                )
                today = self.clock.now().date()
                engine.set_daily_photo_count(
                    self._storage.count_photos_taken_on(today),
                    today,
                )
                self._engine = engine
                self._public_state = engine.state
                self._started = True
                self._engine_thread = threading.Thread(
                    target=self._engine_loop,
                    name="PC-Sentinel-Engine",
                    daemon=True,
                )
                self._engine_thread.start()
            except BaseException:
                self._close_partial_resources()
                raise

    def _close_partial_resources(self) -> None:
        if self._camera_worker is not None:
            try:
                self._camera_worker.close(timeout=5.0)
            except Exception:
                pass
            self._camera_worker = None
        if self._win32_thread is not None:
            self._win32_thread.request_close()
            self._win32_thread.join(timeout=5.0)
            self._win32_thread = None
        if self._storage is not None:
            try:
                self._storage.close()
            except Exception:
                pass
            self._storage = None
        self._engine = None
        self._started = False

    def shutdown(self, timeout: float = 10.0) -> None:
        """結束事件（app_exit）、釋放攝影機、停止執行緒並關閉資料庫。"""
        with self._lifecycle_lock:
            if not self._started and self._storage is None:
                return
            self._started = False
            self._inbox.put(("shutdown",))
            engine_thread = self._engine_thread
            if engine_thread is not None:
                engine_thread.join(timeout=timeout)
            if self._camera_worker is not None:
                try:
                    self._camera_worker.close(timeout=timeout)
                finally:
                    self._camera_worker = None
            win32_thread = self._win32_thread
            if win32_thread is not None:
                win32_thread.request_close()
                win32_thread.join(timeout=timeout)
                self._win32_thread = None
            if self._storage is not None:
                self._storage.close()
                self._storage = None
            self._engine = None
            self._engine_thread = None

    @property
    def is_started(self) -> bool:
        return self._started

    @property
    def state(self) -> SentinelState:
        with self._state_lock:
            return self._public_state

    def arm(self) -> None:
        self._require_started()
        self._inbox.put(("arm", None))

    def stop(self) -> None:
        """使用者按停止：交給引擎執行緒以 manual_stop 結束事件。"""
        self._require_started()
        self._inbox.put(("stop", None))

    def _require_started(self) -> None:
        if not self._started:
            raise RuntimeError("PC Sentinel 尚未啟動")

    # ------------------------------------------------------------------
    # 設定與查詢（Qt 主執行緒）
    # ------------------------------------------------------------------

    def get_config(self) -> AppConfig:
        with self._config_lock:
            return replace(self._config)

    def apply_config(self, config: AppConfig) -> AppConfig:
        saved = self.config_store.save(config)
        with self._config_lock:
            self._config = saved
        if self._started:
            self._inbox.put(("config", saved))
        return replace(saved)

    @property
    def photos_root(self) -> Path:
        return Path(self.get_config().photos_dir)

    def resolve_photo_path(self, file_path: str | Path) -> Path:
        path = Path(file_path)
        if path.is_absolute():
            return path
        return self.root_dir / path

    def _require_storage(self) -> Storage:
        storage = self._storage
        if storage is None:
            raise RuntimeError("資料庫尚未啟動或已關閉")
        return storage

    def today_counts(self) -> tuple[int, int]:
        storage = self._require_storage()
        today = self.clock.now().date()
        return (
            storage.count_events_started_on(today),
            storage.count_photos_taken_on(today),
        )

    def list_events(self) -> list[dict[str, Any]]:
        return self._require_storage().list_events()

    def list_photos(
        self,
        event_id: str,
        *,
        limit: int | None = 50,
    ) -> list[dict[str, Any]]:
        return self._require_storage().list_photos(
            event_id=event_id,
            include_deleted=False,
            limit=limit,
        )

    def list_foreground_activity(
        self,
        event_id: str,
    ) -> list[dict[str, Any]]:
        return self._require_storage().list_activity(
            event_id=event_id,
            kind="foreground_change",
        )

    # ------------------------------------------------------------------
    # 測試用注入點（不經過硬體）
    # ------------------------------------------------------------------

    def inject_input(self, kind: InputKind) -> None:
        self._require_started()
        self._inbox.put(("input", kind))

    def inject_foreground(
        self,
        process_name: str,
        window_title: str | None,
        *,
        window_key: object | None = None,
    ) -> None:
        self._require_started()
        self._inbox.put(
            (
                "foreground",
                ForegroundChange(
                    hwnd=int(window_key) if isinstance(window_key, int) else 0,
                    process_name=process_name,
                    window_title=window_title,
                ),
            )
        )

    # ------------------------------------------------------------------
    # 引擎執行緒
    # ------------------------------------------------------------------

    @staticmethod
    def _engine_settings(config: AppConfig) -> EngineSettings:
        return EngineSettings(
            capture_interval_sec=float(config.capture_interval_sec),
            inactivity_timeout_sec=float(config.inactivity_timeout_sec),
            daily_photo_limit=int(config.daily_photo_limit),
            record_window_title=bool(config.record_window_title),
            notify_on_event_start=bool(config.notify_on_event_start),
        )

    def _engine_loop(self) -> None:
        engine = self._engine
        assert engine is not None
        next_tick = self.clock.monotonic()
        try:
            while True:
                now = self.clock.monotonic()
                if now >= next_tick:
                    self._dispatch_actions(engine.tick(now))
                    self._sync_state()
                    next_tick = now + TICK_INTERVAL_SECONDS
                    now = self.clock.monotonic()
                timeout = max(0.0, next_tick - now)
                try:
                    tag, payload = self._inbox.get(timeout=timeout)
                except queue.Empty:
                    continue
                if tag == "shutdown":
                    self._shutdown_on_engine()
                    break
                self._process_inbox_item(tag, payload)
                self._sync_state()
        except BaseException as exc:
            self._report_error(
                f"引擎執行緒發生未預期錯誤：{type(exc).__name__}: {exc}"
            )

    def _shutdown_on_engine(self) -> None:
        engine = self._engine
        if engine is None:
            return
        if engine.state is not SentinelState.IDLE:
            try:
                self._dispatch_actions(
                    engine.stop(
                        self.clock.monotonic(),
                        end_reason=END_REASON_APP_EXIT,
                    )
                )
            except Exception as exc:
                self._report_error(
                    f"結束程式時關閉事件失敗：{type(exc).__name__}: {exc}"
                )
        self._sync_state()

    def _process_inbox_item(self, tag: str, payload: Any) -> None:
        engine = self._engine
        if engine is None:
            return
        try:
            now = self.clock.monotonic()
            if tag == "arm":
                actions = engine.arm(now)
            elif tag == "stop":
                actions = engine.stop(now)
            elif tag == "input":
                actions = engine.handle_input(payload, now)
            elif tag == "raw_input":
                input_kind = RAW_TO_INPUT_KIND.get(payload.kind)
                actions = (
                    engine.handle_input(input_kind, now)
                    if input_kind is not None
                    else []
                )
            elif tag == "foreground":
                change: ForegroundChange = payload
                actions = engine.handle_foreground_change(
                    change.process_name or "",
                    change.window_title,
                    window_key=change.hwnd,
                    now=now,
                )
            elif tag == "photo_result":
                actions = engine.handle_photo_result(payload, now=now)
            elif tag == "release_result":
                self._fire(self._on_release_result, payload)
                actions = []
            elif tag == "config":
                self._apply_config_on_engine(payload)
                actions = []
            elif tag == "error":
                self._report_error(str(payload))
                actions = []
            else:
                logger.warning("收到未知的執行期事件：%s", tag)
                actions = []
            self._dispatch_actions(actions)
        except Exception as exc:
            self._report_error(
                f"引擎處理 {tag} 事件失敗：{type(exc).__name__}: {exc}"
            )

    def _apply_config_on_engine(self, config: AppConfig) -> None:
        engine = self._engine
        if engine is not None:
            engine.settings = self._engine_settings(config)
        if self._camera_worker is not None:
            self._camera_worker.configure(
                camera_index=config.camera_index,
                photos_root=Path(config.photos_dir),
            )

    def _relative_to_root(self, path: Path) -> str:
        try:
            return Path(
                os.path.relpath(str(path), str(self.root_dir))
            ).as_posix()
        except ValueError:
            return str(path)

    def _event_folder_relative(self, start_time: Any) -> str:
        folder = event_folder_path(self.photos_root, start_time)
        return self._relative_to_root(folder)

    def _dispatch_actions(self, actions: list[Any]) -> None:
        for action in actions:
            try:
                self._dispatch_action(action)
            except Exception as exc:
                self._report_error(
                    f"執行動作 {type(action).__name__} 失敗："
                    f"{type(exc).__name__}: {exc}"
                )

    def _dispatch_action(self, action: Any) -> None:
        storage = self._storage
        if isinstance(action, (OpenCamera, TakePhoto, ReleaseCamera)):
            if self._camera_worker is None:
                raise RuntimeError("攝影機執行緒尚未啟動")
            self._camera_worker.submit_action(action)
        elif isinstance(action, CreateEvent):
            assert storage is not None
            storage.create_event(
                action.event_id,
                action.start_time,
                self._event_folder_relative(action.start_time),
                camera_status=action.camera_status,
            )
            self._emit_data_changed()
        elif isinstance(action, FinishEvent):
            assert storage is not None
            storage.finish_event(
                action.event_id,
                action.end_time,
                action.end_reason,
                action.photo_count,
                action.photo_fail_count,
                action.camera_status,
            )
            self._emit_data_changed()
        elif isinstance(action, RecordPhoto):
            assert storage is not None
            storage.record_photo(
                action.event_id,
                action.taken_at,
                action.file_path,
                action.is_dark,
                action.file_size,
            )
            self._emit_data_changed()
        elif isinstance(action, RecordPhotoFailure):
            assert storage is not None
            storage.record_photo_failure(action.event_id)
            self._emit_data_changed()
        elif isinstance(action, WriteActivity):
            assert storage is not None
            storage.add_activity(
                action.timestamp,
                action.kind,
                event_id=action.event_id,
                process_name=action.process_name,
                window_title=action.window_title,
                detail=action.detail,
            )
        elif isinstance(action, WriteInputBucket):
            assert storage is not None
            storage.upsert_input_bucket(
                action.bucket_start,
                action.event_id,
                action.key_down_count,
                action.mouse_click_count,
                action.mouse_move_count,
            )
        elif isinstance(action, Notify):
            self._fire(self._on_notify, action.kind, action.message)
        elif isinstance(action, SetPowerKeepAwake):
            # Phase 6 會接上 SetThreadExecutionState；Phase 5 先記錄需求。
            self._keep_awake = action.enabled
        else:
            logger.warning("未知的引擎動作：%s", type(action).__name__)

    # ------------------------------------------------------------------
    # 狀態與回呼
    # ------------------------------------------------------------------

    def _sync_state(self) -> None:
        engine = self._engine
        if engine is None:
            return
        state = engine.state
        with self._state_lock:
            if state is self._public_state:
                return
            self._public_state = state
        self._fire(self._on_state_changed, state)

    def _emit_data_changed(self) -> None:
        self._fire(self._on_data_changed)

    def _report_error(self, message: str) -> None:
        logger.error("%s", message)
        self._fire(self._on_error, message)

    @staticmethod
    def _fire(callback: Callable[..., Any] | None, *args: Any) -> None:
        if callback is None:
            return
        try:
            callback(*args)
        except Exception:
            logger.exception("執行期回呼失敗")
