"""Qt 介面測試用的假後端與假系統匣圖示。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Signal

from event_engine import SentinelState


class FakeBackend:
    def __init__(
        self,
        *,
        photos_root: str | Path,
        state: SentinelState = SentinelState.IDLE,
    ) -> None:
        self.photos_root = Path(photos_root)
        self.state = state
        self.arm_calls = 0
        self.stop_calls = 0
        self.today_events = 0
        self.today_photos = 0
        self.events: list[dict[str, Any]] = []
        self.photos: dict[str, list[dict[str, Any]]] = {}
        self.foreground: dict[str, list[dict[str, Any]]] = {}

    def arm(self) -> None:
        self.arm_calls += 1
        self.state = SentinelState.ARMED

    def stop(self) -> None:
        self.stop_calls += 1
        self.state = SentinelState.IDLE

    def today_counts(self) -> tuple[int, int]:
        return self.today_events, self.today_photos

    def list_events(self) -> list[dict[str, Any]]:
        return [dict(event) for event in self.events]

    def list_photos(
        self,
        event_id: str,
        *,
        limit: int | None = 50,
    ) -> list[dict[str, Any]]:
        rows = self.photos.get(event_id, [])
        return [dict(row) for row in rows[:limit]]

    def list_foreground_activity(self, event_id: str) -> list[dict[str, Any]]:
        return [dict(row) for row in self.foreground.get(event_id, [])]

    def resolve_photo_path(self, file_path: str | Path) -> Path:
        path = Path(file_path)
        if path.is_absolute():
            return path
        return self.photos_root / path


class FakeTrayIcon(QObject):
    activated = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self.icons: list[Any] = []
        self.tooltips: list[str] = []
        self.messages: list[tuple[Any, ...]] = []
        self.menu: Any = None
        self.visible = False

    def setIcon(self, icon: Any) -> None:
        self.icons.append(icon)

    def setToolTip(self, text: str) -> None:
        self.tooltips.append(text)

    def setContextMenu(self, menu: Any) -> None:
        self.menu = menu

    def show(self) -> None:
        self.visible = True

    def hide(self) -> None:
        self.visible = False

    def showMessage(
        self,
        title: str,
        message: str,
        icon: Any = None,
        msecs: int = 0,
    ) -> None:
        self.messages.append((title, message, icon, msecs))
