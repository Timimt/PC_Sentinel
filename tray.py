"""系統匣圖示、右鍵選單、單擊／雙擊判斷與通知節流。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QDesktopServices,
    QIcon,
    QPainter,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from clock import Clock, SystemClock
from event_engine import SentinelState

CLICK_DELAY_MS = 300
NOTIFICATION_INTERVAL_SECONDS = 600.0

STATE_COLORS = {
    SentinelState.IDLE: "#808080",
    SentinelState.ARMED: "#2ecc71",
    SentinelState.CAPTURING: "#e74c3c",
    SentinelState.ERROR: "#f1c40f",
}

STATE_LABELS = {
    SentinelState.IDLE: "待命（哨兵未開啟）",
    SentinelState.ARMED: "已啟動（等待操作）",
    SentinelState.CAPTURING: "事件進行中（攝影機開啟）",
    SentinelState.ERROR: "錯誤（攝影機已釋放）",
}


def make_state_icon(state: SentinelState) -> QIcon:
    """以程式產生灰／綠／紅／黃的圓形圖示（不依賴外部圖檔）。"""
    pixmap = QPixmap(64, 64)
    pixmap.fill(QColor(0, 0, 0, 0))
    painter = QPainter(pixmap)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setBrush(QBrush(QColor(STATE_COLORS[state])))
        painter.setPen(QPen(QColor(40, 40, 40), 3))
        painter.drawEllipse(5, 5, 54, 54)
        # 中央小圓點讓圖示在深色／淺色工作列上都容易辨識。
        painter.setBrush(QBrush(QColor(255, 255, 255, 210)))
        painter.setPen(QPen(QColor(255, 255, 255, 0)))
        painter.drawEllipse(26, 26, 12, 12)
    finally:
        painter.end()
    return QIcon(pixmap)


class TrayController(QObject):
    """QSystemTrayIcon 的控制器。

    單擊會延遲 300 毫秒判斷；若期間發生雙擊，取消單擊動作並只開啟控制面板。
    """

    open_panel_requested = Signal()
    quit_requested = Signal()

    def __init__(
        self,
        backend: Any,
        *,
        parent: QObject | None = None,
        clock: Clock | None = None,
        tray_icon: Any | None = None,
        notification_interval: float = NOTIFICATION_INTERVAL_SECONDS,
        open_url: Callable[[QUrl], bool] | None = None,
    ) -> None:
        super().__init__(parent)
        self._backend = backend
        self._clock = clock or SystemClock()
        self._notification_interval = float(notification_interval)
        self._open_url = open_url or QDesktopServices.openUrl
        self._last_notified: dict[str, float] = {}
        self._state = SentinelState.IDLE
        self._icons = {
            state: make_state_icon(state)
            for state in (
                SentinelState.IDLE,
                SentinelState.ARMED,
                SentinelState.CAPTURING,
                SentinelState.ERROR,
            )
        }

        self._tray = tray_icon if tray_icon is not None else QSystemTrayIcon(self)
        self._menu = QMenu()
        self._state_action = self._menu.addAction("啟動哨兵")
        self._state_action.triggered.connect(self._on_primary_action)
        self._menu.addSeparator()
        self._open_panel_action = self._menu.addAction("開啟控制面板")
        self._open_panel_action.triggered.connect(self.open_panel_requested.emit)
        self._open_photos_action = self._menu.addAction("開啟照片資料夾")
        self._open_photos_action.triggered.connect(self._open_photos_folder)
        self._menu.addSeparator()
        self._quit_action = self._menu.addAction("結束程式")
        self._quit_action.triggered.connect(self.quit_requested.emit)
        self._menu.aboutToShow.connect(self._sync_menu)

        self._single_click_timer = QTimer(self)
        self._single_click_timer.setSingleShot(True)
        self._single_click_timer.setInterval(CLICK_DELAY_MS)
        self._single_click_timer.timeout.connect(self._on_single_click_timeout)

        self._tray.setContextMenu(self._menu)
        self._tray.activated.connect(self._on_activated)
        self.update_state(self._backend.state)
        self._tray.show()

    @property
    def context_menu(self) -> QMenu:
        return self._menu

    @property
    def tray_icon(self) -> Any:
        return self._tray

    def update_state(self, state: SentinelState | str) -> None:
        current = state if isinstance(state, SentinelState) else SentinelState(state)
        self._state = current
        self._tray.setIcon(self._icons[current])
        self._tray.setToolTip(f"PC Sentinel — {STATE_LABELS[current]}")
        self._sync_menu()

    def _sync_menu(self) -> None:
        self._state_action.setText(
            "啟動哨兵" if self._state is SentinelState.IDLE else "停止哨兵"
        )

    def _on_activated(self, reason: Any) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self._single_click_timer.start(CLICK_DELAY_MS)
        elif reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            # 雙擊：取消尚未觸發的單擊動作，只開啟控制面板。
            self._single_click_timer.stop()
            self.open_panel_requested.emit()

    def _on_primary_action(self) -> None:
        if self._backend.state is SentinelState.IDLE:
            self._backend.arm()
        else:
            self._backend.stop()

    def _on_single_click_timeout(self) -> None:
        self._on_primary_action()

    def _open_photos_folder(self) -> None:
        try:
            root = Path(self._backend.photos_root)
            root.mkdir(parents=True, exist_ok=True)
            self._open_url(QUrl.fromLocalFile(str(root)))
        except Exception as exc:
            self.notify(
                "app_error",
                f"無法開啟照片資料夾：{type(exc).__name__}: {exc}",
            )

    def notify(self, kind: str, message: str) -> bool:
        """同類通知 10 分鐘內只顯示一次；回傳這次是否真的呼叫 showMessage。"""
        now = self._clock.monotonic()
        previous = self._last_notified.get(kind)
        if (
            previous is not None
            and (now - previous) < self._notification_interval
        ):
            return False
        self._last_notified[kind] = now
        if kind in ("camera_error", "app_error", "disk_low"):
            icon = QSystemTrayIcon.MessageIcon.Warning
        else:
            icon = QSystemTrayIcon.MessageIcon.Information
        self._tray.showMessage("PC Sentinel", message, icon, 5000)
        return True

    def hide(self) -> None:
        self._single_click_timer.stop()
        self._tray.hide()

    def shutdown(self) -> None:
        self.hide()
        self._tray.setContextMenu(None)
