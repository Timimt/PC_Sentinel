"""PC Sentinel 的事件引擎（純 Python）。

這個模組只接收輸入事件、時間與拍照結果，回傳要執行的動作；不直接呼叫
Win32、OpenCV 或 Qt，也不直接讀寫資料庫。

時間：
    * 排程、超時與重試一律使用 ``clock.monotonic()`` 的秒數。
    * 寫入紀錄的時間戳使用 ``clock.now()``（含時區偏移的 datetime）。

狀態：
    * IDLE：未開啟哨兵。
    * ARMED：已開啟，等待第一個有效輸入。
    * CAPTURING：事件進行中，依設定要求拍照。
    * ERROR：事件進行中但攝影機或系統（例如磁碟空間不足）失敗；
      仍會記錄活動，直到無輸入超時。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import StrEnum
from typing import Callable, Union

from clock import Clock


class SentinelState(StrEnum):
    IDLE = "IDLE"
    ARMED = "ARMED"
    CAPTURING = "CAPTURING"
    ERROR = "ERROR"


class InputKind(StrEnum):
    KEY_DOWN = "key_down"
    MOUSE_CLICK = "mouse_click"
    MOUSE_MOVE = "mouse_move"


class CameraStatus(StrEnum):
    OK = "ok"
    FAILED = "failed"
    UNAVAILABLE = "unavailable"


END_REASON_INACTIVE = "inactive_timeout"
END_REASON_MANUAL = "manual_stop"
END_REASON_APP_EXIT = "app_exit"
END_REASON_SLEEP = "sleep"

NOTIFY_EVENT_START = "event_start"
NOTIFY_CAMERA_ERROR = "camera_error"
NOTIFY_DAILY_PHOTO_CAP = "daily_photo_cap"
NOTIFY_DISK_LOW = "disk_low"

MESSAGE_EVENT_START = "哨兵偵測到操作，正在拍攝"
MESSAGE_CAMERA_ERROR = (
    "攝影機目前無法使用：可能被其他程式占用，"
    "或 Windows 隱私權設定不允許桌面應用程式使用攝影機。"
)
MESSAGE_DAILY_PHOTO_CAP = "已達每日照片上限，今日停止拍攝；活動紀錄仍會繼續。"
DAILY_CAP_DETAIL = "已達每日照片上限，今日停止拍攝"
MESSAGE_DISK_LOW = "磁碟可用空間低於 2 GB，已停止拍攝照片；活動紀錄仍會繼續。"
DISK_LOW_DETAIL = "磁碟可用空間低於 2 GB，停止拍照"
DISK_LOW_THRESHOLD_BYTES = 2 * 1024**3


# ---------------------------------------------------------------------------
# 回傳給協調層執行的動作
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CreateEvent:
    event_id: str
    start_time: datetime
    camera_status: str = CameraStatus.UNAVAILABLE.value


@dataclass(frozen=True, slots=True)
class OpenCamera:
    event_id: str
    start_time: datetime | None = None


@dataclass(frozen=True, slots=True)
class TakePhoto:
    event_id: str
    reason: str = "interval"  # initial / interval / retry / daily_reset


@dataclass(frozen=True, slots=True)
class ReleaseCamera:
    event_id: str
    reason: str


@dataclass(frozen=True, slots=True)
class FinishEvent:
    event_id: str
    end_time: datetime
    end_reason: str
    photo_count: int
    photo_fail_count: int
    camera_status: str


@dataclass(frozen=True, slots=True)
class RecordPhoto:
    event_id: str
    taken_at: datetime
    file_path: str
    is_dark: bool
    file_size: int


@dataclass(frozen=True, slots=True)
class RecordPhotoFailure:
    event_id: str


@dataclass(frozen=True, slots=True)
class WriteActivity:
    event_id: str | None
    timestamp: datetime
    kind: str
    process_name: str | None = None
    window_title: str | None = None
    detail: str | None = None


@dataclass(frozen=True, slots=True)
class WriteInputBucket:
    event_id: str
    bucket_start: datetime
    key_down_count: int = 0
    mouse_click_count: int = 0
    mouse_move_count: int = 0


@dataclass(frozen=True, slots=True)
class SetPowerKeepAwake:
    enabled: bool


@dataclass(frozen=True, slots=True)
class Notify:
    kind: str
    message: str


Action = Union[
    CreateEvent,
    OpenCamera,
    TakePhoto,
    ReleaseCamera,
    FinishEvent,
    RecordPhoto,
    RecordPhotoFailure,
    WriteActivity,
    WriteInputBucket,
    SetPowerKeepAwake,
    Notify,
]


@dataclass(frozen=True, slots=True)
class PhotoResult:
    """攝影機執行緒回報的拍照結果。

    phase:
        * ``"open"``：開啟攝影機失敗。只有在重試週期內才會再排下一次重試。
        * ``"capture"``：已開啟但拍攝或讀取失敗，10 秒後重試開啟。
    """

    event_id: str
    ok: bool
    phase: str = "capture"
    taken_at: datetime | None = None
    taken_at_monotonic: float | None = None
    file_path: str | None = None
    is_dark: bool = False
    file_size: int = 0
    error: str | None = None

    def __post_init__(self) -> None:
        if self.phase not in ("open", "capture"):
            raise ValueError("phase 必須是 'open' 或 'capture'")
        if self.ok:
            if self.taken_at is None or not self.file_path:
                raise ValueError("成功的拍照結果必須包含拍攝時間與檔案路徑")
            if self.taken_at.tzinfo is None or self.taken_at.utcoffset() is None:
                raise ValueError("拍攝時間必須包含時區偏移")


@dataclass(frozen=True, slots=True)
class EngineSettings:
    capture_interval_sec: float = 10.0
    inactivity_timeout_sec: float = 30.0
    daily_photo_limit: int = 1000  # 0 表示不限制
    arm_grace_sec: float = 1.0
    input_bucket_sec: float = 30.0
    camera_retry_sec: float = 10.0
    record_window_title: bool = True
    notify_on_event_start: bool = True

    def __post_init__(self) -> None:
        if self.capture_interval_sec <= 0:
            raise ValueError("拍攝間隔必須大於 0")
        if self.inactivity_timeout_sec <= 0:
            raise ValueError("無輸入結束時間必須大於 0")
        if self.daily_photo_limit < 0:
            raise ValueError("每日照片上限不可為負數")
        if self.arm_grace_sec < 0:
            raise ValueError("啟動寬限時間不可為負數")
        if self.input_bucket_sec <= 0:
            raise ValueError("輸入統計區間必須大於 0")
        if self.camera_retry_sec <= 0:
            raise ValueError("攝影機重試間隔必須大於 0")


@dataclass(frozen=True, slots=True)
class EventSnapshot:
    event_id: str
    start_time: datetime
    start_monotonic: float
    last_input_monotonic: float
    camera_status: str
    photo_count: int
    photo_fail_count: int


@dataclass(slots=True)
class _ActiveEvent:
    event_id: str
    start_mono: float
    start_time: datetime
    last_input_mono: float
    camera_status: str = CameraStatus.UNAVAILABLE.value
    photo_count: int = 0
    photo_fail_count: int = 0
    next_photo_due: float | None = None
    photo_in_flight: bool = False
    retry_at: float | None = None
    camera_open: bool = False
    in_retry_cycle: bool = False
    cap_announced: bool = False
    disk_low_announced: bool = False
    bucket_index: int = 0
    key_down_count: int = 0
    mouse_click_count: int = 0
    mouse_move_count: int = 0


class EventEngine:
    """哨兵狀態機。"""

    def __init__(
        self,
        clock: Clock,
        settings: EngineSettings | None = None,
        *,
        daily_photo_count: int = 0,
        event_id_factory: Callable[[], str] | None = None,
        disk_free_provider: Callable[[], int | None] | None = None,
    ) -> None:
        if daily_photo_count < 0:
            raise ValueError("每日照片計數不可為負數")
        self.clock = clock
        self.settings = settings or EngineSettings()
        self._state = SentinelState.IDLE
        self._event: _ActiveEvent | None = None
        self._armed_at: float | None = None
        self._event_id_factory = event_id_factory or (lambda: uuid.uuid4().hex)
        self._disk_free_provider = disk_free_provider
        self._daily_date: date = clock.now().date()
        self._daily_count: int = int(daily_photo_count)
        self._last_foreground_key: object | None = None
        self._last_foreground_mono: float | None = None

    # ------------------------------------------------------------------
    # 唯讀狀態
    # ------------------------------------------------------------------

    @property
    def state(self) -> SentinelState:
        return self._state

    @property
    def current_event(self) -> EventSnapshot | None:
        event = self._event
        if event is None:
            return None
        return EventSnapshot(
            event_id=event.event_id,
            start_time=event.start_time,
            start_monotonic=event.start_mono,
            last_input_monotonic=event.last_input_mono,
            camera_status=event.camera_status,
            photo_count=event.photo_count,
            photo_fail_count=event.photo_fail_count,
        )

    @property
    def daily_photo_count(self) -> int:
        return self._daily_count

    @property
    def daily_photo_date(self) -> date:
        return self._daily_date

    def set_daily_photo_count(self, count: int, local_date: date | None = None) -> None:
        """啟動時從資料庫同步今日照片數，或測試時直接設定。"""
        if count < 0:
            raise ValueError("每日照片計數不可為負數")
        self._daily_date = local_date or self.clock.now().date()
        self._daily_count = int(count)

    # ------------------------------------------------------------------
    # 時間與每日計數
    # ------------------------------------------------------------------

    def _resolve_now(self, now: float | None) -> float:
        return self.clock.monotonic() if now is None else float(now)

    def _roll_day(self, wall: datetime) -> bool:
        """本地日期改變時重設每日照片計數（每天 00:00）。"""
        today = wall.date()
        if today != self._daily_date:
            self._daily_date = today
            self._daily_count = 0
            return True
        return False

    def _limit_reached(self) -> bool:
        limit = self.settings.daily_photo_limit
        return limit > 0 and self._daily_count >= limit

    # ------------------------------------------------------------------
    # 使用者操作
    # ------------------------------------------------------------------

    def arm(self, now: float | None = None) -> list[Action]:
        """IDLE -> ARMED；啟動後 1 秒內的輸入不計入事件。"""
        t = self._resolve_now(now)
        wall = self.clock.now()
        self._roll_day(wall)
        if self._state is not SentinelState.IDLE:
            return []
        self._state = SentinelState.ARMED
        self._armed_at = t
        self._reset_foreground_dedupe()
        return [
            SetPowerKeepAwake(True),
            WriteActivity(
                event_id=None,
                timestamp=wall,
                kind="sentinel_armed",
            ),
        ]

    def stop(
        self,
        now: float | None = None,
        *,
        end_reason: str = END_REASON_MANUAL,
    ) -> list[Action]:
        """任何狀態 -> IDLE；事件進行中先以指定原因結束（預設 manual_stop）。"""
        t = self._resolve_now(now)
        wall = self.clock.now()
        self._roll_day(wall)
        if self._state is SentinelState.IDLE:
            return []

        actions: list[Action] = []
        if self._event is not None and self._state in (
            SentinelState.CAPTURING,
            SentinelState.ERROR,
        ):
            actions.extend(
                self._finish_event(
                    self._event,
                    wall,
                    end_reason,
                    SentinelState.IDLE,
                )
            )
        else:
            self._event = None
            self._state = SentinelState.IDLE
            self._armed_at = None
            self._reset_foreground_dedupe()

        actions.append(SetPowerKeepAwake(False))
        actions.append(
            WriteActivity(
                event_id=None,
                timestamp=wall,
                kind="sentinel_disarmed",
            )
        )
        return actions

    # ------------------------------------------------------------------
    # 系統事件：睡眠、喚醒、工作階段鎖定
    # ------------------------------------------------------------------

    def handle_power_suspend(self, now: float | None = None) -> list[Action]:
        """PBT_APMSUSPEND：事件中斷（sleep）、釋放攝影機，寫 power_suspend。"""
        wall = self.clock.now()
        self._roll_day(wall)
        actions: list[Action] = []
        event = self._event
        event_id = event.event_id if event is not None else None
        if event is not None and self._state in (
            SentinelState.CAPTURING,
            SentinelState.ERROR,
        ):
            actions.extend(
                self._finish_event(
                    event,
                    wall,
                    END_REASON_SLEEP,
                    SentinelState.ARMED,
                )
            )
        actions.append(
            WriteActivity(
                event_id=event_id,
                timestamp=wall,
                kind="power_suspend",
            )
        )
        return actions

    def handle_power_resume(self, now: float | None = None) -> list[Action]:
        """PBT_APMRESUMEAUTOMATIC：寫 power_resume；仍開啟則回 ARMED。"""
        wall = self.clock.now()
        self._roll_day(wall)
        actions: list[Action] = []
        event = self._event
        if event is not None and self._state in (
            SentinelState.CAPTURING,
            SentinelState.ERROR,
        ):
            # 正常情況下 suspend 已結束事件；若漏接 suspend，也不自動續拍。
            actions.extend(
                self._finish_event(
                    event,
                    wall,
                    END_REASON_SLEEP,
                    SentinelState.ARMED,
                )
            )
        elif self._state not in (SentinelState.IDLE, SentinelState.ARMED):
            self._state = SentinelState.ARMED
        actions.append(
            WriteActivity(
                event_id=None,
                timestamp=wall,
                kind="power_resume",
            )
        )
        if self._state is SentinelState.ARMED:
            actions.append(SetPowerKeepAwake(True))
        return actions

    def _session_activity(
        self,
        kind: str,
        now: float | None = None,
    ) -> list[Action]:
        self._resolve_now(now)
        wall = self.clock.now()
        self._roll_day(wall)
        return [
            WriteActivity(
                event_id=self._event.event_id if self._event is not None else None,
                timestamp=wall,
                kind=kind,
            )
        ]

    def handle_session_lock(self, now: float | None = None) -> list[Action]:
        return self._session_activity("session_lock", now)

    def handle_session_unlock(self, now: float | None = None) -> list[Action]:
        return self._session_activity("session_unlock", now)

    # ------------------------------------------------------------------
    # 輸入與計時
    # ------------------------------------------------------------------

    def handle_input(
        self,
        kind: InputKind,
        now: float | None = None,
    ) -> list[Action]:
        """接收一個有效輸入（不包含按鍵值或座標）。"""
        t = self._resolve_now(now)
        wall = self.clock.now()
        self._roll_day(wall)
        kind = InputKind(kind)

        if self._state is SentinelState.IDLE:
            return []

        if self._state is SentinelState.ARMED:
            if (
                self._armed_at is None
                or (t - self._armed_at) < self.settings.arm_grace_sec
            ):
                return []
            actions = self._begin_event(t, wall)
            event = self._event
            assert event is not None
            self._count_input(event, kind)
            return actions

        event = self._event
        if event is None:
            return []
        actions = self._advance_buckets(event, t)
        self._count_input(event, kind)
        event.last_input_mono = t
        if self._state is SentinelState.CAPTURING:
            actions.extend(self._maybe_request_scheduled_photo(event, t))
        return actions

    def tick(self, now: float | None = None) -> list[Action]:
        """引擎執行緒每 0.5 秒呼叫；處理超時、排程與攝影機重試。"""
        t = self._resolve_now(now)
        wall = self.clock.now()
        day_changed = self._roll_day(wall)
        if self._state in (SentinelState.IDLE, SentinelState.ARMED):
            return []
        event = self._event
        if event is None:
            return []

        actions = self._advance_buckets(event, t)
        if day_changed:
            event.cap_announced = False

        if t - event.last_input_mono >= self.settings.inactivity_timeout_sec:
            actions.extend(
                self._finish_event(
                    event,
                    wall,
                    END_REASON_INACTIVE,
                    SentinelState.ARMED,
                )
            )
            return actions

        if day_changed and self._state is SentinelState.CAPTURING:
            # 昨天已達上限而停止拍照；今天 00:00 重設後可直接恢復。
            if (
                not self._limit_reached()
                and not event.photo_in_flight
                and event.retry_at is None
                and event.next_photo_due is None
            ):
                if self._disk_is_low():
                    actions.extend(
                        self._enter_disk_low(
                            event, release_camera=event.camera_open
                        )
                    )
                else:
                    actions.extend(
                        self._start_photo_cycle(event, t, "daily_reset")
                    )

        if self._state is SentinelState.CAPTURING:
            actions.extend(self._maybe_request_scheduled_photo(event, t))
        elif self._state is SentinelState.ERROR:
            actions.extend(self._maybe_retry_camera(event, t))
        return actions

    def handle_foreground_change(
        self,
        process_name: str,
        window_title: str | None,
        *,
        window_key: object | None = None,
        now: float | None = None,
    ) -> list[Action]:
        """前景視窗改變時呼叫；同一個視窗 1 秒內重複觸發只記一次。

        IDLE 不記錄；ARMED、CAPTURING 與攝影機失敗的 ERROR（事件仍進行中）
        都會記錄。關閉標題記錄時 window_title 寫入 NULL。
        """
        t = self._resolve_now(now)
        if self._state is SentinelState.IDLE:
            return []
        wall = self.clock.now()
        self._roll_day(wall)

        dedupe_key = (
            window_key
            if window_key is not None
            else (process_name, window_title if window_title is not None else "")
        )
        if (
            self._last_foreground_mono is not None
            and self._last_foreground_key == dedupe_key
            and (t - self._last_foreground_mono) < 1.0
        ):
            return []
        self._last_foreground_key = dedupe_key
        self._last_foreground_mono = t

        stored_title: str | None = None
        if self.settings.record_window_title and window_title is not None:
            stored_title = window_title[:200]
        return [
            WriteActivity(
                event_id=self._event.event_id if self._event is not None else None,
                timestamp=wall,
                kind="foreground_change",
                process_name=process_name,
                window_title=stored_title,
            )
        ]

    # ------------------------------------------------------------------
    # 事件開始與結束
    # ------------------------------------------------------------------

    def _begin_event(self, t: float, wall: datetime) -> list[Action]:
        event_id = str(self._event_id_factory())
        event = _ActiveEvent(
            event_id=event_id,
            start_mono=t,
            start_time=wall,
            last_input_mono=t,
        )
        self._event = event
        self._state = SentinelState.CAPTURING
        self._reset_foreground_dedupe()
        actions: list[Action] = [
            CreateEvent(
                event_id=event_id,
                start_time=wall,
                camera_status=CameraStatus.UNAVAILABLE.value,
            )
        ]
        if self._limit_reached():
            # 今日額度已用完：仍建立事件與統計輸入，但不開啟攝影機。
            actions.extend(self._daily_cap_actions(event, wall, release_camera=False))
            return actions
        if self._disk_is_low():
            actions.extend(self._enter_disk_low(event, release_camera=False))
            return actions

        if self.settings.notify_on_event_start:
            actions.append(Notify(NOTIFY_EVENT_START, MESSAGE_EVENT_START))
        actions.extend(self._start_photo_cycle(event, t, "initial"))
        return actions

    def _finish_event(
        self,
        event: _ActiveEvent,
        wall: datetime,
        reason: str,
        next_state: SentinelState,
    ) -> list[Action]:
        actions: list[Action] = []
        bucket = self._bucket_action(event)
        if bucket is not None:
            actions.append(bucket)
        actions.append(ReleaseCamera(event.event_id, reason=reason))
        actions.append(
            FinishEvent(
                event_id=event.event_id,
                end_time=wall,
                end_reason=reason,
                photo_count=event.photo_count,
                photo_fail_count=event.photo_fail_count,
                camera_status=event.camera_status,
            )
        )
        self._event = None
        self._state = next_state
        if next_state is SentinelState.IDLE:
            self._armed_at = None
            self._reset_foreground_dedupe()
        # 逾時回到 ARMED 時不重設 _armed_at，因此下一個輸入可立即建立事件。
        return actions

    # ------------------------------------------------------------------
    # 拍照排程與攝影機結果
    # ------------------------------------------------------------------

    def _start_photo_cycle(
        self,
        event: _ActiveEvent,
        t: float,
        reason: str,
    ) -> list[Action]:
        actions: list[Action] = []
        if not event.camera_open:
            actions.append(
                OpenCamera(event.event_id, start_time=event.start_time)
            )
            event.camera_open = True
        actions.append(TakePhoto(event.event_id, reason=reason))
        event.photo_in_flight = True
        event.retry_at = None
        event.next_photo_due = t + self.settings.capture_interval_sec
        return actions

    def _maybe_request_scheduled_photo(
        self,
        event: _ActiveEvent,
        t: float,
    ) -> list[Action]:
        if event.photo_in_flight or event.retry_at is not None:
            return []
        if self._limit_reached():
            return []
        if event.next_photo_due is None or t < event.next_photo_due:
            return []
        if self._disk_is_low():
            return self._enter_disk_low(event, release_camera=event.camera_open)
        return self._start_photo_cycle(event, t, "interval")

    def _maybe_retry_camera(
        self,
        event: _ActiveEvent,
        t: float,
    ) -> list[Action]:
        if event.retry_at is None or t < event.retry_at:
            return []
        if event.photo_in_flight:
            return []
        if self._disk_is_low():
            return self._enter_disk_low(event, release_camera=event.camera_open)
        return self._start_photo_cycle(event, t, "retry")

    def handle_photo_result(
        self,
        result: PhotoResult,
        now: float | None = None,
    ) -> list[Action]:
        """接收攝影機執行緒的拍照結果（成功或失敗）。"""
        t = self._resolve_now(now)
        wall = self.clock.now()
        self._roll_day(wall)
        event = self._event
        if event is None or result.event_id != event.event_id:
            return []
        if self._state not in (SentinelState.CAPTURING, SentinelState.ERROR):
            return []

        if result.ok:
            # PhotoResult.__post_init__ 已確認這兩個欄位。
            assert result.taken_at is not None
            assert result.file_path is not None
            captured_mono = (
                result.taken_at_monotonic
                if result.taken_at_monotonic is not None
                else t
            )
            event.photo_in_flight = False
            event.retry_at = None
            event.in_retry_cycle = False
            event.photo_count += 1
            if event.camera_status != CameraStatus.FAILED.value:
                event.camera_status = CameraStatus.OK.value
            if self._state is SentinelState.ERROR:
                self._state = SentinelState.CAPTURING
            if result.taken_at.date() == self._daily_date:
                self._daily_count += 1

            actions: list[Action] = [
                RecordPhoto(
                    event_id=event.event_id,
                    taken_at=result.taken_at,
                    file_path=result.file_path,
                    is_dark=bool(result.is_dark),
                    file_size=int(result.file_size),
                )
            ]
            if self._limit_reached():
                actions.extend(
                    self._daily_cap_actions(event, wall, release_camera=True)
                )
            else:
                event.next_photo_due = (
                    captured_mono + self.settings.capture_interval_sec
                )
            return actions

        return self._handle_camera_failure(event, result, t, wall)

    def _handle_camera_failure(
        self,
        event: _ActiveEvent,
        result: PhotoResult,
        t: float,
        wall: datetime,
    ) -> list[Action]:
        actions: list[Action] = [RecordPhotoFailure(event.event_id)]
        event.photo_in_flight = False
        event.photo_fail_count += 1
        # 只要本次事件曾發生攝影機失敗，事件結束時的 camera_status 就保留 failed。
        event.camera_status = CameraStatus.FAILED.value

        if event.camera_open:
            actions.append(ReleaseCamera(event.event_id, reason="camera_error"))
            event.camera_open = False

        actions.append(
            WriteActivity(
                event_id=event.event_id,
                timestamp=wall,
                kind="camera_error",
                detail=result.error or "camera_error",
            )
        )
        actions.append(Notify(NOTIFY_CAMERA_ERROR, MESSAGE_CAMERA_ERROR))

        self._state = SentinelState.ERROR
        event.next_photo_due = None

        if result.phase == "capture" or event.in_retry_cycle:
            # 事件中途讀取失敗（或重試又失敗）：每 10 秒再試一次。
            event.in_retry_cycle = True
            event.retry_at = t + self.settings.camera_retry_sec
        else:
            # 新事件第一次開啟失敗：本次事件不再重試，下一個事件才重開。
            event.in_retry_cycle = False
            event.retry_at = None
        return actions

    def _daily_cap_actions(
        self,
        event: _ActiveEvent,
        wall: datetime,
        *,
        release_camera: bool,
    ) -> list[Action]:
        actions: list[Action] = []
        if release_camera and event.camera_open:
            actions.append(ReleaseCamera(event.event_id, reason="daily_cap"))
            event.camera_open = False
        event.photo_in_flight = False
        event.retry_at = None
        event.next_photo_due = None
        if not event.cap_announced:
            event.cap_announced = True
            actions.append(
                WriteActivity(
                    event_id=event.event_id,
                    timestamp=wall,
                    kind="photo_skipped_daily_cap",
                    detail=DAILY_CAP_DETAIL,
                )
            )
            actions.append(
                Notify(NOTIFY_DAILY_PHOTO_CAP, MESSAGE_DAILY_PHOTO_CAP)
            )
        return actions

    # ------------------------------------------------------------------
    # 磁碟空間不足
    # ------------------------------------------------------------------

    def _disk_is_low(self) -> bool:
        if self._disk_free_provider is None:
            return False
        try:
            free_bytes = self._disk_free_provider()
        except Exception:
            return False
        return free_bytes is not None and free_bytes < DISK_LOW_THRESHOLD_BYTES

    def _enter_disk_low(
        self,
        event: _ActiveEvent,
        *,
        release_camera: bool,
    ) -> list[Action]:
        wall = self.clock.now()
        actions: list[Action] = []
        if release_camera and event.camera_open:
            actions.append(ReleaseCamera(event.event_id, reason="disk_low"))
            event.camera_open = False
        event.photo_in_flight = False
        event.retry_at = None
        event.next_photo_due = None
        event.in_retry_cycle = False
        self._state = SentinelState.ERROR
        if not event.disk_low_announced:
            event.disk_low_announced = True
            actions.append(
                WriteActivity(
                    event_id=event.event_id,
                    timestamp=wall,
                    kind="disk_low",
                    detail=DISK_LOW_DETAIL,
                )
            )
            actions.append(Notify(NOTIFY_DISK_LOW, MESSAGE_DISK_LOW))
        return actions

    # ------------------------------------------------------------------
    # 輸入統計區間
    # ------------------------------------------------------------------

    @staticmethod
    def _count_input(event: _ActiveEvent, kind: InputKind) -> None:
        if kind is InputKind.KEY_DOWN:
            event.key_down_count += 1
        elif kind is InputKind.MOUSE_CLICK:
            event.mouse_click_count += 1
        elif kind is InputKind.MOUSE_MOVE:
            event.mouse_move_count += 1

    def _bucket_action(self, event: _ActiveEvent) -> WriteInputBucket | None:
        if not (
            event.key_down_count
            or event.mouse_click_count
            or event.mouse_move_count
        ):
            return None
        bucket_start = event.start_time + timedelta(
            seconds=event.bucket_index * self.settings.input_bucket_sec
        )
        return WriteInputBucket(
            event_id=event.event_id,
            bucket_start=bucket_start,
            key_down_count=event.key_down_count,
            mouse_click_count=event.mouse_click_count,
            mouse_move_count=event.mouse_move_count,
        )

    def _advance_buckets(self, event: _ActiveEvent, t: float) -> list[Action]:
        width = self.settings.input_bucket_sec
        index = int((t - event.start_mono) // width)
        if index <= event.bucket_index:
            return []
        actions: list[Action] = []
        bucket = self._bucket_action(event)
        if bucket is not None:
            actions.append(bucket)
        event.bucket_index = index
        event.key_down_count = 0
        event.mouse_click_count = 0
        event.mouse_move_count = 0
        return actions

    # ------------------------------------------------------------------
    # 其他
    # ------------------------------------------------------------------

    def _reset_foreground_dedupe(self) -> None:
        self._last_foreground_key = None
        self._last_foreground_mono = None
