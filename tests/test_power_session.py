from __future__ import annotations

import threading
import time
import queue

import pytest

import power_session
from power_session import (
    ES_CONTINUOUS,
    ES_SYSTEM_REQUIRED,
    HOTKEY_ID,
    PBT_APMRESUMEAUTOMATIC,
    PBT_APMSUSPEND,
    WM_POWERBROADCAST,
    WM_WTSSESSION_CHANGE,
    WM_HOTKEY,
    WTS_SESSION_LOCK,
    WTS_SESSION_UNLOCK,
    PowerSessionError,
    PowerSessionWindow,
)
from raw_input import run_message_loop
from runtime import Win32EventThread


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


def test_power_session_window_registers_and_receives_hotkey(monkeypatch):
    import uuid

    monkeypatch.setattr(
        PowerSessionWindow,
        "CLASS_NAME",
        f"PCSentinelHotkeyTest_{uuid.uuid4().hex}",
    )
    events: list[str] = []
    errors: list[str] = []
    holder: dict[str, object] = {}
    ready = threading.Event()

    def worker() -> None:
        window = PowerSessionWindow(
            on_toggle_hotkey=lambda: events.append("toggle"),
            on_error=errors.append,
        )
        holder["window"] = window
        try:
            window.create()
            holder["active"] = window.set_hotkey("Ctrl+Alt+Shift+F9")
            holder["hotkey_text"] = window.hotkey_text
            holder["hwnd"] = window.hwnd
            ready.set()
            run_message_loop()
        except BaseException as exc:  # pragma: no cover
            errors.append(f"{type(exc).__name__}: {exc}")
            ready.set()
        finally:
            window.destroy()

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    try:
        assert ready.wait(5.0)
        assert errors == []
        assert holder.get("active") is True
        assert holder.get("hotkey_text") == "Ctrl+Alt+Shift+F9"
        hwnd = holder.get("hwnd")
        assert hwnd
        assert power_session.user32.PostMessageW(
            hwnd,
            WM_HOTKEY,
            HOTKEY_ID,
            0,
        )
        deadline = time.monotonic() + 5.0
        while events != ["toggle"] and time.monotonic() < deadline:
            time.sleep(0.01)
        assert events == ["toggle"]
    finally:
        window = holder.get("window")
        if window is not None:
            window.request_close()
        thread.join(5.0)
    assert thread.is_alive() is False
    assert errors == []


def _wait_for_inbox_tag(inbox: queue.Queue, wanted: str, timeout: float = 4.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            tag, _payload = inbox.get(timeout=0.05)
        except queue.Empty:
            continue
        if tag == wanted:
            return True
    return False


def test_win32_event_thread_applies_hotkey_updates_and_disable():
    inbox: queue.Queue = queue.Queue()
    thread = Win32EventThread(
        inbox,
        raw_enabled=True,
        hotkey="Ctrl+Alt+Shift+F9",
    )
    thread.start()
    try:
        assert thread.ready.wait(5.0)
        assert thread.startup_error is None
        window = thread.power_window
        assert window is not None
        raw_window = thread.window
        assert raw_window is not None
        assert raw_window._hotkey_filter is not None
        assert raw_window._hotkey_filter.hotkey.canonical == "Ctrl+Alt+Shift+F9"
        hwnd = window.hwnd
        assert hwnd
        assert power_session.user32.PostMessageW(
            hwnd,
            WM_HOTKEY,
            HOTKEY_ID,
            0,
        )
        assert _wait_for_inbox_tag(inbox, "toggle_hotkey")

        thread.set_hotkey("Ctrl+Alt+Shift+F8")
        time.sleep(0.3)
        assert raw_window._hotkey_filter is not None
        assert raw_window._hotkey_filter.hotkey.canonical == "Ctrl+Alt+Shift+F8"
        while not inbox.empty():
            inbox.get_nowait()
        assert power_session.user32.PostMessageW(
            hwnd,
            WM_HOTKEY,
            HOTKEY_ID,
            0,
        )
        assert _wait_for_inbox_tag(inbox, "toggle_hotkey")

        thread.set_hotkey("")
        time.sleep(0.3)
        assert raw_window._hotkey_filter is None
        while not inbox.empty():
            inbox.get_nowait()
        assert power_session.user32.PostMessageW(
            hwnd,
            WM_HOTKEY,
            HOTKEY_ID,
            0,
        )
        time.sleep(0.3)
        tags = []
        while not inbox.empty():
            tags.append(inbox.get_nowait()[0])
        assert "toggle_hotkey" not in tags
    finally:
        thread.request_close()
        thread.join(5.0)
    assert thread.is_alive() is False
