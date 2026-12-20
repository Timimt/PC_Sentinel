from __future__ import annotations

from dataclasses import FrozenInstanceError
import os

import pytest

import foreground
from foreground import (
    EVENT_SYSTEM_FOREGROUND,
    ForegroundChange,
    ForegroundWatcher,
    extract_process_name,
    get_process_name,
    read_foreground_change,
)


def test_extract_process_name_keeps_only_basename():
    assert (
        extract_process_name(
            r"C:\Program Files\Google\Chrome\Application\chrome.exe"
        )
        == "chrome.exe"
    )
    assert extract_process_name("C:/Users/Example/AppData/Local/app.exe") == "app.exe"
    assert extract_process_name(r"C:\使用者\測試\記事本.exe") == "記事本.exe"
    assert extract_process_name("notepad.exe") == "notepad.exe"


def test_get_process_name_for_current_process():
    name = get_process_name(os.getpid())
    assert name is not None
    assert name.lower().endswith(".exe")
    assert "python" in name.lower()
    assert get_process_name(0) is None
    assert get_process_name(-1) is None


def test_read_foreground_change_for_invalid_window_returns_safe_defaults():
    change = read_foreground_change(0)
    assert isinstance(change, ForegroundChange)
    assert change.hwnd == 0
    assert change.process_name is None
    assert change.window_title == ""


def test_watcher_callback_filters_events_and_catches_errors(monkeypatch):
    received: list[ForegroundChange] = []
    errors: list[str] = []
    change = ForegroundChange(
        hwnd=1234,
        process_name="chrome.exe",
        window_title="Example",
    )
    monkeypatch.setattr(
        foreground,
        "read_foreground_change",
        lambda hwnd: change,
    )
    watcher = ForegroundWatcher(received.append, errors.append)

    # 其他 WinEvent 不處理。
    watcher._win_event_proc(0, 0x0001, 4321, 0, 0, 0, 0)
    # 沒有視窗 handle 也不處理。
    watcher._win_event_proc(0, EVENT_SYSTEM_FOREGROUND, 0, 0, 0, 0, 0)
    watcher._win_event_proc(0, EVENT_SYSTEM_FOREGROUND, 1234, 0, 0, 0, 0)
    assert received == [change]
    assert errors == []

    def boom(hwnd):
        raise RuntimeError("查詢失敗")

    monkeypatch.setattr(foreground, "read_foreground_change", boom)
    # 例外不可以穿出 ctypes 回呼，應交給錯誤回呼。
    watcher._win_event_proc(0, EVENT_SYSTEM_FOREGROUND, 1234, 0, 0, 0, 0)
    assert received == [change]
    assert len(errors) == 1
    assert "前景視窗事件處理錯誤" in errors[0]
    assert "查詢失敗" in errors[0]


def test_foreground_change_is_immutable_value():
    change = ForegroundChange(hwnd=1, process_name="a.exe", window_title="T")
    assert change.hwnd == 1
    with pytest.raises(FrozenInstanceError):
        change.hwnd = 2  # type: ignore[misc]
