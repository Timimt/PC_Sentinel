"""Raw Input 與隱藏的 message-only 視窗（僅使用 ctypes）。

這個模組只回報「有效的輸入種類」：滑鼠移動、滑鼠點擊、滑鼠滾輪、鍵盤按下。
不儲存、也不回報按鍵值、掃描碼、滑鼠座標或按鈕明細。

使用方式：
    1. 在即將執行訊息迴圈的執行緒呼叫 ``RawInputWindow.create()``。
    2. 呼叫 ``run_message_loop()``。
    3. 結束時呼叫 ``destroy()``；其他執行緒可呼叫 ``request_close()``
       非同步要求關閉。
"""

from __future__ import annotations

import ctypes
import logging
from ctypes import wintypes
from dataclasses import dataclass
from enum import StrEnum
from typing import Callable

from hotkey import Hotkey, parse_hotkey

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Win32 常數
# ---------------------------------------------------------------------------

HWND_MESSAGE = -3

WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_INPUT = 0x00FF

RID_INPUT = 0x10000003
RIDEV_REMOVE = 0x00000001
RIDEV_INPUTSINK = 0x00000100
RIDI_DEVICENAME = 0x20000007

HID_USAGE_PAGE_GENERIC = 0x01
HID_USAGE_GENERIC_MOUSE = 0x02
HID_USAGE_GENERIC_KEYBOARD = 0x06

RIM_TYPEMOUSE = 0
RIM_TYPEKEYBOARD = 1
RIM_TYPEHID = 2

RI_KEY_BREAK = 0x01

MOUSE_MOVE_ABSOLUTE = 0x01

RI_MOUSE_LEFT_BUTTON_DOWN = 0x0001
RI_MOUSE_LEFT_BUTTON_UP = 0x0002
RI_MOUSE_RIGHT_BUTTON_DOWN = 0x0004
RI_MOUSE_RIGHT_BUTTON_UP = 0x0008
RI_MOUSE_MIDDLE_BUTTON_DOWN = 0x0010
RI_MOUSE_MIDDLE_BUTTON_UP = 0x0020
RI_MOUSE_BUTTON_4_DOWN = 0x0040
RI_MOUSE_BUTTON_4_UP = 0x0080
RI_MOUSE_BUTTON_5_DOWN = 0x0100
RI_MOUSE_BUTTON_5_UP = 0x0200
RI_MOUSE_WHEEL = 0x0400
RI_MOUSE_HWHEEL = 0x0800

# 「任何按鈕按下」旗標；只判斷是否按下，不記錄是哪一顆按鈕。
MOUSE_BUTTON_DOWN_FLAGS = (
    RI_MOUSE_LEFT_BUTTON_DOWN
    | RI_MOUSE_RIGHT_BUTTON_DOWN
    | RI_MOUSE_MIDDLE_BUTTON_DOWN
    | RI_MOUSE_BUTTON_4_DOWN
    | RI_MOUSE_BUTTON_5_DOWN
)

ERROR_CLASS_ALREADY_EXISTS = 1410
ERROR_INSUFFICIENT_BUFFER = 122
RAW_INPUT_ERROR = 0xFFFFFFFF


# ---------------------------------------------------------------------------
# Win32 結構（依 Windows x64 官方宣告排列）
# ---------------------------------------------------------------------------


