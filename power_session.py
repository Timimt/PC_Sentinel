"""電源執行狀態、睡眠／喚醒與 WTS 工作階段鎖定通知（ctypes）。"""

from __future__ import annotations

import ctypes
import logging
from ctypes import wintypes
from typing import Callable

from hotkey import parse_hotkey
from raw_input import WNDCLASSW, _WNDPROC as WNDPROC, kernel32, user32

logger = logging.getLogger(__name__)

# 7.1：ARMED／CAPTURING 防止系統閒置睡眠；不設定 ES_DISPLAY_REQUIRED。
ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001

# 7.2：WM_POWERBROADCAST
WM_POWERBROADCAST = 0x0218
PBT_APMSUSPEND = 0x0004
PBT_APMRESUMEAUTOMATIC = 0x0012

# 7.3：WTS 工作階段變更
WM_WTSSESSION_CHANGE = 0x02B1
WTS_SESSION_LOCK = 0x7
WTS_SESSION_UNLOCK = 0x8
NOTIFY_FOR_THIS_SESSION = 0

WM_CLOSE = 0x0010
WM_DESTROY = 0x0002
WM_HOTKEY = 0x0312
HOTKEY_ID = 0x5043
ERROR_CLASS_ALREADY_EXISTS = 1410

wtsapi32 = ctypes.WinDLL("wtsapi32", use_last_error=True)
wtsapi32.WTSRegisterSessionNotification.argtypes = [
    wintypes.HWND,
    wintypes.DWORD,
]
wtsapi32.WTSRegisterSessionNotification.restype = wintypes.BOOL
wtsapi32.WTSUnRegisterSessionNotification.argtypes = [wintypes.HWND]
wtsapi32.WTSUnRegisterSessionNotification.restype = wintypes.BOOL

kernel32.SetThreadExecutionState.argtypes = [wintypes.DWORD]
kernel32.SetThreadExecutionState.restype = wintypes.DWORD

SHOW_PANEL_MESSAGE_NAME = "PCSentinelShowPanel"
HOTKEY_UPDATE_MESSAGE_NAME = "PCSentinelUpdateHotkey"
user32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
user32.RegisterWindowMessageW.restype = wintypes.UINT
user32.RegisterHotKey.argtypes = [
    wintypes.HWND,
    ctypes.c_int,
    wintypes.UINT,
    wintypes.UINT,
]
user32.RegisterHotKey.restype = wintypes.BOOL
user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
user32.UnregisterHotKey.restype = wintypes.BOOL


class PowerSessionError(RuntimeError):
    """電源或工作階段通知的錯誤。"""


def show_panel_message_id() -> int:
    """同一個字串在 Windows 會得到相同的 registered message ID。"""
    return int(user32.RegisterWindowMessageW(SHOW_PANEL_MESSAGE_NAME))


def hotkey_update_message_id() -> int:
    return int(user32.RegisterWindowMessageW(HOTKEY_UPDATE_MESSAGE_NAME))


def set_thread_execution_state(flags: int) -> int:
    return int(kernel32.SetThreadExecutionState(int(flags)))


def set_keep_awake(enabled: bool) -> int:
    """ARMED／CAPTURING 設 ES_CONTINUOUS | ES_SYSTEM_REQUIRED；否則 ES_CONTINUOUS。"""
    flags = ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if enabled else 0)
    result = set_thread_execution_state(flags)
    if result == 0:
        raise PowerSessionError("SetThreadExecutionState 失敗")
    return result


