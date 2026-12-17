from __future__ import annotations

from PySide6.QtWidgets import QDialog

from config import ConfigStore
from ui_settings import SettingsDialog


def _config(tmp_path, *, environ=None):
    store = ConfigStore(tmp_path / "PC_Sentinel", environ=environ)
    return store, store.defaults()


def _environment(tmp_path):
    return {
        "OneDrive": str(tmp_path / "OneDrive"),
        "USERPROFILE": str(tmp_path / "home"),
    }


def test_settings_defaults_ranges_and_descriptions(qapp, tmp_path):
    _store, config = _config(tmp_path)
    dialog = SettingsDialog(config, environ=_environment(tmp_path))
    try:
        assert dialog.camera_combo.currentData() == 0
        assert dialog.camera_combo.count() == 4
        assert dialog.capture_interval_spin.minimum() == 5
        assert dialog.capture_interval_spin.maximum() == 60
        assert dialog.capture_interval_spin.value() == 10
        assert dialog.capture_interval_spin.suffix() == " 秒"
        assert dialog.inactivity_timeout_spin.minimum() == 10
        assert dialog.inactivity_timeout_spin.maximum() == 120
        assert dialog.inactivity_timeout_spin.value() == 30
        assert dialog.daily_limit_spin.minimum() == 0
        assert dialog.daily_limit_spin.value() == 1000
        assert dialog.daily_limit_spin.specialValueText() == "不限制"
        retention_values = [
            dialog.retention_combo.itemData(i)
            for i in range(dialog.retention_combo.count())
        ]
        assert retention_values == [30, 90, 180, 0]
        assert dialog.retention_combo.currentData() == 90
        assert dialog.record_title_check.isChecked() is True
        assert dialog.notify_start_check.isChecked() is True
        assert dialog.autostart_check.isChecked() is True
        assert dialog.photos_dir_edit.text() == config.photos_dir
        assert len(dialog.setting_descriptions) == 9
        assert all(text.strip() for text in dialog.setting_descriptions)
        assert "鎖定畫面" in dialog.locked_screen_notice.text()
        assert "安全桌面" in dialog.locked_screen_notice.text()
        assert "無法" in dialog.locked_screen_notice.text()
    finally:
        dialog.deleteLater()


def test_settings_collects_and_saves_all_values(qapp, tmp_path):
    _store, config = _config(tmp_path)
    saved = []
    dialog = SettingsDialog(
        config,
        on_save=lambda new: saved.append(new),
        environ=_environment(tmp_path),
    )
    try:
        dialog.camera_combo.setCurrentIndex(dialog.camera_combo.findData(2))
        dialog.capture_interval_spin.setValue(25)
        dialog.inactivity_timeout_spin.setValue(45)
        dialog.daily_limit_spin.setValue(0)
        dialog.retention_combo.setCurrentIndex(
            dialog.retention_combo.findData(0)
        )
        dialog.record_title_check.setChecked(False)
        dialog.notify_start_check.setChecked(False)
        dialog.autostart_check.setChecked(False)
        photos = tmp_path / "SafePhotos"
        dialog.photos_dir_edit.setText(str(photos))

        dialog.accept()
        assert dialog.result() == QDialog.DialogCode.Accepted
        assert len(saved) == 1
        new = saved[0]
        assert new.camera_index == 2
        assert new.capture_interval_sec == 25
        assert new.inactivity_timeout_sec == 45
        assert new.daily_photo_limit == 0
        assert new.retention_days is None
        assert new.record_window_title is False
        assert new.notify_on_event_start is False
        assert new.autostart is False
        assert new.photos_dir == str(photos)
        assert dialog.saved_config is not None
    finally:
        dialog.deleteLater()


def test_settings_warns_and_requires_confirmation_for_onedrive(qapp, tmp_path):
    _store, config = _config(tmp_path)
    config.photos_dir = str(tmp_path / "OneDrive" / "PC_Sentinel" / "Photos")
    saved = []
    dialog = SettingsDialog(
        config,
        on_save=lambda new: saved.append(new),
        environ=_environment(tmp_path),
    )
    asked = []
    try:
        dialog._confirm_photos_dir = lambda reasons: asked.append(list(reasons)) or False
        dialog.accept()
        assert saved == []
        assert dialog.result() != QDialog.DialogCode.Accepted
        assert len(asked) == 1
        assert any("OneDrive" in reason for reason in asked[0])

        dialog._confirm_photos_dir = lambda reasons: True
        dialog.accept()
        assert len(saved) == 1
        assert dialog.result() == QDialog.DialogCode.Accepted
    finally:
        dialog.deleteLater()


def test_settings_custom_camera_options_and_cancel(qapp, tmp_path):
    _store, config = _config(tmp_path)
    config.camera_index = 2
    saved = []
    dialog = SettingsDialog(
        config,
        on_save=lambda new: saved.append(new),
        camera_options=[(0, "彩色攝影機 A"), (2, "彩色攝影機 B")],
        environ=_environment(tmp_path),
    )
    try:
        assert dialog.camera_combo.count() == 2
        assert dialog.camera_combo.currentText() == "彩色攝影機 B"
        assert dialog.camera_combo.currentData() == 2
        dialog.reject()
        assert saved == []
        assert dialog.result() != QDialog.DialogCode.Accepted
    finally:
        dialog.deleteLater()
