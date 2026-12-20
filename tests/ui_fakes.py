"""Qt 介面測試用的假後端與假系統匣圖示。"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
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
        self.external_device_activity: list[dict[str, Any]] = []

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

    def list_external_device_activity(
        self,
        local_date: date | str,
    ) -> list[dict[str, Any]]:
        day = self._as_date(local_date).isoformat()
        return [
            dict(row)
            for row in self.external_device_activity
            if str(row.get("ts") or "")[:10] == day
        ]

    def resolve_photo_path(self, file_path: str | Path) -> Path:
        path = Path(file_path)
        if path.is_absolute():
            return path
        return self.photos_root / path

    @staticmethod
    def _as_date(local_date: date | str) -> date:
        if isinstance(local_date, datetime):
            return local_date.date()
        if isinstance(local_date, date):
            return local_date
        return date.fromisoformat(str(local_date))

    def count_active_photos_for_date(self, local_date: date | str) -> int:
        target = self._as_date(local_date)
        count = 0
        for rows in self.photos.values():
            for row in rows:
                if row.get("deleted"):
                    continue
                try:
                    if datetime.fromisoformat(str(row["taken_at"])).date() == target:
                        count += 1
                except (KeyError, ValueError, TypeError):
                    continue
        return count

    def count_all_active_photos(self) -> int:
        return sum(
            1
            for rows in self.photos.values()
            for row in rows
            if not row.get("deleted")
        )

    def delete_photos_for_date(self, local_date: date | str) -> SimpleNamespace:
        target = self._as_date(local_date)
        examined = 0
        for event_id, rows in list(self.photos.items()):
            kept = []
            for row in rows:
                try:
                    matches = (
                        not row.get("deleted")
                        and datetime.fromisoformat(str(row["taken_at"])).date()
                        == target
                    )
                except (KeyError, ValueError, TypeError):
                    matches = False
                if matches:
                    examined += 1
                else:
                    kept.append(row)
            self.photos[event_id] = kept
        return SimpleNamespace(
            examined=examined,
            removed_files=examined,
            already_missing=0,
            marked_deleted=examined,
            failed=[],
            rejected=[],
        )

    def delete_all_photos(self) -> SimpleNamespace:
        examined = self.count_all_active_photos()
        self.photos = {}
        return SimpleNamespace(
            examined=examined,
            removed_files=examined,
            already_missing=0,
            marked_deleted=examined,
            failed=[],
            rejected=[],
        )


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
