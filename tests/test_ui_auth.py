from __future__ import annotations

import threading
import time

from PySide6.QtTest import QTest

from ui_auth import HELLO_PROMPT, PanelAccessController
from windows_hello import HelloAvailability, HelloResult


class FakeWindow:
    def __init__(self) -> None:
        self.visible = False
        self.raise_calls = 0

    def isVisible(self) -> bool:
        return self.visible

    def show_and_raise(self) -> None:
        self.visible = True
        self.raise_calls += 1


def _wait_until(predicate, timeout: float = 4.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        QTest.qWait(5)
    return bool(predicate())


def test_verified_opens_panel_and_cancel_keeps_it_hidden(qapp):
    window = FakeWindow()
    prompts = []
    answers = [HelloResult.CANCELED, HelloResult.VERIFIED]

    def verify(message):
        prompts.append(message)
        return answers.pop(0)

    controller = PanelAccessController(
        window,
        verify=verify,
        check=lambda: HelloAvailability.AVAILABLE,
    )
    controller.request_open()
    assert _wait_until(lambda: not controller.is_verifying)
    assert window.visible is False
    assert prompts == [HELLO_PROMPT]

    controller.request_open()
    assert _wait_until(lambda: window.visible)
    assert prompts == [HELLO_PROMPT, HELLO_PROMPT]


def test_visible_panel_is_raised_without_new_hello_prompt(qapp):
    window = FakeWindow()
    prompts = []
    controller = PanelAccessController(
        window,
        verify=lambda message: prompts.append(message) or HelloResult.VERIFIED,
        check=lambda: HelloAvailability.AVAILABLE,
    )
    controller.request_open()
    assert _wait_until(lambda: window.visible)
    assert len(prompts) == 1

    controller.request_open()
    assert window.visible is True
    assert window.raise_calls == 2
    assert len(prompts) == 1


def test_unavailable_hello_does_not_prompt_and_notifies(qapp):
    window = FakeWindow()
    notifications = []
    verify_calls = []
    controller = PanelAccessController(
        window,
        verify=lambda message: verify_calls.append(message),
        check=lambda: HelloAvailability.NOT_CONFIGURED_FOR_USER,
        notify=notifications.append,
    )
    controller.request_open()
    assert _wait_until(lambda: not controller.is_verifying)
    assert window.visible is False
    assert verify_calls == []
    assert notifications and "Windows Hello" in notifications[0]
    assert "尚未設定" in notifications[0]


def test_failed_verification_notifies_and_keeps_panel_hidden(qapp):
    window = FakeWindow()
    notifications = []
    controller = PanelAccessController(
        window,
        verify=lambda _message: HelloResult.RETRIES_EXHAUSTED,
        check=lambda: HelloAvailability.AVAILABLE,
        notify=notifications.append,
    )
    controller.request_open()
    assert _wait_until(lambda: not controller.is_verifying)
    assert window.visible is False
    assert notifications
    assert "未通過" in notifications[0]


def test_second_open_request_while_prompt_pending_starts_once(qapp):
    window = FakeWindow()
    started = threading.Event()
    release = threading.Event()
    calls = []

    def verify(message):
        calls.append(message)
        started.set()
        release.wait(4.0)
        return HelloResult.VERIFIED

    controller = PanelAccessController(
        window,
        verify=verify,
        check=lambda: HelloAvailability.AVAILABLE,
    )
    controller.request_open()
    assert started.wait(4.0)
    controller.request_open()
    time.sleep(0.05)
    assert len(calls) == 1
    release.set()
    assert _wait_until(lambda: window.visible)
    assert len(calls) == 1
