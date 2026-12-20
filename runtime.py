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
import shutil
import threading
from datetime import date
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable

from camera import (
    CameraReleaseResult,
    CameraWorker,
    CaptureFactory,
    event_folder_path,
)
from device_watch import (
    EXTERNAL_DEVICE_ACTIVITY_KINDS,
    EXTERNAL_DEVICE_ATTACHED_KIND,
    EXTERNAL_DEVICE_DETACHED_KIND,
    EXTERNAL_DEVICE_INPUT_KIND,
    get_pnp_device_label,
    list_pnp_device_ids,
    list_pnp_devices,
)
from clock import Clock, SystemClock, parse_iso8601, to_iso8601
from config import AppConfig, ConfigStore
from event_engine import (
    CreateEvent,
    DISK_LOW_THRESHOLD_BYTES,
    END_REASON_APP_EXIT,
    EngineSettings,
    EventEngine,
    FinishEvent,
    InputKind,
    MESSAGE_DISK_LOW,
    NOTIFY_DISK_LOW,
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
from foreground import (
    ForegroundChange,
    ForegroundWatcher,
    current_foreground_change,
)
import power_session
from power_session import PowerSessionWindow
from raw_input import (
    RawInputEvent,
    RawInputKind,
    RawInputWindow,
    list_raw_input_device_paths,
    run_message_loop,
)
from retention import (
    CleanupReport,
    cleanup_expired_photos,
    count_active_photos_for_date as _count_active_photos_for_date,
    count_all_active_photos as _count_all_active_photos,
    delete_all_photos as _delete_all_photos,
    delete_photos_for_date as _delete_photos_for_date,
)
from storage import Storage

logger = logging.getLogger("pc_sentinel.runtime")

TICK_INTERVAL_SECONDS = 0.5
PNP_POLL_INTERVAL_SECONDS = 1.0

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
        hotkey: str = "",
    ) -> None:
        super().__init__(name="PC-Sentinel-Win32", daemon=True)
        self._inbox = inbox
        self._raw_enabled = raw_enabled
        self._hotkey_lock = threading.Lock()
        self._pending_hotkey = hotkey or ""
        self.ready = threading.Event()
        self.startup_error: BaseException | None = None
        self.window: RawInputWindow | None = None
        self.power_window: PowerSessionWindow | None = None
        self.watcher: ForegroundWatcher | None = None

    def _on_input(self, event: RawInputEvent) -> None:
        self._inbox.put(("raw_input", event))

    def _on_foreground(self, change: ForegroundChange) -> None:
        self._inbox.put(("foreground", change))

    def _on_error(self, message: str) -> None:
        self._inbox.put(("error", message))

    def _on_power_suspend(self) -> None:
        self._inbox.put(("power_suspend", None))

    def _on_power_resume(self) -> None:
        self._inbox.put(("power_resume", None))

    def _on_session_lock(self) -> None:
        self._inbox.put(("session_lock", None))

    def _on_session_unlock(self) -> None:
        self._inbox.put(("session_unlock", None))

    def _on_show_panel_requested(self) -> None:
        self._inbox.put(("show_panel", None))

    def _on_toggle_hotkey(self) -> None:
        self._inbox.put(("toggle_hotkey", None))

    def _apply_pending_hotkey(self) -> None:
        with self._hotkey_lock:
            text = self._pending_hotkey
        window = self.power_window
        if window is None or window.hwnd is None:
            return
        try:
            window.set_hotkey(text)
        except Exception as exc:
            self._set_raw_hotkey_filter(None)
            self._on_error(
                f"無法註冊全域快捷鍵（{text or '停用'}）："
                f"{type(exc).__name__}: {exc}"
            )
            return
        self._set_raw_hotkey_filter(text)

    def _set_raw_hotkey_filter(self, text: str | None) -> None:
        raw_window = self.window
        if raw_window is None:
            return
        try:
            raw_window.set_hotkey_filter(text)
        except Exception as exc:
            self._on_error(
                f"設定快捷鍵輸入過濾失敗：{type(exc).__name__}: {exc}"
            )

    def set_hotkey(self, text: str) -> None:
        """由引擎執行緒呼叫；真正的 RegisterHotKey 在訊息執行緒套用。"""
        with self._hotkey_lock:
            self._pending_hotkey = text or ""
        window = self.power_window
        if window is not None:
            try:
                window.request_apply_hotkey()
            except Exception as exc:
                self._on_error(
                    f"要求更新快捷鍵失敗：{type(exc).__name__}: {exc}"
                )

    def run(self) -> None:
        try:
            if self._raw_enabled:
                self.window = RawInputWindow(self._on_input, self._on_error)
                self.window.create()
            self.power_window = PowerSessionWindow(
                on_suspend=self._on_power_suspend,
                on_resume=self._on_power_resume,
                on_lock=self._on_session_lock,
                on_unlock=self._on_session_unlock,
                on_show_panel=self._on_show_panel_requested,
                on_toggle_hotkey=self._on_toggle_hotkey,
                on_apply_hotkey=self._apply_pending_hotkey,
                on_error=self._on_error,
            )
            self.power_window.create()
            self._apply_pending_hotkey()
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
        if self.power_window is not None:
            try:
                self.power_window.destroy()
            except Exception as exc:
                self._on_error(
                    f"關閉電源／工作階段視窗失敗：{type(exc).__name__}: {exc}"
                )
            self.power_window = None
        if self.window is not None:
            try:
                self.window.destroy()
            except Exception as exc:
                self._on_error(f"關閉 Raw Input 視窗失敗：{type(exc).__name__}: {exc}")
            self.window = None

    def request_close(self) -> None:
        power_window = self.power_window
        if power_window is not None:
            try:
                if power_window.request_close():
                    return
            except Exception:
                pass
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
        raw_input_device_provider: Callable[[], frozenset[str]] | None = None,
        pnp_monitor: bool | None = None,
        on_state_changed: Callable[[SentinelState], None] | None = None,
        on_data_changed: Callable[[], None] | None = None,
        on_notify: Callable[[str, str], None] | None = None,
        on_error: Callable[[str], None] | None = None,
        on_release_result: Callable[[CameraReleaseResult], None] | None = None,
        disk_free_provider: Callable[[], int | None] | None = None,
        on_show_panel_requested: Callable[[], None] | None = None,
    ) -> None:
        self.config_store = config_store
        self.root_dir = Path(config_store.root_dir)
        self.clock = clock or SystemClock()
        self._capture_factory = capture_factory
        self._enable_win32 = enable_win32
        self._enable_raw_input = enable_raw_input
        if raw_input_device_provider is not None:
            self._raw_input_device_provider = raw_input_device_provider
        elif enable_win32 and enable_raw_input:
            self._raw_input_device_provider = list_raw_input_device_paths
        else:
            self._raw_input_device_provider = None
        self._input_device_baseline: frozenset[str] = frozenset()
        self._input_device_baseline_available = False
        self._reported_external_event_id: str | None = None
        self._reported_external_device_paths: set[str] = set()
        self._enable_pnp_monitor = enable_win32 if pnp_monitor is None else bool(pnp_monitor)
        self._pnp_devices: dict[str, str] = {}
        self._pnp_devices_available = False
        self._pnp_poll_next = 0.0
        self._on_state_changed = on_state_changed
        self._on_data_changed = on_data_changed
        self._on_notify = on_notify
        self._on_error = on_error
        self._on_release_result = on_release_result
        self._on_show_panel_requested = on_show_panel_requested
        self._disk_free_provider = disk_free_provider or self._default_disk_free_bytes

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
        self._last_cleanup_date: date | None = None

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
                self._last_cleanup_date = None
                self._recover_unfinished_events_on_startup(self._storage)
                self._run_retention_cleanup(config)
                self._check_disk_on_startup()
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
                        hotkey=config.toggle_hotkey,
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
                    disk_free_provider=self._disk_free_provider,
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

    def _default_disk_free_bytes(self) -> int | None:
        try:
            path = self.photos_root
            while not path.exists() and path != path.parent:
                path = path.parent
            return int(shutil.disk_usage(str(path)).free)
        except OSError:
            return None

    def _recover_unfinished_events_on_startup(self, storage: Storage) -> int:
        """把 end_time IS NULL 的事件標為 crash_recovered；不自動啟動哨兵。"""
        unfinished = [
            event
            for event in storage.list_events()
            if event.get("end_time") is None
        ]
        recovered = 0
        now_wall = self.clock.now()
        for event in unfinished:
            event_id = str(event["event_id"])
            candidates: list[Any] = []
            for photo in storage.list_photos(
                event_id=event_id,
                include_deleted=True,
            ):
                try:
                    candidates.append(parse_iso8601(photo["taken_at"]))
                except (TypeError, ValueError):
                    continue
            for bucket in storage.list_input_buckets(event_id):
                try:
                    candidates.append(parse_iso8601(bucket["bucket_start"]))
                except (TypeError, ValueError):
                    continue
            if candidates:
                end_time = max(candidates)
            else:
                try:
                    end_time = parse_iso8601(event.get("start_time"))
                except (TypeError, ValueError):
                    end_time = now_wall
            storage.finish_event(
                event_id,
                end_time,
                "crash_recovered",
                int(event.get("photo_count") or 0),
                int(event.get("photo_fail_count") or 0),
                event.get("camera_status") or "unavailable",
            )
            storage.add_activity(
                now_wall,
                "startup_recovery",
                event_id=event_id,
                detail=(
                    f"未結束事件已標記為 crash_recovered；"
                    f"end_time={to_iso8601(end_time)}"
                ),
            )
            recovered += 1
        if recovered:
            logger.warning("已復原 %s 個未結束事件（crash_recovered）", recovered)
            self._fire(
                self._on_notify,
                "startup_recovery",
                "上次哨兵異常結束，已還原紀錄",
            )
            self._emit_data_changed()
        return recovered

    def _run_retention_cleanup(self, config: AppConfig | None = None) -> None:
        storage = self._storage
        if storage is None:
            return
        cleanup_config = config or self.get_config()
        try:
            report = cleanup_expired_photos(
                storage,
                root_dir=self.root_dir,
                photos_root=Path(cleanup_config.photos_dir),
                clock=self.clock,
                retention_days=cleanup_config.retention_days,
            )
        except Exception as exc:
            self._report_error(
                f"保存期限清理失敗：{type(exc).__name__}: {exc}"
            )
            self._last_cleanup_date = self.clock.now().date()
            return
        self._last_cleanup_date = self.clock.now().date()
        if (
            report.removed_files
            or report.already_missing
            or report.marked_deleted
            or report.failed
            or report.rejected
        ):
            logger.info(
                "保存期限清理：examined=%s removed=%s already_missing=%s "
                "marked_deleted=%s failed=%s rejected=%s",
                report.examined,
                report.removed_files,
                report.already_missing,
                report.marked_deleted,
                len(report.failed),
                len(report.rejected),
            )
        if report.removed_files or report.marked_deleted:
            self._emit_data_changed()

    def _maybe_daily_cleanup(self) -> None:
        if self._storage is None:
            return
        today = self.clock.now().date()
        if self._last_cleanup_date != today:
            self._run_retention_cleanup()

    def _check_disk_on_startup(self) -> None:
        try:
            free_bytes = self._disk_free_provider()
        except Exception:
            return
        if free_bytes is None or free_bytes >= DISK_LOW_THRESHOLD_BYTES:
            return
        storage = self._storage
        if storage is None:
            return
        storage.add_activity(
            self.clock.now(),
            "disk_low",
            detail="啟動時磁碟可用空間低於 2 GB",
        )
        self._fire(self._on_notify, NOTIFY_DISK_LOW, MESSAGE_DISK_LOW)

    def _close_partial_resources(self) -> None:
        if self._keep_awake:
            try:
                power_session.set_keep_awake(False)
            except Exception:
                pass
            self._keep_awake = False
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
            self._inbox.put(("shutdown", None))
            engine_thread = self._engine_thread
            if engine_thread is not None:
                engine_thread.join(timeout=timeout)
            if self._keep_awake:
                try:
                    power_session.set_keep_awake(False)
                except Exception:
                    logger.exception("結束程式時重設電源狀態失敗")
                self._keep_awake = False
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

    def _capture_input_device_baseline(self) -> None:
        """在開始哨兵時記住當下的鍵鼠裝置；只用於判斷之後才接入的裝置。"""
        self._reported_external_event_id = None
        self._reported_external_device_paths.clear()
        provider = self._raw_input_device_provider
        if provider is None:
            self._input_device_baseline = frozenset()
            self._input_device_baseline_available = False
            return
        try:
            baseline = frozenset(str(path) for path in provider() if path)
            self._input_device_baseline_available = True
        except Exception as exc:
            logger.warning(
                "無法讀取開啟前的 Raw Input 裝置清單：%s", type(exc).__name__
            )
            baseline = frozenset()
            self._input_device_baseline_available = False
        self._input_device_baseline = baseline

    def _is_new_external_device_input(self, event: RawInputEvent) -> bool:
        return self._input_device_baseline_available and bool(event.device_path) and (
            event.device_path not in self._input_device_baseline
        )

    def _capture_pnp_device_baseline(self, now: float) -> None:
        self._pnp_devices = {}
        self._pnp_devices_available = False
        self._pnp_poll_next = 0.0
        if not self._enable_pnp_monitor:
            return
        try:
            self._pnp_devices = dict(list_pnp_devices())
            self._pnp_devices_available = True
        except Exception as exc:
            logger.warning(
                "無法讀取開啟前的 PnP 裝置清單：%s", type(exc).__name__
            )
            return
        self._pnp_poll_next = now + PNP_POLL_INTERVAL_SECONDS

    def _poll_pnp_devices(self, now: float) -> None:
        engine = self._engine
        if engine is None or not self._pnp_devices_available:
            return
        try:
            current_ids = list_pnp_device_ids()
        except Exception as exc:
            logger.warning("輪詢 PnP 裝置失敗：%s", type(exc).__name__)
            return

        previous = self._pnp_devices
        current: dict[str, str] = {}
        for instance_id in current_ids:
            label = previous.get(instance_id)
            if label is None:
                try:
                    label = get_pnp_device_label(instance_id)
                except Exception as exc:
                    logger.warning(
                        "讀取 PnP 裝置名稱失敗：%s", type(exc).__name__
                    )
                    label = instance_id[:180]
            current[instance_id] = label

        event = engine.current_event
        event_id = (
            event.event_id
            if event is not None
            and engine.state in (SentinelState.CAPTURING, SentinelState.ERROR)
            else None
        )
        timestamp = self.clock.now()
        actions: list[WriteActivity] = []
        for instance_id in sorted(current_ids - previous.keys()):
            actions.append(
                WriteActivity(
                    event_id=event_id,
                    timestamp=timestamp,
                    kind=EXTERNAL_DEVICE_ATTACHED_KIND,
                    detail=current[instance_id],
                )
            )
        for instance_id in sorted(previous.keys() - current_ids):
            actions.append(
                WriteActivity(
                    event_id=event_id,
                    timestamp=timestamp,
                    kind=EXTERNAL_DEVICE_DETACHED_KIND,
                    detail=previous[instance_id],
                )
            )
        self._pnp_devices = current
        if actions:
            self._dispatch_actions(actions)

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

    def list_external_device_activity(
        self,
        local_date: date | str,
    ) -> list[dict[str, Any]]:
        return self._require_storage().list_external_device_activity(local_date)

    def count_active_photos_for_date(self, local_date: date | str) -> int:
        return _count_active_photos_for_date(
            self._require_storage(),
            local_date,
        )

    def count_all_active_photos(self) -> int:
        return _count_all_active_photos(self._require_storage())

    def delete_photos_for_date(self, local_date: date | str) -> CleanupReport:
        report = _delete_photos_for_date(
            self._require_storage(),
            root_dir=self.root_dir,
            photos_root=self.photos_root,
            local_date=local_date,
        )
        logger.info(
            "手動刪除某日照片：examined=%s removed=%s marked=%s failed=%s",
            report.examined,
            report.removed_files,
            report.marked_deleted,
            len(report.failed),
        )
        if report.examined or report.failed or report.rejected:
            self._emit_data_changed()
        return report

    def delete_all_photos(self) -> CleanupReport:
        report = _delete_all_photos(
            self._require_storage(),
            root_dir=self.root_dir,
            photos_root=self.photos_root,
        )
        logger.info(
            "手動刪除全部照片：examined=%s removed=%s marked=%s failed=%s",
            report.examined,
            report.removed_files,
            report.marked_deleted,
            len(report.failed),
        )
        if report.examined or report.failed or report.rejected:
            self._emit_data_changed()
        return report

    # ------------------------------------------------------------------
    # 測試用注入點（不經過硬體）
    # ------------------------------------------------------------------

    def inject_input(self, kind: InputKind) -> None:
        self._require_started()
        self._inbox.put(("input", kind))

    def inject_raw_input(
        self,
        kind: RawInputKind,
        *,
        device_path: str | None = None,
    ) -> None:
        """測試用：模擬 Raw Input，可帶入裝置路徑以驗證新外接裝置判斷。"""
        self._require_started()
        self._inbox.put(("raw_input", RawInputEvent(kind, device_path)))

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
                self._maybe_daily_cleanup()
                now = self.clock.monotonic()
                if (
                    self._pnp_devices_available
                    and engine.state is not SentinelState.IDLE
                    and now >= self._pnp_poll_next
                ):
                    self._poll_pnp_devices(now)
                    self._pnp_poll_next = (
                        self.clock.monotonic() + PNP_POLL_INTERVAL_SECONDS
                    )
                    now = self.clock.monotonic()
                if now >= next_tick:
                    self._dispatch_actions(engine.tick(now))
                    self._sync_state()
                    next_tick = now + TICK_INTERVAL_SECONDS
                    now = self.clock.monotonic()
                timeout = max(0.0, next_tick - now)
                if (
                    self._pnp_devices_available
                    and engine.state is not SentinelState.IDLE
                ):
                    timeout = min(
                        timeout,
                        max(0.0, self._pnp_poll_next - now),
                    )
                try:
                    item = self._inbox.get(timeout=timeout)
                except queue.Empty:
                    continue
                tag = item[0]
                payload = item[1] if len(item) > 1 else None
                if tag == "shutdown":
                    self._shutdown_on_engine()
                    break
                self._process_inbox_item(tag, payload)
                self._sync_state()
        except BaseException as exc:
            self._report_error(
                f"引擎執行緒發生未預期錯誤：{type(exc).__name__}: {exc}"
            )
        finally:
            if self._keep_awake:
                try:
                    power_session.set_keep_awake(False)
                except Exception:
                    logger.exception("引擎執行緒結束時重設電源狀態失敗")
                self._keep_awake = False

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
            previous_event = engine.current_event
            previous_event_id = (
                previous_event.event_id if previous_event is not None else None
            )
            raw_input_event: RawInputEvent | None = None
            if tag == "arm":
                if engine.state is SentinelState.IDLE:
                    self._capture_input_device_baseline()
                    self._capture_pnp_device_baseline(now)
                actions = engine.arm(now)
            elif tag == "stop":
                actions = engine.stop(now)
            elif tag == "toggle_hotkey":
                if engine.state is SentinelState.IDLE:
                    self._capture_input_device_baseline()
                    self._capture_pnp_device_baseline(now)
                    actions = engine.arm(now)
                else:
                    actions = engine.stop(now)
            elif tag == "power_suspend":
                actions = engine.handle_power_suspend(now)
            elif tag == "power_resume":
                actions = engine.handle_power_resume(now)
            elif tag == "session_lock":
                actions = engine.handle_session_lock(now)
            elif tag == "session_unlock":
                actions = engine.handle_session_unlock(now)
            elif tag == "show_panel":
                self._fire(self._on_show_panel_requested)
                actions = []
            elif tag == "input":
                actions = engine.handle_input(payload, now)
            elif tag == "raw_input":
                raw_input_event = payload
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
            current_event = engine.current_event
            if (
                current_event is not None
                and current_event.event_id != previous_event_id
            ):
                # 前景沒有改變時不會有 foreground 訊息；事件開始時補一次
                # 快照，確保每個事件都知道當時在哪個視窗。
                try:
                    change = current_foreground_change()
                except Exception as exc:
                    logger.warning(
                        "讀取事件開始時的前景視窗失敗：%s: %s",
                        type(exc).__name__,
                        exc,
                    )
                    change = None
                if change is not None:
                    actions.extend(
                        engine.handle_foreground_change(
                            change.process_name or "",
                            change.window_title,
                            window_key=change.hwnd,
                            now=now,
                        )
                    )
            if (
                raw_input_event is not None
                and current_event is not None
                and self._is_new_external_device_input(raw_input_event)
            ):
                event_id = str(current_event.event_id)
                if self._reported_external_event_id != event_id:
                    self._reported_external_event_id = event_id
                    self._reported_external_device_paths.clear()
                device_path = str(raw_input_event.device_path)
                if device_path not in self._reported_external_device_paths:
                    self._reported_external_device_paths.add(device_path)
                    device_type = (
                        "鍵盤"
                        if raw_input_event.kind is RawInputKind.KEY_DOWN
                        else "滑鼠"
                    )
                    actions.append(
                        WriteActivity(
                            event_id=event_id,
                            timestamp=self.clock.now(),
                            kind=EXTERNAL_DEVICE_INPUT_KIND,
                            detail=f"開啟哨兵後才接入的{device_type}輸入",
                        )
                    )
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
        if self._win32_thread is not None:
            self._win32_thread.set_hotkey(config.toggle_hotkey)
        self._run_retention_cleanup(config)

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
            if action.kind in EXTERNAL_DEVICE_ACTIVITY_KINDS:
                self._emit_data_changed()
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
            power_session.set_keep_awake(action.enabled)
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
