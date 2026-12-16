"""單元測試共用的假時鐘與小工具。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, TypeVar

from event_engine import EventEngine, PhotoResult

TAIPEI = timezone(timedelta(hours=8))
DEFAULT_WALL = datetime(2026, 12, 16, 22, 10, 0, tzinfo=TAIPEI)

T = TypeVar("T")


class FakeClock:
    """可手動推進的時鐘；monotonic 與本地時間同步前進。"""

    def __init__(
        self,
        wall: datetime | None = None,
        mono: float = 0.0,
    ) -> None:
        self._wall = wall if wall is not None else DEFAULT_WALL
        self._mono = float(mono)

    def monotonic(self) -> float:
        return self._mono

    def now(self) -> datetime:
        return self._wall

    def advance(self, seconds: float) -> None:
        if seconds < 0:
            raise ValueError("假時鐘不可倒退")
        self._mono += float(seconds)
        self._wall += timedelta(seconds=seconds)


def actions_of(actions: Iterable[Any], action_type: type[T]) -> list[T]:
    return [action for action in actions if isinstance(action, action_type)]


def report_photo_ok(
    engine: EventEngine,
    clock: FakeClock,
    *,
    is_dark: bool = False,
    file_size: int = 150_000,
    file_path: str | None = None,
) -> list[Any]:
    event = engine.current_event
    assert event is not None
    if file_path is None:
        file_path = "Photos/2026-12-16/Event_test/photo.jpg"
    return engine.handle_photo_result(
        PhotoResult(
            event_id=event.event_id,
            ok=True,
            taken_at=clock.now(),
            taken_at_monotonic=clock.monotonic(),
            file_path=file_path,
            is_dark=is_dark,
            file_size=file_size,
        )
    )
