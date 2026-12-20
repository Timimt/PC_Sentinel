"""時間來源介面與 ISO 8601 時間工具。

事件引擎只透過這個介面取得時間，測試時可替換成假時鐘。
"""

from __future__ import annotations

import time
from datetime import datetime
from typing import Protocol, runtime_checkable


@runtime_checkable
class Clock(Protocol):
    """事件引擎所需的時間來源。"""

    def monotonic(self) -> float:
        """回傳單調遞增的秒數，用於計時與排程。"""
        ...

    def now(self) -> datetime:
        """回傳含時區資訊的目前本地時間，用於時間戳。"""
        ...


class SystemClock:
    """實際系統時鐘：計時使用單調時鐘，時間戳使用本地時區。"""

    def monotonic(self) -> float:
        return time.monotonic()

    def now(self) -> datetime:
        return datetime.now().astimezone()


def to_iso8601(value: datetime) -> str:
    """轉為含時區偏移的 ISO 8601 字串（毫秒精度）。"""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("時間必須包含時區偏移")
    return value.isoformat(timespec="milliseconds")


def parse_iso8601(text: str) -> datetime:
    """解析含時區偏移的 ISO 8601 字串。"""
    value = datetime.fromisoformat(text)
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("ISO 8601 時間必須包含時區偏移")
    return value
