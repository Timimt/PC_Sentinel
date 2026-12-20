"""PnP 裝置的出現／移除監聽（SetupAPI，唯讀）。

只用來記錄裝置插入、拔除的時間；不嘗試停用或封鎖任何裝置。
"""

from __future__ import annotations

import ctypes
import logging
from ctypes import wintypes

logger = logging.getLogger("pc_sentinel.device_watch")

EXTERNAL_DEVICE_INPUT_KIND = "external_device_input"
EXTERNAL_DEVICE_ATTACHED_KIND = "external_device_attached"
EXTERNAL_DEVICE_DETACHED_KIND = "external_device_detached"
EXTERNAL_DEVICE_ACTIVITY_KINDS = frozenset(
    {
        EXTERNAL_DEVICE_INPUT_KIND,
        EXTERNAL_DEVICE_ATTACHED_KIND,
        EXTERNAL_DEVICE_DETACHED_KIND,
    }
)

_DIGCF_PRESENT = 0x2
_DIGCF_ALLCLASSES = 0x4
_INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
_SPDRP_DEVICEDESC = 0x00000000
_SPDRP_CLASS = 0x00000007
_SPDRP_FRIENDLYNAME = 0x0000000C

# 軟體裝置與根裝置不是外接硬體，也不該在事件列表中製造通知。
_IGNORED_ENUMERATORS = frozenset({"SWD", "SW", "ROOT"})


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _SP_DEVINFO_DATA(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("ClassGuid", _GUID),
        ("DevInst", wintypes.DWORD),
        ("Reserved", ctypes.c_void_p),
    ]


_setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
_setupapi.SetupDiGetClassDevsW.argtypes = [
    ctypes.c_void_p,
    wintypes.LPCWSTR,
    wintypes.HWND,
    wintypes.DWORD,
]
_setupapi.SetupDiGetClassDevsW.restype = wintypes.HANDLE
_setupapi.SetupDiEnumDeviceInfo.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    ctypes.POINTER(_SP_DEVINFO_DATA),
]
_setupapi.SetupDiEnumDeviceInfo.restype = wintypes.BOOL
_setupapi.SetupDiGetDeviceInstanceIdW.argtypes = [
    wintypes.HANDLE,
    ctypes.POINTER(_SP_DEVINFO_DATA),
    wintypes.LPWSTR,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
]
_setupapi.SetupDiGetDeviceInstanceIdW.restype = wintypes.BOOL
_setupapi.SetupDiGetDeviceRegistryPropertyW.argtypes = [
    wintypes.HANDLE,
    ctypes.POINTER(_SP_DEVINFO_DATA),
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
]
_setupapi.SetupDiGetDeviceRegistryPropertyW.restype = wintypes.BOOL
_setupapi.SetupDiDestroyDeviceInfoList.argtypes = [wintypes.HANDLE]
_setupapi.SetupDiDestroyDeviceInfoList.restype = wintypes.BOOL


def _is_watched(instance_id: str) -> bool:
    enumerator = instance_id.split("\\", 1)[0].upper()
    return enumerator not in _IGNORED_ENUMERATORS


def _open_device_set() -> int:
    handle = _setupapi.SetupDiGetClassDevsW(
        None,
        None,
        None,
        _DIGCF_PRESENT | _DIGCF_ALLCLASSES,
    )
    if handle in (0, None) or handle == _INVALID_HANDLE_VALUE:
        raise OSError(
            f"SetupDiGetClassDevsW 失敗（錯誤碼 {ctypes.get_last_error()}）"
        )
    return int(handle)


def _read_property(
    device_set: int,
    info: _SP_DEVINFO_DATA,
    property_id: int,
) -> str:
    data_type = wintypes.DWORD()
    size = wintypes.DWORD(0)
    _setupapi.SetupDiGetDeviceRegistryPropertyW(
        device_set,
        ctypes.byref(info),
        property_id,
        ctypes.byref(data_type),
        None,
        0,
        ctypes.byref(size),
    )
    if size.value == 0:
        return ""
    buffer = ctypes.create_unicode_buffer(size.value // 2 + 1)
    ok = _setupapi.SetupDiGetDeviceRegistryPropertyW(
        device_set,
        ctypes.byref(info),
        property_id,
        ctypes.byref(data_type),
        ctypes.cast(buffer, ctypes.c_void_p),
        ctypes.sizeof(buffer),
        ctypes.byref(size),
    )
    return buffer.value if ok else ""


def _device_label(
    device_set: int,
    info: _SP_DEVINFO_DATA,
    instance_id: str,
) -> str:
    name = _read_property(device_set, info, _SPDRP_FRIENDLYNAME)
    if not name:
        name = _read_property(device_set, info, _SPDRP_DEVICEDESC)
    device_class = _read_property(device_set, info, _SPDRP_CLASS)
    if name and device_class:
        label = f"{name}（{device_class}）"
    else:
        label = name or device_class or instance_id
    return label[:180]


def _iter_devices(device_set: int):
    index = 0
    while True:
        info = _SP_DEVINFO_DATA()
        info.cbSize = ctypes.sizeof(info)
        if not _setupapi.SetupDiEnumDeviceInfo(device_set, index, ctypes.byref(info)):
            return
        index += 1
        buffer = ctypes.create_unicode_buffer(1024)
        required = wintypes.DWORD()
        if not _setupapi.SetupDiGetDeviceInstanceIdW(
            device_set,
            ctypes.byref(info),
            buffer,
            1024,
            ctypes.byref(required),
        ):
            continue
        instance_id = buffer.value
        if not instance_id or not _is_watched(instance_id):
            continue
        yield instance_id, info


def list_pnp_device_ids() -> frozenset[str]:
    """目前存在的 PnP 裝置 instance ID；輪詢時只需要這個，成本較低。"""
    device_set = _open_device_set()
    try:
        return frozenset(instance_id for instance_id, _info in _iter_devices(device_set))
    finally:
        _setupapi.SetupDiDestroyDeviceInfoList(device_set)


def get_pnp_device_label(instance_id: str) -> str:
    """取得單一裝置的顯示名稱與類別；查不到時退回 instance ID。"""
    device_set = _open_device_set()
    try:
        for current_id, info in _iter_devices(device_set):
            if current_id == instance_id:
                return _device_label(device_set, info, instance_id)
    finally:
        _setupapi.SetupDiDestroyDeviceInfoList(device_set)
    return instance_id[:180]


def list_pnp_devices() -> dict[str, str]:
    """完整快照：instance ID -> 顯示名稱；用於開啟哨兵時的裝置基準。"""
    device_set = _open_device_set()
    try:
        return {
            instance_id: _device_label(device_set, info, instance_id)
            for instance_id, info in _iter_devices(device_set)
        }
    finally:
        _setupapi.SetupDiDestroyDeviceInfoList(device_set)
