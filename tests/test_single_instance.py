from __future__ import annotations

import threading
import time
import uuid

from power_session import PowerSessionWindow
from raw_input import run_message_loop
from single_instance import SingleInstanceGuard, request_existing_instance


def test_named_mutex_allows_only_one_live_instance():
    name = f"Local\\PC_Sentinel_Test_{uuid.uuid4().hex}"
    first = SingleInstanceGuard(name)
    second = SingleInstanceGuard(name)
    third = SingleInstanceGuard(name)
    try:
        assert first.acquire() is True
        assert first.acquired is True
        assert second.acquire() is False
        assert second.acquired is False
        first.close()
        assert first.acquired is False
        assert third.acquire() is True
    finally:
        first.close()
        second.close()
        third.close()


def test_request_existing_instance_posts_show_panel_to_power_window(monkeypatch):
    unique_class = f"PCSentinelPowerSessionTest_{uuid.uuid4().hex}"
    monkeypatch.setattr(PowerSessionWindow, "CLASS_NAME", unique_class)
    events: list[str] = []
    errors: list[str] = []
    holder: dict[str, object] = {}
    ready = threading.Event()

    def worker() -> None:
        window = PowerSessionWindow(
            on_show_panel=lambda: events.append("show"),
            on_error=errors.append,
        )
        holder["window"] = window
        try:
            window.create()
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
        assert request_existing_instance(retries=50, delay_seconds=0.02)
        deadline = time.monotonic() + 5.0
        while events != ["show"] and time.monotonic() < deadline:
            time.sleep(0.01)
        assert events == ["show"]
    finally:
        window = holder.get("window")
        if window is not None:
            window.request_close()
        thread.join(5.0)
    assert thread.is_alive() is False
    assert errors == []


def test_request_existing_instance_returns_false_when_window_missing(monkeypatch):
    unique_class = f"PCSentinelMissing_{uuid.uuid4().hex}"
    monkeypatch.setattr(PowerSessionWindow, "CLASS_NAME", unique_class)
    assert request_existing_instance(retries=2, delay_seconds=0.01) is False