class RAWINPUTDEVICE(ctypes.Structure):
    _fields_ = [
        ("usUsagePage", wintypes.WORD),
        ("usUsage", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("hwndTarget", wintypes.HWND),
    ]


class RAWINPUTDEVICELIST(ctypes.Structure):
    _fields_ = [
        ("hDevice", wintypes.HANDLE),
        ("dwType", wintypes.DWORD),
    ]


class RAWINPUTHEADER(ctypes.Structure):
    _fields_ = [
        ("dwType", wintypes.DWORD),
        ("dwSize", wintypes.DWORD),
        ("hDevice", wintypes.HANDLE),
        ("wParam", wintypes.WPARAM),
    ]


class _RawMouseButtons(ctypes.Structure):
    _fields_ = [
        ("usButtonFlags", wintypes.WORD),
        ("usButtonData", wintypes.WORD),
    ]


class _RawMouseButtonUnion(ctypes.Union):
    _fields_ = [
        ("ulButtons", wintypes.ULONG),
        ("buttons", _RawMouseButtons),
    ]


class RAWMOUSE(ctypes.Structure):
    _anonymous_ = ("button_union",)
    _fields_ = [
        ("usFlags", wintypes.WORD),
        ("button_union", _RawMouseButtonUnion),
        ("ulRawButtons", wintypes.ULONG),
        ("lLastX", wintypes.LONG),
        ("lLastY", wintypes.LONG),
        ("ulExtraInformation", wintypes.ULONG),
    ]


class RAWKEYBOARD(ctypes.Structure):
    _fields_ = [
        # MakeCode 與 VKey 只用來維持 RAWKEYBOARD 的記憶體排列；
        # 這個模組不讀取、不儲存、不記錄這兩個欄位。
        ("MakeCode", wintypes.WORD),
        ("Flags", wintypes.WORD),
        ("Reserved", wintypes.WORD),
        ("VKey", wintypes.WORD),
        ("Message", wintypes.UINT),
        ("ExtraInformation", wintypes.ULONG),
    ]


class _RawInputData(ctypes.Union):
    _fields_ = [
        ("mouse", RAWMOUSE),
        ("keyboard", RAWKEYBOARD),
    ]


class RAWINPUT(ctypes.Structure):
    _anonymous_ = ("data",)
    _fields_ = [
        ("header", RAWINPUTHEADER),
        ("data", _RawInputData),
    ]


class WNDCLASSW(ctypes.Structure):
    pass  # 下面設定回呼型別後再填入 _fields_


_WNDPROC = ctypes.WINFUNCTYPE(
    ctypes.c_ssize_t,
    wintypes.HWND,
    wintypes.UINT,
    wintypes.WPARAM,
    wintypes.LPARAM,
)

WNDCLASSW._fields_ = [
    ("style", wintypes.UINT),
    ("lpfnWndProc", _WNDPROC),
    ("cbClsExtra", ctypes.c_int),
    ("cbWndExtra", ctypes.c_int),
    ("hInstance", wintypes.HINSTANCE),
    ("hIcon", wintypes.HICON),
    ("hCursor", wintypes.HCURSOR),
    ("hbrBackground", wintypes.HBRUSH),
    ("lpszMenuName", wintypes.LPCWSTR),
    ("lpszClassName", wintypes.LPCWSTR),
]


# ---------------------------------------------------------------------------
# Win32 API 宣告
# ---------------------------------------------------------------------------

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

user32.DefWindowProcW.argtypes = [
    wintypes.HWND,
    wintypes.UINT,
    wintypes.WPARAM,
    wintypes.LPARAM,
]
user32.DefWindowProcW.restype = ctypes.c_ssize_t

user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
user32.RegisterClassW.restype = wintypes.ATOM
user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
user32.UnregisterClassW.restype = wintypes.BOOL

user32.CreateWindowExW.argtypes = [
    wintypes.DWORD,
    wintypes.LPCWSTR,
    wintypes.LPCWSTR,
    wintypes.DWORD,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    wintypes.HWND,
    wintypes.HMENU,
    wintypes.HINSTANCE,
    ctypes.c_void_p,
]
user32.CreateWindowExW.restype = wintypes.HWND
user32.DestroyWindow.argtypes = [wintypes.HWND]
user32.DestroyWindow.restype = wintypes.BOOL
user32.PostMessageW.argtypes = [
    wintypes.HWND,
    wintypes.UINT,
    wintypes.WPARAM,
    wintypes.LPARAM,
]
user32.PostMessageW.restype = wintypes.BOOL
user32.PostQuitMessage.argtypes = [ctypes.c_int]
user32.PostQuitMessage.restype = None
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short

user32.GetMessageW.argtypes = [
    ctypes.POINTER(wintypes.MSG),
    wintypes.HWND,
    wintypes.UINT,
    wintypes.UINT,
]
user32.GetMessageW.restype = wintypes.BOOL
user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.TranslateMessage.restype = wintypes.BOOL
user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.DispatchMessageW.restype = ctypes.c_ssize_t

user32.RegisterRawInputDevices.argtypes = [
    ctypes.POINTER(RAWINPUTDEVICE),
    wintypes.UINT,
    wintypes.UINT,
]
user32.RegisterRawInputDevices.restype = wintypes.BOOL
user32.GetRegisteredRawInputDevices.argtypes = [
    ctypes.POINTER(RAWINPUTDEVICE),
    ctypes.POINTER(wintypes.UINT),
    wintypes.UINT,
]
user32.GetRegisteredRawInputDevices.restype = wintypes.UINT
user32.GetRawInputData.argtypes = [
    wintypes.HANDLE,
    wintypes.UINT,
    ctypes.c_void_p,
    ctypes.POINTER(wintypes.UINT),
    wintypes.UINT,
]
user32.GetRawInputData.restype = wintypes.UINT
user32.GetRawInputDeviceList.argtypes = [
    ctypes.POINTER(RAWINPUTDEVICELIST),
    ctypes.POINTER(wintypes.UINT),
    wintypes.UINT,
]
user32.GetRawInputDeviceList.restype = wintypes.UINT
user32.GetRawInputDeviceInfoW.argtypes = [
    wintypes.HANDLE,
    wintypes.UINT,
    ctypes.c_void_p,
    ctypes.POINTER(wintypes.UINT),
]
user32.GetRawInputDeviceInfoW.restype = wintypes.UINT

kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
kernel32.GetModuleHandleW.restype = wintypes.HMODULE


# ---------------------------------------------------------------------------
# 純解析邏輯（可在單元測試中以假資料驗證）
# ---------------------------------------------------------------------------


class RawInputKind(StrEnum):
    KEY_DOWN = "key_down"
    MOUSE_CLICK = "mouse_click"
    MOUSE_MOVE = "mouse_move"
    MOUSE_WHEEL = "mouse_wheel"


@dataclass(frozen=True, slots=True)
class RawInputEvent:
    """輸入種類與裝置路徑；不包含按鍵、座標、按鈕或滾輪方向。

    device_path 只用來比對這個裝置是否在開啟哨兵前就已存在。
    """

    kind: RawInputKind
    device_path: str | None = None


def classify_mouse_input(
    us_flags: int,
    button_flags: int,
    last_x: int,
    last_y: int,
) -> list[RawInputKind]:
    """依規格 4.2 判斷 RAWMOUSE 是否為有效輸入。"""
    kinds: list[RawInputKind] = []
    if (us_flags & MOUSE_MOVE_ABSOLUTE) or last_x != 0 or last_y != 0:
        kinds.append(RawInputKind.MOUSE_MOVE)
    if button_flags & MOUSE_BUTTON_DOWN_FLAGS:
        kinds.append(RawInputKind.MOUSE_CLICK)
    if button_flags & RI_MOUSE_WHEEL:
        kinds.append(RawInputKind.MOUSE_WHEEL)
    return kinds


def parse_raw_input(
    data: bytes | bytearray | memoryview,
    *,
    suppress_key: Callable[[int, bool], bool] | None = None,
    resolve_device: Callable[[int], str | None] | None = None,
) -> list[RawInputEvent]:
    """解析 GetRawInputData 取得的 RAWINPUT 位元組。

    鍵盤一般只讀 Flags 的 RI_KEY_BREAK 位元；只有在呼叫端提供
    ``suppress_key`` 過濾器（用於排除已註冊的全域快捷鍵）時，才會把 VKey
    短暫交給過濾器比較，不儲存也不回傳。MakeCode 從未被存取。
    """
    raw = bytes(data)
    header_size = ctypes.sizeof(RAWINPUTHEADER)
    if len(raw) < header_size:
        return []
    header = RAWINPUTHEADER.from_buffer_copy(raw)
    device_handle = int(header.hDevice or 0)
    device_path: str | None = None
    if resolve_device is not None and device_handle:
        try:
            device_path = resolve_device(device_handle) or None
        except Exception:
            device_path = None

    if header.dwType == RIM_TYPEMOUSE:
        if len(raw) < header_size + ctypes.sizeof(RAWMOUSE):
            return []
        mouse = RAWMOUSE.from_buffer_copy(raw, header_size)
        kinds = classify_mouse_input(
            int(mouse.usFlags),
            int(mouse.button_union.buttons.usButtonFlags),
            int(mouse.lLastX),
            int(mouse.lLastY),
        )
        return [RawInputEvent(kind, device_path) for kind in kinds]

    if header.dwType == RIM_TYPEKEYBOARD:
        if len(raw) < header_size + ctypes.sizeof(RAWKEYBOARD):
            return []
        keyboard = RAWKEYBOARD.from_buffer_copy(raw, header_size)
        flags = int(keyboard.Flags)
        is_break = bool(flags & RI_KEY_BREAK)
        if suppress_key is not None and suppress_key(int(keyboard.VKey), is_break):
            return []
        if is_break:
            return []
        return [RawInputEvent(RawInputKind.KEY_DOWN, device_path)]

    # RIM_TYPEHID 或其他裝置不在規格範圍內。
    return []


_MODIFIER_VKS = {
    "Ctrl": (0x11, 0xA2, 0xA3),
    "Alt": (0x12, 0xA4, 0xA5),
    "Shift": (0x10, 0xA0, 0xA1),
    "Win": (0x5B, 0x5C),
}
def _is_key_down(vk: int) -> bool:
    return bool(int(user32.GetAsyncKeyState(vk)) & 0x8000)


class RawHotkeyFilter:
    """只排除已註冊全域快捷鍵本身的按鍵，不保存任何按鍵內容。

    * 快捷鍵需要修飾鍵時，該修飾鍵的按下事件會被忽略（避免 Ctrl 單獨就先
      觸發事件）。
    * 主鍵只有在目前按下的修飾鍵組合與快捷鍵完全相同時才忽略；單獨按 D
      或其他組合仍算有效操作。
    * 修飾鍵狀態只用 GetAsyncKeyState 短暫查詢，不用來記錄或輸出。
    """

    def __init__(
        self,
        hotkey: Hotkey,
        *,
        is_down: Callable[[int], bool] | None = None,
    ) -> None:
        self.hotkey = hotkey
        self._is_down = is_down or _is_key_down
        self._required_modifier_vks = frozenset(
            vk
            for name in hotkey.modifiers
            for vk in _MODIFIER_VKS[name]
        )

    def _pressed_modifiers(self) -> set[str]:
        pressed: set[str] = set()
        for name, vks in _MODIFIER_VKS.items():
            if any(self._is_down(vk) for vk in vks):
                pressed.add(name)
        return pressed

    def should_suppress(self, vkey: int, is_break: bool) -> bool:
        if is_break:
            return False
        if vkey in self._required_modifier_vks:
            return True
        if vkey != self.hotkey.vk:
            return False
        return self._pressed_modifiers() == set(self.hotkey.modifiers)


def get_registered_raw_input_devices() -> list[tuple[int, int, int, int]]:
    """回傳目前處理程序的 Raw Input 註冊（僅供診斷）。

    每筆為 (usage_page, usage, flags, hwnd_target)，可用來確認同處理程序
    是否有其他視窗覆蓋了我們的註冊。
    """
    count = wintypes.UINT(0)
    result = user32.GetRegisteredRawInputDevices(
        None,
        ctypes.byref(count),
        ctypes.sizeof(RAWINPUTDEVICE),
    )
    if result == RAW_INPUT_ERROR and count.value == 0:
        error_code = ctypes.get_last_error()
        if error_code != ERROR_INSUFFICIENT_BUFFER:
            raise OSError(
                f"GetRegisteredRawInputDevices 失敗（錯誤碼 {error_code}）"
            )
    if count.value == 0:
        return []

    devices = (RAWINPUTDEVICE * count.value)()
    capacity = wintypes.UINT(count.value)
    written = user32.GetRegisteredRawInputDevices(
        devices,
        ctypes.byref(capacity),
        ctypes.sizeof(RAWINPUTDEVICE),
    )
    if written == RAW_INPUT_ERROR:
        error_code = ctypes.get_last_error()
        raise OSError(
            f"GetRegisteredRawInputDevices 讀取失敗（錯誤碼 {error_code}）"
        )
    return [
        (
            int(device.usUsagePage),
            int(device.usUsage),
            int(device.dwFlags),
            int(device.hwndTarget or 0),
        )
        for device in devices[:written]
    ]


def get_raw_input_device_path(device_handle: int) -> str | None:
    """回傳 Raw Input 裝置的裝置路徑；只用於比對裝置身分。"""
    if not device_handle:
        return None
    size = wintypes.UINT(0)
    user32.GetRawInputDeviceInfoW(
        wintypes.HANDLE(device_handle),
        RIDI_DEVICENAME,
        None,
        ctypes.byref(size),
    )
    if size.value == 0:
        return None
    buffer = ctypes.create_unicode_buffer(size.value)
    written = wintypes.UINT(len(buffer))
    result = user32.GetRawInputDeviceInfoW(
        wintypes.HANDLE(device_handle),
        RIDI_DEVICENAME,
        ctypes.cast(buffer, ctypes.c_void_p),
        ctypes.byref(written),
    )
    if result == RAW_INPUT_ERROR:
        return None
    return buffer.value or None


def list_raw_input_device_paths() -> frozenset[str]:
    """目前存在的鍵盤／滑鼠 Raw Input 裝置路徑，用於開啟哨兵時的基準。"""
    count = wintypes.UINT(0)
    result = user32.GetRawInputDeviceList(
        None,
        ctypes.byref(count),
        ctypes.sizeof(RAWINPUTDEVICELIST),
    )
    if result == RAW_INPUT_ERROR:
        raise OSError(
            f"GetRawInputDeviceList 查詢數量失敗（錯誤碼 {ctypes.get_last_error()}）"
        )
    if count.value == 0:
        return frozenset()

    devices = (RAWINPUTDEVICELIST * count.value)()
    capacity = wintypes.UINT(count.value)
    written = user32.GetRawInputDeviceList(
        devices,
        ctypes.byref(capacity),
        ctypes.sizeof(RAWINPUTDEVICELIST),
    )
    if written == RAW_INPUT_ERROR:
        raise OSError(
            f"GetRawInputDeviceList 讀取失敗（錯誤碼 {ctypes.get_last_error()}）"
        )
    paths: set[str] = set()
    for device in devices[: min(int(written), int(count.value))]:
        if int(device.dwType) not in (RIM_TYPEMOUSE, RIM_TYPEKEYBOARD):
            continue
        path = get_raw_input_device_path(int(device.hDevice or 0))
        if path:
            paths.add(path)
    return frozenset(paths)


# ---------------------------------------------------------------------------
# 隱藏視窗與訊息迴圈
# ---------------------------------------------------------------------------


class RawInputWindow:
    """建立 message-only 視窗並接收 WM_INPUT。

    create()、destroy() 必須在進行訊息迴圈的執行緒呼叫；request_close()
    可從其他執行緒呼叫。回呼會在視窗所屬執行緒同步執行，應保持簡短
    （正式架構只把事件放進 queue.Queue）。
    """

    CLASS_NAME = "PCSentinelRawInputMessageWindow"

    def __init__(
        self,
        on_input: Callable[[RawInputEvent], None],
        on_error: Callable[[str], None] | None = None,
        *,
        parent_hwnd: int = HWND_MESSAGE,
    ) -> None:
        self._on_input = on_input
        self._on_error = on_error
        self._parent_hwnd = parent_hwnd
        self._hwnd: int | None = None
        self._hinstance: int | None = None
        self._class_registered = False
        self._devices_registered = False
        self._wndproc = _WNDPROC(self._window_proc)
        # 不含內容的診斷計數（供 Phase 3 探測程式與後續診斷使用）。
        self._hotkey_filter: RawHotkeyFilter | None = None
        self._device_path_cache: dict[int, str | None] = {}
        self.message_counts: dict[int, int] = {}
        self.raw_events_emitted = 0

    @property
    def hwnd(self) -> int | None:
        return self._hwnd

    def set_hotkey_filter(self, hotkey_text: str | None) -> None:
        """必須在視窗所屬執行緒呼叫；設定要忽略的已註冊快捷鍵。"""
        try:
            hotkey = parse_hotkey(hotkey_text)
        except ValueError:
            hotkey = None
        self._hotkey_filter = (
            RawHotkeyFilter(hotkey) if hotkey is not None else None
        )

    def diagnostics(self) -> dict[str, int]:
        """只回傳訊息與事件數量，供啟動診斷確認 WM_INPUT 是否有送達。"""
        return {
            "wm_input_messages": self.message_counts.get(WM_INPUT, 0),
            "raw_events_emitted": self.raw_events_emitted,
        }

    def _resolve_device_path(self, device_handle: int) -> str | None:
        if device_handle in self._device_path_cache:
            return self._device_path_cache[device_handle]
        path = get_raw_input_device_path(device_handle)
        self._device_path_cache[device_handle] = path
        return path

    def _report_error(self, message: str) -> None:
        if self._on_error is not None:
            try:
                self._on_error(message)
                return
            except Exception:
                logger.exception("Raw Input 錯誤回呼失敗")
        logger.error("%s", message)

    def _devices(self, *, register: bool) -> tuple[RAWINPUTDEVICE, ...]:
        devices: list[RAWINPUTDEVICE] = []
        for usage in (HID_USAGE_GENERIC_MOUSE, HID_USAGE_GENERIC_KEYBOARD):
            device = RAWINPUTDEVICE()
            device.usUsagePage = HID_USAGE_PAGE_GENERIC
            device.usUsage = usage
            if register:
                device.dwFlags = RIDEV_INPUTSINK
                device.hwndTarget = self._hwnd
            else:
                device.dwFlags = RIDEV_REMOVE
                device.hwndTarget = None
            devices.append(device)
        return tuple(devices)

    def _register_devices(self) -> None:
        if self._hwnd is None:
            raise RuntimeError("Raw Input 視窗尚未建立")
        devices = (RAWINPUTDEVICE * 2)(*self._devices(register=True))
        ok = user32.RegisterRawInputDevices(
            devices,
            2,
            ctypes.sizeof(RAWINPUTDEVICE),
        )
        if not ok:
            error_code = ctypes.get_last_error()
            raise OSError(
                f"RegisterRawInputDevices 失敗（錯誤碼 {error_code}）"
            )
        self._devices_registered = True

    def _unregister_devices(self) -> None:
        if not self._devices_registered:
            return
        try:
            devices = (RAWINPUTDEVICE * 2)(*self._devices(register=False))
            user32.RegisterRawInputDevices(
                devices,
                2,
                ctypes.sizeof(RAWINPUTDEVICE),
            )
        except Exception as exc:
            self._report_error(f"移除 Raw Input 註冊時發生錯誤：{exc}")
        finally:
            self._devices_registered = False

    def create(self) -> int:
        """建立隱藏視窗並註冊滑鼠、鍵盤的 RIDEV_INPUTSINK。"""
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
                raise OSError(f"RegisterClassW 失敗（錯誤碼 {error_code}）")
        else:
            self._class_registered = True

        hwnd = user32.CreateWindowExW(
            0,
            self.CLASS_NAME,
            "PC Sentinel Raw Input",
            0,
            0,
            0,
            0,
            0,
            wintypes.HWND(self._parent_hwnd),
            None,
            hinstance,
            None,
        )
        if not hwnd:
            error_code = ctypes.get_last_error()
            self._cleanup_class()
            raise OSError(f"CreateWindowExW 失敗（錯誤碼 {error_code}）")
        self._hwnd = int(hwnd)

        try:
            self._register_devices()
        except Exception:
            user32.DestroyWindow(self._hwnd)
            self._hwnd = None
            self._cleanup_class()
            raise
        return self._hwnd

    def request_close(self) -> bool:
        """從其他執行緒非同步送出 WM_CLOSE。"""
        hwnd = self._hwnd
        if hwnd is None:
            return False
        return bool(user32.PostMessageW(hwnd, WM_CLOSE, 0, 0))

    def destroy(self) -> None:
        """移除註冊、銷毀視窗並釋放視窗類別（可重複呼叫）。"""
        self._unregister_devices()
        hwnd = self._hwnd
        if hwnd is not None:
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
            self.message_counts[msg] = self.message_counts.get(msg, 0) + 1
            if msg == WM_INPUT:
                self._handle_wm_input(lparam)
            elif msg == WM_CLOSE:
                user32.DestroyWindow(hwnd)
                return 0
            elif msg == WM_DESTROY:
                self._unregister_devices()
                self._hwnd = None
                user32.PostQuitMessage(0)
                return 0
        except Exception as exc:
            self._report_error(
                f"Raw Input 視窗訊息處理錯誤：{type(exc).__name__}: {exc}"
            )
        return int(user32.DefWindowProcW(hwnd, msg, wparam, lparam))

    def _handle_wm_input(self, lparam: int) -> None:
        if not lparam:
            return
        hraw_input = wintypes.HANDLE(lparam)
        header_size = ctypes.sizeof(RAWINPUTHEADER)
        size = wintypes.UINT(0)
        result = user32.GetRawInputData(
            hraw_input,
            RID_INPUT,
            None,
            ctypes.byref(size),
            header_size,
        )
        if result == RAW_INPUT_ERROR:
            error_code = ctypes.get_last_error()
            self._report_error(
                f"GetRawInputData 查詢大小失敗（錯誤碼 {error_code}）"
            )
            return
        if size.value == 0:
            return

        buffer = ctypes.create_string_buffer(size.value)
        result = user32.GetRawInputData(
            hraw_input,
            RID_INPUT,
            ctypes.cast(buffer, ctypes.c_void_p),
            ctypes.byref(size),
            header_size,
        )
        if result == RAW_INPUT_ERROR:
            error_code = ctypes.get_last_error()
            self._report_error(
                f"GetRawInputData 讀取失敗（錯誤碼 {error_code}）"
            )
            return
        copied = int(result)
        if copied <= 0 or copied > len(buffer):
            self._report_error(
                f"GetRawInputData 回傳不合理的長度：{copied}"
            )
            return

        suppress_key = (
            self._hotkey_filter.should_suppress
            if self._hotkey_filter is not None
            else None
        )
        for event in parse_raw_input(
            buffer.raw[:copied],
            suppress_key=suppress_key,
            resolve_device=self._resolve_device_path,
        ):
            self.raw_events_emitted += 1
            try:
                self._on_input(event)
            except Exception as exc:
                self._report_error(
                    f"Raw Input 回呼失敗：{type(exc).__name__}: {exc}"
                )


def run_message_loop() -> None:
    """在目前執行緒跑 GetMessageW 迴圈，直到收到 WM_QUIT。"""
    message = wintypes.MSG()
    while True:
        result = user32.GetMessageW(ctypes.byref(message), None, 0, 0)
        if result == -1:
            error_code = ctypes.get_last_error()
            raise OSError(f"GetMessageW 失敗（錯誤碼 {error_code}）")
        if result == 0:
            return
        user32.TranslateMessage(ctypes.byref(message))
        user32.DispatchMessageW(ctypes.byref(message))
