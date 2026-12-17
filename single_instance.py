"""單一實例：Win32 named mutex 與喚醒既有控制面板的訊息。"""

from __future__ import annotations

import ctypes
import logging
import time
from ctypes import wintypes

from power_session import PowerSessionWindow, show_panel_message_id
from raw_input import kernel32, user32

logger = logging.getLogger("pc_sentinel.single_instance")

DEFAULT_MUTEX_NAME = "Local\\PC_Sentinel_SingleInstance"
ERROR_ALREADY_EXISTS = 183

kernel32.CreateMutexW.argtypes = [
    ctypes.c_void_p,
    wintypes.BOOL,
    wintypes.LPCWSTR,
]
kernel32.CreateMutexW.restype = wintypes.HANDLE
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL

user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.FindWindowW.restype = wintypes.HWND


class SingleInstanceGuard:
    """持有期間內，同一個 Windows session 只能有一個 PC Sentinel。"""

    def __init__(self, name: str = DEFAULT_MUTEX_NAME) -> None:
        self.name = name
        self._handle: int | None = None

    @property
    def acquired(self) -> bool:
        return self._handle is not None

    def acquire(self) -> bool:
        if self._handle is not None:
            return True
        handle = kernel32.CreateMutexW(None, False, self.name)
        if not handle:
            error_code = ctypes.get_last_error()
            raise OSError(
                f"CreateMutexW 失敗（錯誤碼 {error_code}）"
            )
        if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
            kernel32.CloseHandle(handle)
            logger.info("已有 PC Sentinel 實例正在執行")
            return False
        self._handle = int(handle)
        return True

    def close(self) -> None:
        handle = self._handle
        if handle is not None:
            self._handle = None
            kernel32.CloseHandle(handle)


def request_existing_instance(
    *,
    retries: int = 20,
    delay_seconds: float = 0.05,
) -> bool:
    """請第一個實例顯示控制面板；找不到或送出失敗就回 False。"""
    message = show_panel_message_id()
    if not message:
        return False
    for attempt in range(max(1, retries)):
        hwnd = user32.FindWindowW(PowerSessionWindow.CLASS_NAME, None)
        if hwnd and user32.PostMessageW(hwnd, message, 0, 0):
            return True
        if attempt + 1 < retries:
            time.sleep(delay_seconds)
    return False