class PowerSessionWindow:
    """隱藏的 top-level 視窗，接收 WM_POWERBROADCAST 與 WTS 工作階段通知。

    message-only 視窗依 Windows 文件不收廣播訊息，因此電源／工作階段使用
    另一個隱藏的 top-level 視窗；它和 Raw Input 視窗在同一個訊息執行緒。
    """

    CLASS_NAME = "PCSentinelPowerSessionWindow"

    def __init__(
        self,
        *,
        on_suspend: Callable[[], None] | None = None,
        on_resume: Callable[[], None] | None = None,
        on_lock: Callable[[], None] | None = None,
        on_unlock: Callable[[], None] | None = None,
        on_show_panel: Callable[[], None] | None = None,
        on_toggle_hotkey: Callable[[], None] | None = None,
        on_apply_hotkey: Callable[[], None] | None = None,
        on_error: Callable[[str], None] | None = None,
    ) -> None:
        self._on_suspend = on_suspend
        self._on_resume = on_resume
        self._on_lock = on_lock
        self._on_unlock = on_unlock
        self._on_show_panel = on_show_panel
        self._on_toggle_hotkey = on_toggle_hotkey
        self._on_apply_hotkey = on_apply_hotkey
        self._on_error = on_error
        self._show_panel_message = show_panel_message_id()
        self._hotkey_update_message = hotkey_update_message_id()
        self._hotkey_registered = False
        self._hotkey_text = ""
        self._hwnd: int | None = None
        self._hinstance: int | None = None
        self._class_registered = False
        self._session_registered = False
        self._wndproc = WNDPROC(self._window_proc)

    @property
    def hwnd(self) -> int | None:
        return self._hwnd

    def _report_error(self, message: str) -> None:
        if self._on_error is not None:
            try:
                self._on_error(message)
                return
            except Exception:
                logger.exception("電源／工作階段錯誤回呼失敗")
        logger.error("%s", message)

    def _call(self, callback: Callable[[], None] | None) -> None:
        if callback is None:
            return
        try:
            callback()
        except Exception as exc:
            self._report_error(
                f"電源／工作階段回呼失敗：{type(exc).__name__}: {exc}"
            )

    def create(self) -> int:
        if self._hwnd is not None:
            return self._hwnd
        hinstance = kernel32.GetModuleHandleW(None)
        if not hinstance:
            error_code = ctypes.get_last_error()
            raise OSError(f"GetModuleHandleW 失敗（錯誤碼 {error_code}）")
        self._hinstance = int(hinstance)
        window_class = WNDCLASSW()
        window_class.lpfnWndProc = self._wndproc
        window_class.hInstance = hinstance
        window_class.lpszClassName = self.CLASS_NAME
        atom = user32.RegisterClassW(ctypes.byref(window_class))
        if not atom:
            error_code = ctypes.get_last_error()
            if error_code != ERROR_CLASS_ALREADY_EXISTS:
                raise OSError(
                    f"RegisterClassW 失敗（錯誤碼 {error_code}）"
                )
        else:
            self._class_registered = True

        hwnd = user32.CreateWindowExW(
            0,
            self.CLASS_NAME,
            "PC Sentinel Power Session",
            0,
            0,
            0,
            0,
            0,
            None,
            None,
            hinstance,
            None,
        )
        if not hwnd:
            error_code = ctypes.get_last_error()
            self._cleanup_class()
            raise OSError(f"CreateWindowExW 失敗（錯誤碼 {error_code}）")
        self._hwnd = int(hwnd)
        ok = wtsapi32.WTSRegisterSessionNotification(
            wintypes.HWND(self._hwnd),
            NOTIFY_FOR_THIS_SESSION,
        )
        if not ok:
            error_code = ctypes.get_last_error()
            self.destroy()
            raise OSError(
                "WTSRegisterSessionNotification 失敗"
                f"（錯誤碼 {error_code}）"
            )
        self._session_registered = True
        return self._hwnd

    def set_hotkey(self, text: str | None) -> bool:
        """必須在視窗所屬執行緒呼叫；回傳是否成功註冊了快捷鍵。"""
        hwnd = self._hwnd
        if hwnd is None:
            raise PowerSessionError("電源視窗尚未建立")
        self._unregister_hotkey(hwnd)
        parsed = parse_hotkey(text)
        if parsed is None:
            self._hotkey_text = ""
            return False
        modifiers, vk = parsed.win32_parameters()
        ok = user32.RegisterHotKey(
            wintypes.HWND(hwnd),
            HOTKEY_ID,
            modifiers,
            vk,
        )
        if not ok:
            error_code = ctypes.get_last_error()
            raise PowerSessionError(
                "RegisterHotKey 失敗"
                f"（錯誤碼 {error_code}）：{parsed.canonical}"
            )
        self._hotkey_registered = True
        self._hotkey_text = parsed.canonical
        return True

    @property
    def hotkey_text(self) -> str:
        return self._hotkey_text

    def _unregister_hotkey(self, hwnd: int) -> None:
        if self._hotkey_registered:
            self._hotkey_registered = False
            try:
                user32.UnregisterHotKey(wintypes.HWND(hwnd), HOTKEY_ID)
            except Exception:
                pass
        self._hotkey_text = ""

    def request_apply_hotkey(self) -> bool:
        hwnd = self._hwnd
        message = self._hotkey_update_message
        if hwnd is None or not message:
            return False
        return bool(user32.PostMessageW(hwnd, message, 0, 0))

    def request_close(self) -> bool:
        hwnd = self._hwnd
        if hwnd is None:
            return False
        return bool(user32.PostMessageW(hwnd, WM_CLOSE, 0, 0))

    def destroy(self) -> None:
        hwnd = self._hwnd
        if hwnd is not None:
            self._unregister_hotkey(hwnd)
            if self._session_registered:
                self._session_registered = False
                try:
                    wtsapi32.WTSUnRegisterSessionNotification(
                        wintypes.HWND(hwnd)
                    )
                except Exception:
                    pass
            self._hwnd = None
            user32.DestroyWindow(hwnd)
        self._cleanup_class()

    def _cleanup_class(self) -> None:
        if self._class_registered and self._hinstance:
            user32.UnregisterClassW(self.CLASS_NAME, self._hinstance)
            self._class_registered = False

    def _window_proc(
        self,
        hwnd: int,
        msg: int,
        wparam: int,
        lparam: int,
    ) -> int:
        try:
            if msg == WM_POWERBROADCAST:
                if wparam == PBT_APMSUSPEND:
                    self._call(self._on_suspend)
                    return 1
                if wparam == PBT_APMRESUMEAUTOMATIC:
                    self._call(self._on_resume)
                    return 1
            elif msg == WM_WTSSESSION_CHANGE:
                if wparam == WTS_SESSION_LOCK:
                    self._call(self._on_lock)
                    return 0
                if wparam == WTS_SESSION_UNLOCK:
                    self._call(self._on_unlock)
                    return 0
            elif self._show_panel_message and msg == self._show_panel_message:
                self._call(self._on_show_panel)
                return 0
            elif self._hotkey_update_message and msg == self._hotkey_update_message:
                self._call(self._on_apply_hotkey)
                return 0
            elif msg == WM_HOTKEY:
                if int(wparam) == HOTKEY_ID and self._hotkey_registered:
                    self._call(self._on_toggle_hotkey)
                    return 0
            elif msg == WM_CLOSE:
                user32.DestroyWindow(hwnd)
                return 0
            elif msg == WM_DESTROY:
                self._unregister_hotkey(hwnd)
                self._hwnd = None
                user32.PostQuitMessage(0)
                return 0
        except Exception as exc:
            self._report_error(
                f"電源／工作階段視窗處理錯誤：{type(exc).__name__}: {exc}"
            )
        return int(user32.DefWindowProcW(hwnd, msg, wparam, lparam))
