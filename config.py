"""設定檔讀寫、預設值與照片資料夾警告檢查。"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from hotkey import normalize_hotkey

APP_DIR_NAME = "PC_Sentinel"
CONFIG_FILENAME = "config.json"

DEFAULT_CAMERA_INDEX = 0
DEFAULT_CAPTURE_INTERVAL_SEC = 10
DEFAULT_INACTIVITY_TIMEOUT_SEC = 30
DEFAULT_DAILY_PHOTO_LIMIT = 1000
DEFAULT_RETENTION_DAYS: int | None = 90
DEFAULT_RECORD_WINDOW_TITLE = True
DEFAULT_NOTIFY_ON_EVENT_START = True
DEFAULT_AUTOSTART = True
DEFAULT_TOGGLE_HOTKEY = "Ctrl+Alt+S"

CAPTURE_INTERVAL_RANGE_SEC = (5, 60)
INACTIVITY_TIMEOUT_RANGE_SEC = (10, 120)
RETENTION_CHOICES = (30, 90, 180)

logger = logging.getLogger(__name__)


def app_data_root(environ: Mapping[str, str] | None = None) -> Path:
    """回傳 %LOCALAPPDATA%\\PC_Sentinel；不寫死使用者路徑。"""
    env = os.environ if environ is None else environ
    local_app_data = env.get("LOCALAPPDATA")
    if not local_app_data:
        raise RuntimeError("找不到 LOCALAPPDATA 環境變數，無法決定資料根目錄")
    return Path(local_app_data) / APP_DIR_NAME


def _platform_default_photos_dir() -> str:
    return str(app_data_root() / "Photos")


@dataclass(slots=True)
class AppConfig:
    """應用程式設定；JSON 中的 retention_days 為 null 代表永久保存。"""

    camera_index: int = DEFAULT_CAMERA_INDEX
    capture_interval_sec: int = DEFAULT_CAPTURE_INTERVAL_SEC
    inactivity_timeout_sec: int = DEFAULT_INACTIVITY_TIMEOUT_SEC
    daily_photo_limit: int = DEFAULT_DAILY_PHOTO_LIMIT
    retention_days: int | None = DEFAULT_RETENTION_DAYS
    record_window_title: bool = DEFAULT_RECORD_WINDOW_TITLE
    notify_on_event_start: bool = DEFAULT_NOTIFY_ON_EVENT_START
    autostart: bool = DEFAULT_AUTOSTART
    toggle_hotkey: str = DEFAULT_TOGGLE_HOTKEY
    photos_dir: str = field(default_factory=_platform_default_photos_dir)

    def to_dict(self) -> dict[str, Any]:
        return {
            "camera_index": self.camera_index,
            "capture_interval_sec": self.capture_interval_sec,
            "inactivity_timeout_sec": self.inactivity_timeout_sec,
            "daily_photo_limit": self.daily_photo_limit,
            "retention_days": self.retention_days,
            "record_window_title": self.record_window_title,
            "notify_on_event_start": self.notify_on_event_start,
            "autostart": self.autostart,
            "toggle_hotkey": self.toggle_hotkey,
            "photos_dir": self.photos_dir,
        }


def _to_int(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else None
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return None
    return None


def _to_bool(value: Any, default: bool) -> bool:
    return value if isinstance(value, bool) else default


def _normalise_photos_dir(
    value: Any,
    *,
    default_photos_dir: Path,
    root_dir: Path | None,
) -> str:
    if not isinstance(value, str) or not value.strip():
        return str(default_photos_dir)
    expanded = os.path.expandvars(os.path.expanduser(value.strip()))
    candidate = Path(expanded)
    if not candidate.is_absolute():
        base = root_dir if root_dir is not None else default_photos_dir.parent
        candidate = base / candidate
    try:
        return os.path.normpath(str(candidate))
    except (OSError, ValueError):
        return str(default_photos_dir)


def sanitize_config(
    raw: Mapping[str, Any] | None,
    *,
    default_photos_dir: str | Path,
    root_dir: str | Path | None = None,
) -> AppConfig:
    """合併預設值並修正超出規格範圍的設定。"""
    default_photos = Path(default_photos_dir)
    defaults = AppConfig(photos_dir=str(default_photos))
    data: Mapping[str, Any] = raw if isinstance(raw, Mapping) else {}

    camera_value = _to_int(data.get("camera_index"))
    camera_index = (
        defaults.camera_index
        if camera_value is None
        else max(0, min(3, camera_value))
    )

    interval_value = _to_int(data.get("capture_interval_sec"))
    low, high = CAPTURE_INTERVAL_RANGE_SEC
    capture_interval = (
        defaults.capture_interval_sec
        if interval_value is None
        else max(low, min(high, interval_value))
    )

    timeout_value = _to_int(data.get("inactivity_timeout_sec"))
    low, high = INACTIVITY_TIMEOUT_RANGE_SEC
    inactivity_timeout = (
        defaults.inactivity_timeout_sec
        if timeout_value is None
        else max(low, min(high, timeout_value))
    )

    daily_value = _to_int(data.get("daily_photo_limit"))
    daily_photo_limit = (
        defaults.daily_photo_limit
        if daily_value is None or daily_value < 0
        else daily_value
    )

    retention_raw = data.get("retention_days", defaults.retention_days)
    if retention_raw is None:
        retention_days: int | None = None
    else:
        retention_value = _to_int(retention_raw)
        if retention_value == 0:
            retention_days = None
        elif retention_value in RETENTION_CHOICES:
            retention_days = retention_value
        else:
            retention_days = defaults.retention_days

    record_window_title = _to_bool(
        data.get("record_window_title"), defaults.record_window_title
    )
    notify_on_event_start = _to_bool(
        data.get("notify_on_event_start"), defaults.notify_on_event_start
    )
    autostart = _to_bool(data.get("autostart"), defaults.autostart)
    raw_hotkey = data.get("toggle_hotkey", defaults.toggle_hotkey)
    if raw_hotkey is None:
        toggle_hotkey = ""
    elif isinstance(raw_hotkey, str):
        try:
            normalized_hotkey = normalize_hotkey(raw_hotkey)
        except ValueError:
            toggle_hotkey = defaults.toggle_hotkey
        else:
            toggle_hotkey = normalized_hotkey or ""
    else:
        toggle_hotkey = defaults.toggle_hotkey

    root = Path(root_dir) if root_dir is not None else None
    photos_dir = _normalise_photos_dir(
        data.get("photos_dir"),
        default_photos_dir=default_photos,
        root_dir=root,
    )

    return AppConfig(
        camera_index=camera_index,
        capture_interval_sec=capture_interval,
        inactivity_timeout_sec=inactivity_timeout,
        daily_photo_limit=daily_photo_limit,
        retention_days=retention_days,
        record_window_title=record_window_title,
        notify_on_event_start=notify_on_event_start,
        autostart=autostart,
        toggle_hotkey=toggle_hotkey,
        photos_dir=photos_dir,
    )


class ConfigStore:
    """讀寫 <root_dir>/config.json；損毀或缺失時使用預設值。"""

    def __init__(
        self,
        root_dir: str | Path | None = None,
        *,
        environ: Mapping[str, str] | None = None,
    ) -> None:
        self._environ = os.environ if environ is None else environ
        self.root_dir = (
            Path(root_dir) if root_dir is not None else app_data_root(self._environ)
        )
        self.default_photos_dir = self.root_dir / "Photos"

    @property
    def config_path(self) -> Path:
        return self.root_dir / CONFIG_FILENAME

    def defaults(self) -> AppConfig:
        return AppConfig(photos_dir=str(self.default_photos_dir))

    def _sanitize(self, raw: Mapping[str, Any] | None) -> AppConfig:
        return sanitize_config(
            raw,
            default_photos_dir=self.default_photos_dir,
            root_dir=self.root_dir,
        )

    def load(self) -> AppConfig:
        """讀取設定；檔案不存在、損毀或非物件時回傳預設值。"""
        path = self.config_path
        if not path.exists():
            return self.defaults()
        try:
            with open(path, "r", encoding="utf-8-sig") as handle:
                raw = json.load(handle)
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("無法讀取設定檔，改用預設值：%s", exc)
            return self.defaults()
        if not isinstance(raw, Mapping):
            logger.warning("設定檔格式不是 JSON 物件，改用預設值")
            return self.defaults()
        return self._sanitize(raw)

    def save(self, config: AppConfig) -> AppConfig:
        """驗證後以暫存檔加 os.replace 原子寫入 UTF-8 JSON。"""
        clean = self._sanitize(config.to_dict())
        self.root_dir.mkdir(parents=True, exist_ok=True)
        text = json.dumps(clean.to_dict(), ensure_ascii=False, indent=2) + "\n"
        tmp_path = self.config_path.with_name(f"{CONFIG_FILENAME}.tmp")
        try:
            with open(tmp_path, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, self.config_path)
        except OSError:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise
        return clean

    def load_or_create(self) -> AppConfig:
        """第一次啟動時建立預設 config.json，否則讀取現有設定。"""
        if self.config_path.is_file():
            return self.load()
        return self.save(self.defaults())


def _is_same_or_within(candidate: Path, parent: Path) -> bool:
    try:
        candidate_path = candidate.resolve(strict=False)
        parent_path = parent.resolve(strict=False)
    except OSError:
        candidate_path = Path(os.path.abspath(str(candidate)))
        parent_path = Path(os.path.abspath(str(parent)))
    candidate_text = os.path.normcase(str(candidate_path))
    parent_text = os.path.normcase(str(parent_path))
    if candidate_text == parent_text:
        return True
    try:
        return os.path.commonpath([candidate_text, parent_text]) == parent_text
    except ValueError:
        # Windows 不同磁碟機沒有共同路徑。
        return False


def photos_dir_warning_reasons(
    photos_dir: str | Path,
    environ: Mapping[str, str] | None = None,
) -> list[str]:
    """回傳照片資料夾位於同步或常用文件位置時應顯示的警告。

    設定頁在變更路徑時、程式啟動時都應呼叫這個函式；OneDrive 僅在
    %OneDrive% 有值時檢查。
    """
    env = os.environ if environ is None else environ
    candidate = Path(os.path.expandvars(os.path.expanduser(str(photos_dir))))
    reasons: list[str] = []

    onedrive = env.get("OneDrive")
    if onedrive and _is_same_or_within(candidate, Path(onedrive)):
        reasons.append(
            "照片資料夾位於 OneDrive 同步資料夾之下，照片可能會被同步上傳。"
        )

    home = env.get("USERPROFILE")
    if not home:
        home = env.get("HOME")
    if home:
        for folder_name, display_name in (
            ("Documents", "文件"),
            ("Pictures", "圖片"),
            ("Desktop", "桌面"),
        ):
            target = Path(home) / folder_name
            if _is_same_or_within(candidate, target):
                reasons.append(
                    f"照片資料夾位於{display_name}資料夾之下，可能被系統備份或同步。"
                )
    return reasons
