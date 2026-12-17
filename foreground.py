"""前景視窗監聽（ctypes 的 SetWinEventHook）。

每次前景視窗改變時取得視窗標題與程序執行檔名稱（只留檔名）。
SetWinEventHook 必須在具有訊息迴圈的執行緒呼叫，回呼才會送達；
回呼會在該執行緒同步執行，正式架構只應把結果放進 queue.Queue。
"""

from __future__ import annotations

import ctypes
import logging
import ntpath
from ctypes import wintypes
from dataclasses import dataclass
from typing import Callable

logger = logging.getLogger(__name__)

EVENT_SYSTEM_FOREGROUND = 0x0003
WINEVENT_OUTOFCONTEXT = 0x0000
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


@dataclass(frozen=True, slots=True)
class ForegroundChange:
    """一次前景視窗改變；hwnd 供事件引擎做 1 秒內去重。"""

    hwnd: int
    process_name: str | None
    window_title: str | None


_WINEVENTPROC = ctypes.WINFUNCTYPE(
    None,
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.HWND,
    wintypes.LONG,
    wintypes.LONG,
    wintypes.DWORD,
    wintypes.DWORD,
)


user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

user32.SetWinEventHook.argtypes = [
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.HMODULE,
    _WINEVENTPROC,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
]
user32.SetWinEventHook.restype = wintypes.HANDLE
user32.UnhookWinEvent.argtypes = [wintypes.HANDLE]
user32.UnhookWinEvent.restype = wintypes.BOOL

user32.GetWindowThreadProcessId.argtypes = [
    wintypes.HWND,
    ctypes.POINTER(wintypes.DWORD),
]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextLengthW.restype = ctypes.c_int
user32.GetWindowTextW.argtypes = [
    wintypes.HWND,
    wintypes.LPWSTR,
    ctypes.c_int,
]
user32.GetWindowTextW.restype = ctypes.c_int
user32.GetForegroundWindow.argtypes = []
user32.GetForegroundWindow.restype = wintypes.HWND

kernel32.OpenProcess.argtypes = [
    wintypes.DWORD,
    wintypes.BOOL,
    wintypes.DWORD,
]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.LPWSTR,
    ctypes.POINTER(wintypes.DWORD),
]
kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL


def extract_process_name(image_path: str) -> str:
    """只保留執行檔檔名，例如 C:\\...\\chrome.exe -> chrome.exe。"""
    return ntpath.basename(image_path)


def get_window_process_id(hwnd: int) -> int | None:
    process_id = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(
        wintypes.HWND(hwnd),
        ctypes.byref(process_id),
    )
    if process_id.value == 0:
        return None
    return int(process_id.value)


def get_process_name(process_id: int) -> str | None:
    """以 OpenProcess 與 QueryFullProcessImageNameW 取得程序檔名。"""
    if process_id <= 0:
        return None
    handle = kernel32.OpenProcess(
        PROCESS_QUERY_LIMITED_INFORMATION,
        False,
        process_id,
    )
    if not handle:
        return None
    try:
        # 支援長路徑與 Unicode；不查詢其他權限。
        size = wintypes.DWORD(32768)
        buffer = ctypes.create_unicode_buffer(size.value)
        ok = kernel32.QueryFullProcessImageNameW(
            handle,
            0,
            buffer,
            ctypes.byref(size),
        )
        if not ok:
            return None
        return extract_process_name(buffer.value) or None
    finally:
        kernel32.CloseHandle(handle)


def get_window_title(hwnd: int) -> str:
    """以 GetWindowTextW 取得視窗標題；空標題回傳空字串。"""
    length = user32.GetWindowTextLengthW(wintypes.HWND(hwnd))
    if length <= 0:
        return ""
    buffer = ctypes.create_unicode_buffer(length + 1)
    copied = user32.GetWindowTextW(
        wintypes.HWND(hwnd),
        buffer,
        length + 1,
    )
    if copied <= 0:
        return ""
    return buffer.value


def read_foreground_change(hwnd: int) -> ForegroundChange:
    """取得指定前景視窗的程序檔名與標題。"""
    process_id = get_window_process_id(hwnd)
    process_name = get_process_name(process_id) if process_id is not None else None
    return ForegroundChange(
        hwnd=int(hwnd),
        process_name=process_name,
        window_title=get_window_title(hwnd),
    )


def current_foreground_change() -> ForegroundChange | None:
    """讀取目前前景視窗；供事件開始時記錄一次快照，沒有前景視窗回 None。"""
    hwnd = int(user32.GetForegroundWindow() or 0)
    if hwnd <= 0:
        return None
    return read_foreground_change(hwnd)


class ForegroundWatcher:
    """以 SetWinEventHook(EVENT_SYSTEM_FOREGROUND, WINEVENT_OUTOFCONTEXT) 監聽。

    必須在具有訊息迴圈的執行緒呼叫 start()；回呼在該執行緒同步執行。
    """

    def __init__(
        self,
        on_change: Callable[[ForegroundChange], None],
        on_error: Callable[[str], None] | None = None,
    ) -> None:
        self._on_change = on_change
        self._on_error = on_error
        self._hook: int | None = None
        # 必須保留 callback 參照，直到 UnhookWinEvent 為止。
        self._callback = _WINEVENTPROC(self._win_event_proc)

    @property
    def is_started(self) -> bool:
        return self._hook is not None

    def start(self) -> None:
        if self._hook is not None:
            return
        hook = user32.SetWinEventHook(
            EVENT_SYSTEM_FOREGROUND,
            EVENT_SYSTEM_FOREGROUND,
            None,
            self._callback,
            0,
            0,
            WINEVENT_OUTOFCONTEXT,
        )
        if not hook:
            error_code = ctypes.get_last_error()
            raise OSError(f"SetWinEventHook 失敗（錯誤碼 {error_code}）")
        self._hook = int(hook)

    def stop(self) -> None:
        if self._hook is None:
            return
        hook = self._hook
        self._hook = None
        user32.UnhookWinEvent(hook)

    def _report_error(self, message: str) -> None:
        if self._on_error is not None:
            try:
                self._on_error(message)
                return
            except Exception:
                logger.exception("前景視窗錯誤回呼失敗")
        logger.error("%s", message)

    def _win_event_proc(
        self,
        hook: int,
        event: int,
        hwnd: int | None,
        id_object: int,
        id_child: int,
        event_thread: int,
        event_time: int,
    ) -> None:
        if event != EVENT_SYSTEM_FOREGROUND or not hwnd:
            return
        try:
            change = read_foreground_change(int(hwnd))
            self._on_change(change)
        except Exception as exc:
            # 不可以讓例外穿出 ctypes 回呼。
            self._report_error(
                f"前景視窗事件處理錯誤：{type(exc).__name__}: {exc}"
            )
