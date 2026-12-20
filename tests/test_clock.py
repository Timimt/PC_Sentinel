from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from clock import SystemClock, parse_iso8601, to_iso8601


def test_system_clock_returns_aware_local_datetime():
    clock = SystemClock()
    now = clock.now()
    assert isinstance(now, datetime)
    assert now.tzinfo is not None
    assert now.utcoffset() is not None
    assert isinstance(clock.monotonic(), float)


def test_iso8601_round_trip_keeps_offset_and_milliseconds():
    value = datetime(
        2026,
        12,
        16,
        22,
        10,
        0,
        123000,
        tzinfo=timezone(timedelta(hours=8)),
    )
    text = to_iso8601(value)
    assert text == "2026-12-16T22:10:00.123+08:00"
    assert parse_iso8601(text) == value

    utc_value = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
    assert to_iso8601(utc_value) == "2026-01-02T03:04:05.000+00:00"
    assert parse_iso8601(to_iso8601(utc_value)) == utc_value


def test_naive_datetime_and_timestamp_without_offset_are_rejected():
    naive = datetime(2026, 12, 16, 22, 10, 0)
    with pytest.raises(ValueError):
        to_iso8601(naive)
    with pytest.raises(ValueError):
        parse_iso8601("2026-12-16T22:10:00")
