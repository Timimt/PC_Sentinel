"""PC Sentinel 設定頁。"""

from __future__ import annotations

import os
from typing import Any, Callable, Mapping, Sequence

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QKeySequenceEdit,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from camera import DEFAULT_CAMERA_INDICES
from config import (
    CAPTURE_INTERVAL_RANGE_SEC,
    INACTIVITY_TIMEOUT_RANGE_SEC,
    AppConfig,
    photos_dir_warning_reasons,
)
from hotkey import normalize_hotkey


class SettingsDialog(QDialog):
    """所有設定集中在一頁；每個設定旁都有一行說明文字。"""

    def __init__(
        self,
        config: AppConfig,
        *,
        on_save: Callable[[AppConfig], Any] | None = None,
        parent: QWidget | None = None,
        camera_options: Sequence[tuple[int, str]] | None = None,
        environ: Mapping[str, str] | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("PC Sentinel 設定")
        self.setModal(True)
        self.resize(980, 700)
        self._on_save = on_save
        self._environ = os.environ if environ is None else environ
        self._setting_descriptions: list[str] = []
        self._saved_config: AppConfig | None = None

        root_layout = QVBoxLayout(self)
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        body = QWidget(scroll)
        grid = QGridLayout(body)
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(10)
        grid.setColumnStretch(2, 1)
        scroll.setWidget(body)
        root_layout.addWidget(scroll)

        # 攝影機
        self.camera_combo = QComboBox(self)
        options = list(
            camera_options
            if camera_options is not None
            else [(i, f"攝影機索引 {i}") for i in DEFAULT_CAMERA_INDICES]
        )
        for index, label in options:
            self.camera_combo.addItem(label, int(index))
        camera_position = self.camera_combo.findData(config.camera_index)
        if camera_position < 0:
            self.camera_combo.addItem(
                f"攝影機索引 {config.camera_index}",
                int(config.camera_index),
            )
            camera_position = self.camera_combo.count() - 1
        self.camera_combo.setCurrentIndex(camera_position)
        self._add_setting(
            grid,
            "攝影機",
            self.camera_combo,
            "選擇要使用的彩色攝影機索引；紅外線攝影機不列入使用。",
        )

        # 拍攝間隔
        self.capture_interval_spin = QSpinBox(self)
        self.capture_interval_spin.setRange(*CAPTURE_INTERVAL_RANGE_SEC)
        self.capture_interval_spin.setSuffix(" 秒")
        self.capture_interval_spin.setValue(config.capture_interval_sec)
        self._add_setting(
            grid,
            "拍攝間隔",
            self.capture_interval_spin,
            "事件期間每隔幾秒拍一張照片（5–60 秒；預設 10 秒）。",
        )

        # 無輸入結束時間
        self.inactivity_timeout_spin = QSpinBox(self)
        self.inactivity_timeout_spin.setRange(*INACTIVITY_TIMEOUT_RANGE_SEC)
        self.inactivity_timeout_spin.setSuffix(" 秒")
        self.inactivity_timeout_spin.setValue(config.inactivity_timeout_sec)
        self._add_setting(
            grid,
            "無輸入結束時間",
            self.inactivity_timeout_spin,
            "連續多久沒有輸入就結束事件（10–120 秒；預設 30 秒）。",
        )

        # 每日照片上限
        self.daily_limit_spin = QSpinBox(self)
        self.daily_limit_spin.setRange(0, 100_000_000)
        self.daily_limit_spin.setSuffix(" 張")
        self.daily_limit_spin.setSpecialValueText("不限制")
        self.daily_limit_spin.setValue(config.daily_photo_limit)
        self._add_setting(
            grid,
            "每日照片上限",
            self.daily_limit_spin,
            "每天 00:00 以本地時間重置；預設 1,000 張，0 表示不限制。",
        )

        # 保存期限
        self.retention_combo = QComboBox(self)
        self.retention_combo.addItem("30 天", 30)
        self.retention_combo.addItem("90 天", 90)
        self.retention_combo.addItem("180 天", 180)
        self.retention_combo.addItem("永久（手動刪除）", 0)
        retention_value = (
            0 if config.retention_days is None else int(config.retention_days)
        )
        if retention_value not in (30, 90, 180, 0):
            retention_value = 90
        self.retention_combo.setCurrentIndex(
            max(0, self.retention_combo.findData(retention_value))
        )
        self._add_setting(
            grid,
            "保存期限",
            self.retention_combo,
            "照片超過期限後會自動清除檔案；事件與活動紀錄保留（預設 90 天）。",
        )

        # 三個開關
        self.record_title_check = QCheckBox("啟用", self)
        self.record_title_check.setChecked(config.record_window_title)
        self._add_setting(
            grid,
            "記錄視窗標題",
            self.record_title_check,
            "前景視窗改變時記錄標題；關閉後只記錄程序名稱（預設開啟）。",
        )

        self.notify_start_check = QCheckBox("啟用", self)
        self.notify_start_check.setChecked(config.notify_on_event_start)
        self._add_setting(
            grid,
            "事件開始時顯示通知",
            self.notify_start_check,
            "偵測到操作、第一張照片拍攝前顯示系統匣通知（預設開啟）。",
        )

        hotkey_widget = QWidget(self)
        hotkey_layout = QHBoxLayout(hotkey_widget)
        hotkey_layout.setContentsMargins(0, 0, 0, 0)
        self.toggle_hotkey_edit = QKeySequenceEdit(hotkey_widget)
        self.toggle_hotkey_edit.setMaximumSequenceLength(1)
        self.toggle_hotkey_edit.setKeySequence(
            QKeySequence.fromString(
                config.toggle_hotkey,
                QKeySequence.SequenceFormat.PortableText,
            )
            if config.toggle_hotkey
            else QKeySequence()
        )
        self.clear_hotkey_button = QPushButton("清除", hotkey_widget)
        self.clear_hotkey_button.clicked.connect(self.toggle_hotkey_edit.clear)
        hotkey_layout.addWidget(self.toggle_hotkey_edit, 1)
        hotkey_layout.addWidget(self.clear_hotkey_button, 0)
        self._add_setting(
            grid,
            "切換哨兵快捷鍵",
            hotkey_widget,
            "快捷鍵：單擊欄位後按下組合鍵，可在任何程式開啟／關閉哨兵；"
            "需含 Ctrl、Alt、Shift 或 Win（F1–F24 可單獨使用）。"
            "按「清除」可停用（預設 Ctrl+Alt+S）；快捷鍵本身的按鍵不計入操作。",
        )

        self.autostart_check = QCheckBox("啟用", self)
        self.autostart_check.setChecked(config.autostart)
        self._add_setting(
            grid,
            "登入後自動常駐",
            self.autostart_check,
            "登入 Windows 後自動常駐系統匣；啟動時仍為待命，不自動監控（預設開啟）。",
        )

        # 照片資料夾
        photos_widget = QWidget(self)
        photos_layout = QHBoxLayout(photos_widget)
        photos_layout.setContentsMargins(0, 0, 0, 0)
        self.photos_dir_edit = QLineEdit(config.photos_dir, photos_widget)
        self.browse_button = QPushButton("瀏覽…", photos_widget)
        self.browse_button.clicked.connect(self._browse_photos_dir)
        photos_layout.addWidget(self.photos_dir_edit, 1)
        photos_layout.addWidget(self.browse_button, 0)
        self._add_setting(
            grid,
            "照片資料夾",
            photos_widget,
            "預設為 %LOCALAPPDATA%\\PC_Sentinel\\Photos；位於 OneDrive、文件、圖片或桌面時會警告並要求確認。",
        )

        grid.setRowStretch(grid.rowCount(), 1)

        self.locked_screen_notice = QLabel(
            "提醒：鎖定畫面與登入畫面使用安全桌面，一般程式無法接收其中的輸入，"
            "也無法拍攝。本程式的保證範圍只限於使用者桌面已解鎖時。",
            self,
        )
        self.locked_screen_notice.setWordWrap(True)
        self.locked_screen_notice.setStyleSheet(
            "color: #8a4b00; padding: 4px;"
        )
        root_layout.addWidget(self.locked_screen_notice)

        self.button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save
            | QDialogButtonBox.StandardButton.Cancel,
            parent=self,
        )
        save_button = self.button_box.button(QDialogButtonBox.StandardButton.Save)
        cancel_button = self.button_box.button(
            QDialogButtonBox.StandardButton.Cancel
        )
        if save_button is not None:
            save_button.setText("儲存")
        if cancel_button is not None:
            cancel_button.setText("取消")
        self.button_box.accepted.connect(self.accept)
        self.button_box.rejected.connect(self.reject)
        root_layout.addWidget(self.button_box)

    @property
    def saved_config(self) -> AppConfig | None:
        return self._saved_config

    @property
    def setting_descriptions(self) -> list[str]:
        return list(self._setting_descriptions)

    def _add_setting(
        self,
        grid: QGridLayout,
        label_text: str,
        widget: QWidget,
        description: str,
    ) -> None:
        row = grid.rowCount()
        label = QLabel(label_text, self)
        label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        self._setting_descriptions.append(description)
        description_label = QLabel(description, self)
        description_label.setWordWrap(True)
        description_label.setStyleSheet("color: #666666;")
        grid.addWidget(label, row, 0)
        grid.addWidget(widget, row, 1)
        grid.addWidget(description_label, row, 2)

    def _browse_photos_dir(self) -> None:
        directory = QFileDialog.getExistingDirectory(
            self,
            "選擇照片資料夾",
            self.photos_dir_edit.text(),
        )
        if directory:
            self.photos_dir_edit.setText(directory)

    def collect_config(self) -> AppConfig:
        retention_data = self.retention_combo.currentData()
        retention_days = (
            None if retention_data in (0, None) else int(retention_data)
        )
        hotkey_text = self.toggle_hotkey_edit.keySequence().toString(
            QKeySequence.SequenceFormat.PortableText
        )
        toggle_hotkey = normalize_hotkey(hotkey_text) or ""
        return AppConfig(
            camera_index=int(self.camera_combo.currentData()),
            capture_interval_sec=int(self.capture_interval_spin.value()),
            inactivity_timeout_sec=int(self.inactivity_timeout_spin.value()),
            daily_photo_limit=int(self.daily_limit_spin.value()),
            retention_days=retention_days,
            record_window_title=self.record_title_check.isChecked(),
            notify_on_event_start=self.notify_start_check.isChecked(),
            toggle_hotkey=toggle_hotkey,
            autostart=self.autostart_check.isChecked(),
            photos_dir=self.photos_dir_edit.text().strip(),
        )

    def _confirm_photos_dir(self, reasons: Sequence[str]) -> bool:
        answer = QMessageBox.warning(
            self,
            "照片資料夾警告",
            "\n".join(reasons) + "\n\n確定要使用這個資料夾嗎？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    def accept(self) -> None:
        try:
            config = self.collect_config()
        except ValueError as exc:
            QMessageBox.warning(
                self,
                "快捷鍵無效",
                str(exc),
            )
            return
        if not config.photos_dir:
            QMessageBox.warning(
                self,
                "設定",
                "請輸入照片資料夾路徑。",
            )
            return
        reasons = photos_dir_warning_reasons(config.photos_dir, self._environ)
        if reasons and not self._confirm_photos_dir(reasons):
            return
        if self._on_save is not None:
            try:
                saved = self._on_save(config)
            except Exception as exc:
                QMessageBox.critical(
                    self,
                    "設定儲存失敗",
                    f"無法儲存設定：{type(exc).__name__}: {exc}",
                )
                return
            if saved is False:
                return
            if isinstance(saved, AppConfig):
                self._saved_config = saved
            else:
                self._saved_config = config
        else:
            self._saved_config = config
        super().accept()
