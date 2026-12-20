"""控制面板的 Windows Hello 存取控制。"""

from __future__ import annotations

import logging
import threading
from typing import Any, Callable

from PySide6.QtCore import QObject, Signal

from windows_hello import (
    HelloAvailability,
    HelloResult,
    check_availability,
    request_verification,
)

logger = logging.getLogger("pc_sentinel.ui_auth")

HELLO_PROMPT = "請驗證身分以開啟 PC Sentinel 控制面板"


def _availability_message(status: HelloAvailability) -> str:
    if status is HelloAvailability.NOT_CONFIGURED_FOR_USER:
        return (
            "此電腦尚未設定 Windows Hello，無法開啟控制面板。"
            "請到 Windows 設定 → 帳戶 → 登入選項設定 PIN、指紋或臉部辨識。"
        )
    if status is HelloAvailability.DEVICE_NOT_PRESENT:
        return "找不到可用的 Windows Hello 裝置，無法開啟控制面板。"
    if status is HelloAvailability.DISABLED_BY_POLICY:
        return "Windows Hello 已被系統原則停用，無法開啟控制面板。"
    if status is HelloAvailability.DEVICE_BUSY:
        return "Windows Hello 裝置正在忙碌，請稍後再試。"
    return "目前無法使用 Windows Hello，控制面板未開啟。"


def _result_message(result: HelloResult) -> str:
    if result is HelloResult.DEVICE_BUSY:
        return "Windows Hello 裝置正在忙碌，請稍後再試。"
    if result is HelloResult.NOT_CONFIGURED_FOR_USER:
        return _availability_message(HelloAvailability.NOT_CONFIGURED_FOR_USER)
    if result is HelloResult.DEVICE_NOT_PRESENT:
        return _availability_message(HelloAvailability.DEVICE_NOT_PRESENT)
    if result is HelloResult.DISABLED_BY_POLICY:
        return _availability_message(HelloAvailability.DISABLED_BY_POLICY)
    if result is HelloResult.RETRIES_EXHAUSTED:
        return "Windows Hello 驗證未通過，控制面板未開啟。"
    return "Windows Hello 驗證無法完成，控制面板未開啟。"


class PanelAccessController(QObject):
    """每次從隱藏狀態開啟控制面板前，先要求 Windows Hello 驗證。"""

    _verification_finished = Signal(str, str)

    def __init__(
        self,
        window: Any,
        *,
        verify: Callable[[str], HelloResult] | None = None,
        check: Callable[[], HelloAvailability] | None = None,
        notify: Callable[[str], None] | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._window = window
        self._verify = verify or request_verification
        self._check = check or check_availability
        self._notify = notify
        self._busy = False
        self._thread: threading.Thread | None = None
        self._verification_finished.connect(self._on_finished)

    @property
    def is_verifying(self) -> bool:
        return self._busy

    def request_open(self) -> None:
        if self._window.isVisible():
            self._window.show_and_raise()
            return
        if self._busy:
            return
        self._busy = True
        self._thread = threading.Thread(
            target=self._run_verification,
            name="PC-Sentinel-Hello",
            daemon=True,
        )
        self._thread.start()

    def _run_verification(self) -> None:
        try:
            availability = self._check()
            if availability is not HelloAvailability.AVAILABLE:
                self._verification_finished.emit("unavailable", str(availability))
                return
            result = self._verify(HELLO_PROMPT)
            self._verification_finished.emit("result", str(result))
        except Exception as exc:
            logger.warning("Windows Hello 流程失敗：%s", type(exc).__name__)
            self._verification_finished.emit("unavailable", str(HelloAvailability.UNKNOWN))

    def _on_finished(self, kind: str, value: str) -> None:
        self._busy = False
        if kind == "result":
            try:
                result = HelloResult(value)
            except ValueError:
                result = HelloResult.ERROR
            if result is HelloResult.VERIFIED:
                self._window.show_and_raise()
                return
            if result is HelloResult.CANCELED:
                return
            self._send_notice(_result_message(result))
            return
        try:
            availability = HelloAvailability(value)
        except ValueError:
            availability = HelloAvailability.UNKNOWN
        self._send_notice(_availability_message(availability))

    def _send_notice(self, message: str) -> None:
        if self._notify is None:
            return
        try:
            self._notify(message)
        except Exception:
            logger.exception("控制面板驗證通知失敗")
