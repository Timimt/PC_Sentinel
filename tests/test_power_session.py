from __future__ import annotations

import threading
import time

import pytest

import power_session
from power_session import (
    ES_CONTINUOUS,
    ES_SYSTEM_REQUIRED,
    PBT_APMRESUMEAUTOMATIC,
    PBT_APMSUSPEND,
    WM_POWERBROADCAST,
    WM_WTSSESSION_CHANGE,
    WTS_SESSION_LOCK,
    WTS_SESSION_UNLOCK,
    PowerSessionError,
    PowerSessionWindow,
)
from raw_input import run_message_loop


def test_set_keep_awake_flags_only_system_required(monkeypatch):
    calls = []

    def fake_set(flags):
        calls.append(flags)
        return 1

    monkeypatch.setattr(power_session, "set_thread_execution_state", fake_set)
    assert power_session.set_keep_awake(True) == 1
    assert power_session.set_keep_awake(False) == 1
    assert calls == [
        ES_CONTINUOUS | ES_SYSTEM_REQUIRED,
        ES_CONTINUOUS,
    ]
    assert all(flags & 0x00000002 == 0 for flags in calls)


def test_set_keep_awake_raises_when_api_fails(monkeypatch):
    monkeypatch.setattr(
        power_session,
        "set_thread_execution_state",
        lambda _flags: 0,
    )
    with pytest.raises(PowerSessionError):
        power_session.set_keep_awake(True)


def test_power_session_window_receives_suspend_resume_lock_unlock_messages():
    events: list[str] = []
    errors: list[str] = []
    holder: dict[str, object] = {}
    ready = threading.Event()

    def worker() -> None:
        window = PowerSessionWindow(
            on_suspend=lambda: events.append("suspend"),
            on_resume=lambda: events.append("resume"),
            on_lock=lambda: events.append("lock"),
            on_unlock=lambda: events.append("unlock"),
            on_error=errors.append,
        )
        holder["window"] = window
        try:
            holder["hwnd"] = window.create()
            ready.set()
            run_message_loop()
        except BaseException as exc:  # pragma: no cover - 失敗時讓斷言說明原因
            errors.append(f"{type(exc).__name__}: {exc}")
            ready.set()
        finally:
            window.destroy()

    thread = threading.Thread(
        target=worker,
        name="test-power-session-window",
        daemon=True,
    )
    thread.start()
    try:
        assert ready.wait(5.0)
        assert errors == []
        hwnd = holder.get("hwnd")
        assert hwnd
        assert power_session.user32.PostMessageW(
            hwnd, WM_POWERBROADCAST, PBT_APMSUSPEND, 0
        )
        assert power_session.user32.PostMessageW(
            hwnd, WM_POWERBROADCAST, PBT_APMRESUMEAUTOMATIC, 0
        )
        assert power_session.user32.PostMessageW(
            hwnd, WM_WTSSESSION_CHANGE, WTS_SESSION_LOCK, 0
        )
        assert power_session.user32.PostMessageW(
            hwnd, WM_WTSSESSION_CHANGE, WTS_SESSION_UNLOCK, 0
        )
        deadline = time.monotonic() + 5.0
        while len(events) < 4 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert events == ["suspend", "resume", "lock", "unlock"]
    finally:
        window = holder.get("window")
        if window is not None:
            window.request_close()
        thread.join(5.0)
    assert thread.is_alive() is False
    assert errors == []
