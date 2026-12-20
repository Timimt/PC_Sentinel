from __future__ import annotations

from pathlib import Path

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QSystemTrayIcon

from event_engine import SentinelState
from tests.helpers import FakeClock
from tests.ui_fakes import FakeBackend, FakeTrayIcon
from tray import STATE_COLORS, TrayController


def _make_controller(tmp_path, *, state=SentinelState.IDLE):
    clock = FakeClock()
    backend = FakeBackend(photos_root=tmp_path / "Photos", state=state)
    icon = FakeTrayIcon()
    opened_urls = []
    controller = TrayController(
        backend,
        clock=clock,
        tray_icon=icon,
        open_url=lambda url: opened_urls.append(url) or True,
    )
    return controller, backend, icon, clock, opened_urls


def test_tray_menu_items_and_state_dependent_text(qapp, tmp_path):
    controller, backend, icon, _clock, _opened = _make_controller(tmp_path)
    try:
        labels = [
            action.text()
            for action in controller.context_menu.actions()
            if not action.isSeparator()
        ]
        assert labels == [
            "啟動哨兵",
            "開啟控制面板",
            "開啟照片資料夾",
            "結束程式",
        ]
        assert icon.visible is True
        assert icon.tooltips[-1].startswith("PC Sentinel")
        assert STATE_COLORS[SentinelState.CAPTURING] == "#e74c3c"
        assert len(set(STATE_COLORS.values())) == 4

        controller.update_state(SentinelState.ARMED)
        assert controller.context_menu.actions()[0].text() == "停止哨兵"
        assert "已啟動" in icon.tooltips[-1]
        controller.update_state(SentinelState.CAPTURING)
        assert "事件進行中" in icon.tooltips[-1]
        assert controller.context_menu.actions()[0].text() == "停止哨兵"
        controller.update_state(SentinelState.IDLE)
        assert controller.context_menu.actions()[0].text() == "啟動哨兵"
    finally:
        controller.shutdown()


def test_single_click_waits_300ms_then_starts_and_stops(qapp, tmp_path):
    controller, backend, icon, _clock, _opened = _make_controller(tmp_path)
    try:
        icon.activated.emit(QSystemTrayIcon.ActivationReason.Trigger)
        assert backend.arm_calls == 0
        QTest.qWait(100)
        assert backend.arm_calls == 0
        QTest.qWait(280)
        assert backend.arm_calls == 1
        assert backend.state is SentinelState.ARMED

        controller.update_state(SentinelState.ARMED)
        icon.activated.emit(QSystemTrayIcon.ActivationReason.Trigger)
        QTest.qWait(350)
        assert backend.stop_calls == 1
        assert backend.state is SentinelState.IDLE
    finally:
        controller.shutdown()


def test_double_click_cancels_pending_single_click_and_opens_panel(qapp, tmp_path):
    controller, backend, icon, _clock, _opened = _make_controller(tmp_path)
    opened = []
    controller.open_panel_requested.connect(lambda: opened.append("panel"))
    try:
        icon.activated.emit(QSystemTrayIcon.ActivationReason.Trigger)
        QTest.qWait(100)
        icon.activated.emit(QSystemTrayIcon.ActivationReason.DoubleClick)
        QTest.qWait(350)
        assert opened == ["panel"]
        assert backend.arm_calls == 0
        assert backend.stop_calls == 0
    finally:
        controller.shutdown()


def test_menu_actions_start_stop_open_panel_folder_and_quit(qapp, tmp_path):
    controller, backend, _icon, _clock, opened_urls = _make_controller(tmp_path)
    opened = []
    quits = []
    controller.open_panel_requested.connect(lambda: opened.append("panel"))
    controller.quit_requested.connect(lambda: quits.append("quit"))
    try:
        actions = [
            action
            for action in controller.context_menu.actions()
            if not action.isSeparator()
        ]
        actions[0].trigger()
        assert backend.arm_calls == 1
        assert backend.state is SentinelState.ARMED
        controller.update_state(SentinelState.ARMED)
        # 狀態列文字在選單開啟前也會同步。
        controller.context_menu.aboutToShow.emit()
        assert actions[0].text() == "停止哨兵"
        actions[0].trigger()
        assert backend.stop_calls == 1
        assert backend.state is SentinelState.IDLE

        actions[1].trigger()
        assert opened == ["panel"]
        actions[2].trigger()
        assert backend.photos_root.is_dir()
        assert len(opened_urls) == 1
        assert Path(opened_urls[0].toLocalFile()) == backend.photos_root
        actions[3].trigger()
        assert quits == ["quit"]
    finally:
        controller.shutdown()


def test_notifications_throttled_same_kind_for_ten_minutes(qapp, tmp_path):
    controller, _backend, icon, clock, _opened = _make_controller(tmp_path)
    try:
        assert controller.notify("event_start", "哨兵偵測到操作，正在拍攝") is True
        assert controller.notify("event_start", "再次") is False
        assert len(icon.messages) == 1
        assert icon.messages[0][1] == "哨兵偵測到操作，正在拍攝"

        assert controller.notify("camera_error", "攝影機目前無法使用") is True
        assert len(icon.messages) == 2

        clock.advance(599.0)
        assert controller.notify("event_start", "尚未滿 10 分鐘") is False
        clock.advance(1.0)
        assert controller.notify("event_start", "已滿 10 分鐘") is True
        assert len(icon.messages) == 3
    finally:
        controller.shutdown()


def test_tray_shutdown_hides_icon_and_stops_pending_click(qapp, tmp_path):
    controller, backend, icon, _clock, _opened = _make_controller(tmp_path)
    icon.activated.emit(QSystemTrayIcon.ActivationReason.Trigger)
    controller.shutdown()
    QTest.qWait(350)
    assert icon.visible is False
    assert backend.arm_calls == 0
