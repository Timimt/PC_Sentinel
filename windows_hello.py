"""Windows Hello 驗證（Windows.Security.Credentials.UI.UserConsentVerifier）。

只在開啟控制面板時使用；不儲存任何驗證結果或生物特徵資料。
"""

from __future__ import annotations

import asyncio
import logging
from enum import StrEnum

logger = logging.getLogger("pc_sentinel.windows_hello")


class HelloAvailability(StrEnum):
    AVAILABLE = "available"
    DEVICE_NOT_PRESENT = "device_not_present"
    NOT_CONFIGURED_FOR_USER = "not_configured"
    DISABLED_BY_POLICY = "disabled_by_policy"
    DEVICE_BUSY = "device_busy"
    UNKNOWN = "unknown"


class HelloResult(StrEnum):
    VERIFIED = "verified"
    CANCELED = "canceled"
    DEVICE_NOT_PRESENT = "device_not_present"
    NOT_CONFIGURED_FOR_USER = "not_configured"
    DISABLED_BY_POLICY = "disabled_by_policy"
    DEVICE_BUSY = "device_busy"
    RETRIES_EXHAUSTED = "retries_exhausted"
    ERROR = "error"


_AVAILABILITY_MAP = {
    "AVAILABLE": HelloAvailability.AVAILABLE,
    "DEVICE_NOT_PRESENT": HelloAvailability.DEVICE_NOT_PRESENT,
    "NOT_CONFIGURED_FOR_USER": HelloAvailability.NOT_CONFIGURED_FOR_USER,
    "DISABLED_BY_POLICY": HelloAvailability.DISABLED_BY_POLICY,
    "DEVICE_BUSY": HelloAvailability.DEVICE_BUSY,
}
_RESULT_MAP = {
    "VERIFIED": HelloResult.VERIFIED,
    "CANCELED": HelloResult.CANCELED,
    "DEVICE_NOT_PRESENT": HelloResult.DEVICE_NOT_PRESENT,
    "NOT_CONFIGURED_FOR_USER": HelloResult.NOT_CONFIGURED_FOR_USER,
    "DISABLED_BY_POLICY": HelloResult.DISABLED_BY_POLICY,
    "DEVICE_BUSY": HelloResult.DEVICE_BUSY,
    "RETRIES_EXHAUSTED": HelloResult.RETRIES_EXHAUSTED,
}


def _enum_name(value: object) -> str:
    return str(getattr(value, "name", value)).upper()


def map_availability(value: object) -> HelloAvailability:
    return _AVAILABILITY_MAP.get(_enum_name(value), HelloAvailability.UNKNOWN)


def map_result(value: object) -> HelloResult:
    return _RESULT_MAP.get(_enum_name(value), HelloResult.ERROR)


def check_availability() -> HelloAvailability:
    """回傳 Windows Hello 是否可用；可在背景執行緒呼叫。"""
    try:
        from winrt.windows.security.credentials.ui import UserConsentVerifier

        raw = asyncio.run(UserConsentVerifier.check_availability_async())
        return map_availability(raw)
    except Exception as exc:
        logger.warning("無法檢查 Windows Hello 可用性：%s", type(exc).__name__)
        return HelloAvailability.UNKNOWN


def request_verification(message: str) -> HelloResult:
    """顯示 Windows Hello 驗證提示；可在背景執行緒呼叫。"""
    try:
        from winrt.windows.security.credentials.ui import UserConsentVerifier

        raw = asyncio.run(UserConsentVerifier.request_verification_async(message))
        return map_result(raw)
    except Exception as exc:
        logger.warning("Windows Hello 驗證失敗：%s", type(exc).__name__)
        return HelloResult.ERROR
