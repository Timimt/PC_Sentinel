from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QDate, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QMessageBox

from event_engine import SentinelState
from tests.ui_fakes import FakeBackend
from ui_main import (
    CAMERA_STATUS_DISPLAY,
    END_REASON_DISPLAY,
    STATE_DISPLAY,
    THUMBNAIL_WIDTH,
    MainWindow,
    PhotoPreviewDialog,
    format_display_time,
)


def _make_image(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    image = QImage(640, 360, QImage.Format.Format_RGB32)
    image.fill(QColor("#3080c0"))
    assert image.save(str(path), "PNG")


def _make_backend(tmp_path) -> FakeBackend:
    backend = FakeBackend(photos_root=tmp_path)
    backend.today_events = 3
    backend.today_photos = 7
    backend.events = [
        {
            "event_id": "evt-1",
            "start_time": "2026-12-17T10:00:00.000+08:00",
            "end_time": "2026-12-17T10:00:30.000+08:00",
            "photo_count": 55,
            "camera_status": "ok",
            "end_reason": "inactive_timeout",
            "external_device_input": 0,
            "external_device_activity": 0,
        },
        {
            "event_id": "evt-2",
            "start_time": "2026-12-17T11:00:00.000+08:00",
            "end_time": None,
            "photo_count": 0,
            "camera_status": "failed",
            "end_reason": None,
            "external_device_input": 1,
            "external_device_activity": 1,
        },
    ]
    _make_image(tmp_path / "Photos" / "sample.png")
    backend.photos["evt-1"] = [
        {
            "photo_id": index + 1,
            "event_id": "evt-1",
            "taken_at": f"2026-12-17T10:00:{index:02d}.000+08:00",
            "file_path": "Photos/sample.png",
            "is_dark": 0,
            "file_size": 100,
            "deleted": 0,
        }
        for index in range(55)
    ]
    backend.foreground["evt-1"] = [
        {
            "id": 1,
            "event_id": "evt-1",
            "ts": "2026-12-17T10:00:01.000+08:00",
            "kind": "foreground_change",
            "process_name": "chrome.exe",
            "window_title": "Google Chrome",
        },
        {
            "id": 2,
            "event_id": "evt-1",
            "ts": "2026-12-17T10:00:02.000+08:00",
            "kind": "foreground_change",
            "process_name": "notepad.exe",
            "window_title": None,
        },
    ]
    backend.external_device_activity = [
        {
            "id": 1,
            "event_id": "evt-2",
            "ts": "2026-12-17T11:00:05.000+08:00",
            "kind": "external_device_attached",
            "detail": "USB 隨身碟（USBSTOR）",
        },
        {
            "id": 2,
            "event_id": None,
            "ts": "2026-12-17T12:00:00.000+08:00",
            "kind": "external_device_detached",
            "detail": "滑鼠（Mouse）",
        },
    ]
    return backend


def _show_event_day(window, year=2026, month=12, day=17) -> None:
    """讓日期篩選器指向測試事件所在的日期。"""
    window.delete_date_edit.setDate(QDate(year, month, day))


def test_helpers_map_display_values():
    assert format_display_time("2026-12-17T10:00:00.000+08:00") == (
        "2026-12-17 10:00:00"
    )
    assert format_display_time(None) == "—"
    assert STATE_DISPLAY[SentinelState.CAPTURING].startswith("事件進行中")
    assert CAMERA_STATUS_DISPLAY["ok"] == "正常"
    assert END_REASON_DISPLAY["manual_stop"] == "手動停止"


def test_panel_header_counts_and_event_table(qapp, tmp_path):
    backend = _make_backend(tmp_path)
    window = MainWindow(backend)
    try:
        _show_event_day(window)
        window.refresh()
        assert "待命" in window.state_label.text()
        assert window.toggle_button.text() == "啟動哨兵"
        assert window.today_events_label.text() == "今日事件數：3"
        assert window.today_photos_label.text() == "今日照片數：7"
        assert window.events_table.rowCount() == 2
        headers = [
            window.events_table.horizontalHeaderItem(column).text()
            for column in range(6)
        ]
        assert headers == [
            "開始時間",
            "結束時間",
            "照片數",
            "攝影機狀態",
            "結束原因",
            "外接設備",
        ]
        row0 = [
            window.events_table.item(0, column).text() for column in range(6)
        ]
        assert row0 == [
            "2026-12-17 10:00:00",
            "2026-12-17 10:00:30",
            "55",
            "正常",
            "無輸入逾時",
            "—",
        ]
        row1 = [
            window.events_table.item(1, column).text() for column in range(6)
        ]
        assert row1[1] == "—"
        assert row1[3] == "失敗"
        assert row1[4] == "—"
        assert row1[5] == "有"
        for column in range(6):
            cell = window.events_table.item(1, column)
            assert cell.foreground().color() == QColor(220, 0, 0)
            assert window.events_table.item(0, column).foreground().style() == (
                Qt.BrushStyle.NoBrush
            )
        assert window.external_device_table.rowCount() == 2
        assert window.external_device_table.item(0, 0).text() == (
            "2026-12-17 11:00:05"
        )
        assert window.external_device_table.item(0, 1).text() == "接入"
        assert "USB 隨身碟" in window.external_device_table.item(0, 2).text()
        assert window.external_device_table.item(1, 1).text() == "斷開"
        assert "滑鼠" in window.external_device_table.item(1, 2).text()
        assert "2 筆" in window.external_device_label.text()
        assert window._selected_event_id is None
        assert window.event_detail_title.text() == "請選擇事件"
        assert window.photos_list.count() == 0
        assert window.foreground_table.rowCount() == 0
    finally:
        window.prepare_for_quit()


def test_selecting_event_shows_at_most_50_thumbnails_and_foreground(qapp, tmp_path):
    backend = _make_backend(tmp_path)
    window = MainWindow(backend)
    try:
        _show_event_day(window)
        window.refresh()
        window.events_table.selectRow(0)
        qapp.processEvents()
        assert window._selected_event_id == "evt-1"
        assert window.photos_list.count() == 50
        assert "50" in window.photos_note.text()
        first = window.photos_list.item(0)
        assert first is not None
        assert first.icon().isNull() is False
        assert "2026-12-17 10:00:00" in window.event_detail_title.text()
        assert window.foreground_table.rowCount() == 2
        assert window.foreground_table.item(0, 1).text() == "chrome.exe"
        assert window.foreground_table.item(0, 2).text() == "Google Chrome"
        assert window.foreground_table.item(1, 1).text() == "notepad.exe"
        assert window.foreground_table.item(1, 2).text() == "（未記錄）"
        assert window.foreground_table.item(0, 0).text() == "2026-12-17 10:00:01"

        # refresh 後仍保留同一個選取事件。
        window.refresh()
        assert window.events_table.currentRow() == 0
        assert window._selected_event_id == "evt-1"
        assert window.photos_list.count() == 50
    finally:
        window.prepare_for_quit()


def test_event_list_defaults_to_today_and_filters_by_selected_date(qapp, tmp_path):
    today = QDate.currentDate()
    yesterday = today.addDays(-1)
    empty_day = today.addDays(-2)

    def day_text(qdate: QDate) -> str:
        return f"{qdate.year():04d}-{qdate.month():02d}-{qdate.day():02d}"

    def event_row(event_id: str, qdate: QDate) -> dict:
        day = day_text(qdate)
        return {
            "event_id": event_id,
            "start_time": f"{day}T10:00:00.000+08:00",
            "end_time": f"{day}T10:00:20.000+08:00",
            "photo_count": 1,
            "camera_status": "ok",
            "end_reason": "manual_stop",
        }

    backend = FakeBackend(photos_root=tmp_path)
    backend.events = [
        event_row("evt-today", today),
        event_row("evt-yesterday", yesterday),
    ]
    window = MainWindow(backend)
    try:
        window.refresh()
        assert window.delete_date_edit.date() == today
        assert window.event_date_edit is window.delete_date_edit
        assert window.events_table.rowCount() == 1
        assert day_text(today) in window.events_table.item(0, 0).text()

        window.delete_date_edit.setDate(yesterday)
        qapp.processEvents()
        assert window.events_table.rowCount() == 1
        assert day_text(yesterday) in window.events_table.item(0, 0).text()

        window.today_button.click()
        qapp.processEvents()
        assert window.delete_date_edit.date() == today
        assert window.events_table.rowCount() == 1
        assert day_text(today) in window.events_table.item(0, 0).text()

        window.delete_date_edit.setDate(empty_day)
        qapp.processEvents()
        assert window.events_table.rowCount() == 0
        assert window.event_detail_title.text() == "請選擇事件"
    finally:
        window.prepare_for_quit()


def test_missing_thumbnail_is_placeholder(qapp, tmp_path):
    backend = _make_backend(tmp_path)
    backend.photos["evt-1"] = [
        {
            "photo_id": 1,
            "event_id": "evt-1",
            "taken_at": "2026-12-17T10:00:00.000+08:00",
            "file_path": "Photos/missing.jpg",
            "is_dark": 0,
            "file_size": 100,
        }
    ]
    window = MainWindow(backend)
    try:
        _show_event_day(window)
        window.refresh()
        window.events_table.selectRow(0)
        qapp.processEvents()
        assert window.photos_list.count() == 1
        assert window.photos_list.item(0).text() == "檔案不存在"
        assert "檔案不存在" in window.photos_note.text()
    finally:
        window.prepare_for_quit()


def test_clicking_thumbnail_opens_larger_preview_and_external_photo_app(
    qapp, tmp_path
):
    backend = _make_backend(tmp_path)
    opened_urls = []
    window = MainWindow(
        backend,
        open_url=lambda url: opened_urls.append(url) or True,
    )
    try:
        _show_event_day(window)
        window.refresh()
        window.events_table.selectRow(0)
        qapp.processEvents()
        item = window.photos_list.item(0)
        assert item is not None
        assert item.data(Qt.ItemDataRole.UserRole) == str(
            tmp_path / "Photos" / "sample.png"
        )
        assert "單擊縮圖可放大" in window.photos_label.text()

        window.photos_list.itemClicked.emit(item)
        qapp.processEvents()
        assert len(window._preview_dialogs) == 1
        dialog = next(iter(window._preview_dialogs))
        assert isinstance(dialog, PhotoPreviewDialog)
        assert dialog.file_path == tmp_path / "Photos" / "sample.png"
        assert dialog.image_label.pixmap().isNull() is False
        assert dialog.image_label.pixmap().width() > THUMBNAIL_WIDTH
        assert dialog.open_external_button.text() == "用相片應用程式開啟"

        dialog.open_external_button.click()
        qapp.processEvents()
        assert len(opened_urls) == 1
        assert Path(opened_urls[0].toLocalFile()) == dialog.file_path

        dialog.close_button.click()
        qapp.processEvents()
        assert len(window._preview_dialogs) == 0
    finally:
        window.prepare_for_quit()


def test_toggle_button_arms_and_stops(qapp, tmp_path):
    backend = _make_backend(tmp_path)
    window = MainWindow(backend)
    try:
        window.refresh()
        window.toggle_button.click()
        assert backend.arm_calls == 1
        assert backend.state is SentinelState.ARMED
        assert "已啟動" in window.state_label.text()
        assert window.toggle_button.text() == "停止哨兵"
        window.toggle_button.click()
        assert backend.stop_calls == 1
        assert backend.state is SentinelState.IDLE
        assert "待命" in window.state_label.text()
        assert window.toggle_button.text() == "啟動哨兵"
    finally:
        window.prepare_for_quit()


def test_settings_button_emits_signal(qapp, tmp_path):
    backend = _make_backend(tmp_path)
    window = MainWindow(backend)
    requested = []
    window.settings_requested.connect(lambda: requested.append(True))
    try:
        window.settings_button.click()
        assert requested == [True]
    finally:
        window.prepare_for_quit()


def test_closing_window_only_hides_until_prepare_for_quit(qapp, tmp_path):
    backend = _make_backend(tmp_path)
    window = MainWindow(backend)
    window.show()
    qapp.processEvents()
    assert window.isVisible() is True
    window.close()
    qapp.processEvents()
    assert window.isVisible() is False
    assert backend.stop_calls == 0
    window.show()
    qapp.processEvents()
    assert window.isVisible() is True
    window.prepare_for_quit()
    qapp.processEvents()
    assert window.isVisible() is False


def test_show_and_raise_restores_a_minimized_window(qapp, tmp_path):
    window = MainWindow(_make_backend(tmp_path))
    try:
        window.show()
        qapp.processEvents()
        window.showMinimized()
        qapp.processEvents()
        assert window.isMinimized() is True
        window.show_and_raise()
        qapp.processEvents()
        assert window.isMinimized() is False
        assert window.isVisible() is True
    finally:
        window.prepare_for_quit()


def test_confirm_deletion_requires_two_confirmation_dialogs(
    qapp, tmp_path, monkeypatch
):
    window = MainWindow(_make_backend(tmp_path))
    try:
        calls = []
        answers: dict[str, list] = {}

        def fake_question(*_args, **_kwargs):
            calls.append("question")
            return answers["question"].pop(0)

        def fake_warning(*_args, **_kwargs):
            calls.append("warning")
            return answers["warning"].pop(0)

        monkeypatch.setattr(QMessageBox, "question", staticmethod(fake_question))
        monkeypatch.setattr(QMessageBox, "warning", staticmethod(fake_warning))

        answers = {
            "question": [QMessageBox.StandardButton.Yes],
            "warning": [QMessageBox.StandardButton.Yes],
        }
        assert window._confirm_deletion("刪除全部照片", "將刪除 3 張") is True
        assert calls == ["question", "warning"]

        calls.clear()
        answers = {
            "question": [QMessageBox.StandardButton.Yes],
            "warning": [QMessageBox.StandardButton.No],
        }
        assert window._confirm_deletion("刪除全部照片", "將刪除 3 張") is False
        assert calls == ["question", "warning"]

        calls.clear()
        answers = {
            "question": [QMessageBox.StandardButton.No],
            "warning": [],
        }
        assert window._confirm_deletion("刪除全部照片", "將刪除 3 張") is False
        assert calls == ["question"]
    finally:
        window.prepare_for_quit()


def test_delete_photos_for_selected_date_after_confirmation(
    qapp, tmp_path, monkeypatch
):
    backend = _make_backend(tmp_path)
    window = MainWindow(backend)
    try:
        window.refresh()
        window.delete_date_edit.setDate(QDate(2026, 12, 17))
        confirmations = []
        window._confirm_deletion = (
            lambda title, message: confirmations.append((title, message))
            or True
        )
        infos = []
        monkeypatch.setattr(
            QMessageBox,
            "information",
            staticmethod(lambda *_a, **_k: infos.append(_a[2]) or None),
        )
        assert backend.count_active_photos_for_date("2026-12-17") == 55
        window.delete_day_button.click()
        assert len(confirmations) == 1
        title, message = confirmations[0]
        assert title == "刪除某一天的照片"
        assert "2026-12-17" in message
        assert "55" in message
        assert backend.count_active_photos_for_date("2026-12-17") == 0
        assert infos and "已刪除 55 個照片檔案" in infos[0]
    finally:
        window.prepare_for_quit()


def test_delete_all_photos_after_confirmation(qapp, tmp_path, monkeypatch):
    backend = _make_backend(tmp_path)
    window = MainWindow(backend)
    try:
        window.refresh()
        confirmations = []
        window._confirm_deletion = (
            lambda title, message: confirmations.append((title, message))
            or True
        )
        infos = []
        monkeypatch.setattr(
            QMessageBox,
            "information",
            staticmethod(lambda *_a, **_k: infos.append(_a[2]) or None),
        )
        window.delete_all_button.click()
        assert len(confirmations) == 1
        title, message = confirmations[0]
        assert title == "刪除全部照片"
        assert "55" in message
        assert backend.count_all_active_photos() == 0
        assert infos and "已刪除 55 個照片檔案" in infos[0]
    finally:
        window.prepare_for_quit()


def test_cancel_photo_deletion_keeps_photos(qapp, tmp_path, monkeypatch):
    backend = _make_backend(tmp_path)
    window = MainWindow(backend)
    try:
        window.refresh()
        window._confirm_deletion = lambda _title, _message: False
        called = []
        monkeypatch.setattr(
            QMessageBox,
            "information",
            staticmethod(lambda *_a, **_k: called.append(True) or None),
        )
        window.delete_all_button.click()
        assert backend.count_all_active_photos() == 55
        assert called == []
    finally:
        window.prepare_for_quit()
