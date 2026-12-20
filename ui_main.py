"""PC Sentinel 控制面板（精簡版）。"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import QDate, QSignalBlocker, QSize, Qt, QUrl, Signal
from PySide6.QtGui import (
    QBrush,
    QCloseEvent,
    QColor,
    QDesktopServices,
    QIcon,
    QPixmap,
    QShowEvent,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDateEdit,
    QDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from event_engine import SentinelState

THUMBNAIL_WIDTH = 160
THUMBNAIL_HEIGHT = 90
MAX_THUMBNAILS = 50
PREVIEW_MAX_WIDTH = 1200
PREVIEW_MAX_HEIGHT = 760

STATE_DISPLAY = {
    SentinelState.IDLE: "待命（未開啟）",
    SentinelState.ARMED: "已啟動（等待操作）",
    SentinelState.CAPTURING: "事件進行中（攝影機開啟）",
    SentinelState.ERROR: "系統或攝影機錯誤（事件仍記錄）",
}

CAMERA_STATUS_DISPLAY = {
    "ok": "正常",
    "failed": "失敗",
    "unavailable": "未使用",
}

END_REASON_DISPLAY = {
    "inactive_timeout": "無輸入逾時",
    "manual_stop": "手動停止",
    "sleep": "睡眠",
    "crash_recovered": "異常復原",
    "app_exit": "程式結束",
}
EXTERNAL_DEVICE_ACTION_DISPLAY = {
    "external_device_attached": "接入",
    "external_device_detached": "斷開",
    "external_device_input": "輸入",
}
EXTERNAL_DEVICE_ROW_COLOR = QColor(220, 0, 0)


def format_display_time(value: Any) -> str:
    if value is None or value == "":
        return "—"
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    try:
        return datetime.fromisoformat(str(value)).strftime("%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return str(value)


def _event_day_key(value: Any) -> str:
    """事件開始時間的本地日期字串（ISO 前 10 碼），用於日期篩選。"""
    if isinstance(value, datetime):
        return value.date().isoformat()
    return str(value or "")[:10]


def _clock_time(value: Any) -> str:
    if isinstance(value, datetime):
        return value.strftime("%H:%M:%S")
    try:
        return datetime.fromisoformat(str(value)).strftime("%H:%M:%S")
    except (TypeError, ValueError):
        return str(value)


class PhotoPreviewDialog(QDialog):
    """放大顯示單張照片，並可用系統預設的相片應用程式開啟。"""

    def __init__(
        self,
        file_path: str | Path,
        parent: QWidget | None = None,
        *,
        open_url: Any | None = None,
    ) -> None:
        super().__init__(parent)
        self.file_path = Path(file_path)
        self._open_url = open_url or QDesktopServices.openUrl
        self.setWindowTitle("照片預覽")
        layout = QVBoxLayout(self)
        self.title_label = QLabel(self.file_path.name, self)
        self.title_label.setStyleSheet("font-weight: bold;")
        self.title_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        layout.addWidget(self.title_label)

        self.image_label = QLabel(
            "（無法載入照片）" if not self.file_path.is_file() else "",
            self,
        )
        self.image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image_label.setMinimumSize(640, 360)
        self.image_label.setStyleSheet("background: #111111;")
        pixmap = QPixmap(str(self.file_path)) if self.file_path.is_file() else QPixmap()
        if not pixmap.isNull():
            scaled = pixmap.scaled(
                PREVIEW_MAX_WIDTH,
                PREVIEW_MAX_HEIGHT,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            self.image_label.setPixmap(scaled)
            self.resize(
                max(720, scaled.width() + 40),
                scaled.height() + 110,
            )
        else:
            self.resize(760, 480)
        layout.addWidget(self.image_label, 1)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.open_external_button = QPushButton("用相片應用程式開啟", self)
        self.open_external_button.clicked.connect(self._on_open_external_clicked)
        self.close_button = QPushButton("關閉", self)
        self.close_button.clicked.connect(self.close)
        buttons.addWidget(self.open_external_button)
        buttons.addWidget(self.close_button)
        layout.addLayout(buttons)

    def _on_open_external_clicked(self, _checked: bool = False) -> None:
        self.open_external()

    def open_external(self) -> bool:
        """以 QDesktopServices 交給 Windows 預設的相片應用程式開啟。"""
        if not self.file_path.is_file():
            QMessageBox.warning(
                self,
                "照片不存在",
                f"找不到照片檔案：\n{self.file_path}",
            )
            return False
        try:
            opened = bool(
                self._open_url(QUrl.fromLocalFile(str(self.file_path)))
            )
        except Exception as exc:
            QMessageBox.warning(
                self,
                "無法開啟照片",
                f"無法使用相片應用程式開啟：{type(exc).__name__}: {exc}",
            )
            return False
        if not opened:
            QMessageBox.warning(
                self,
                "無法開啟照片",
                "Windows 無法使用預設的相片應用程式開啟這張照片。",
            )
        return opened


class MainWindow(QMainWindow):
    """控制面板；關閉視窗只隱藏，不結束程式。"""

    settings_requested = Signal()

    def __init__(
        self,
        backend: Any,
        parent: QWidget | None = None,
        *,
        open_url: Any | None = None,
    ) -> None:
        super().__init__(parent)
        self._backend = backend
        self._open_url = open_url or QDesktopServices.openUrl
        self._events: list[dict[str, Any]] = []
        self._selected_event_id: str | None = None
        self._preview_dialogs: set[PhotoPreviewDialog] = set()
        self._allow_close = False
        self.setWindowTitle("PC Sentinel 控制面板")
        self.resize(1180, 720)

        central = QWidget(self)
        self.setCentralWidget(central)
        root_layout = QVBoxLayout(central)

        top = QHBoxLayout()
        self.state_label = QLabel("目前狀態：待命（未開啟）", self)
        self.state_label.setStyleSheet("font-weight: bold; font-size: 15px;")
        self.toggle_button = QPushButton("啟動哨兵", self)
        self.toggle_button.setMinimumWidth(110)
        self.toggle_button.clicked.connect(self._on_toggle_clicked)
        self.today_events_label = QLabel("今日事件數：0", self)
        self.today_photos_label = QLabel("今日照片數：0", self)
        self.settings_button = QPushButton("設定…", self)
        self.settings_button.clicked.connect(
            lambda _checked=False: self.settings_requested.emit()
        )
        top.addWidget(self.state_label)
        top.addSpacing(16)
        top.addWidget(self.toggle_button)
        top.addStretch(1)
        top.addWidget(self.today_events_label)
        top.addSpacing(12)
        top.addWidget(self.today_photos_label)
        top.addSpacing(16)
        top.addWidget(self.settings_button)
        root_layout.addLayout(top)

        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        root_layout.addWidget(splitter, 1)

        left = QWidget(splitter)
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)

        event_list_header = QWidget(left)
        event_list_header_layout = QHBoxLayout(event_list_header)
        event_list_header_layout.setContentsMargins(0, 0, 0, 0)
        event_list_header_layout.addWidget(QLabel("事件列表", event_list_header))
        event_list_header_layout.addSpacing(12)
        event_list_header_layout.addWidget(QLabel("日期：", event_list_header))
        self.delete_date_edit = QDateEdit(QDate.currentDate(), event_list_header)
        self.delete_date_edit.setCalendarPopup(True)
        self.delete_date_edit.setDisplayFormat("yyyy-MM-dd")
        self.delete_date_edit.setToolTip(
            "選擇事件列表要顯示的日期（也會用於刪除某一天的照片）"
        )
        self.event_date_edit = self.delete_date_edit
        self.today_button = QPushButton("今天", event_list_header)
        self.today_button.clicked.connect(self._go_to_today)
        event_list_header_layout.addWidget(self.delete_date_edit)
        event_list_header_layout.addWidget(self.today_button)
        event_list_header_layout.addStretch(1)
        left_layout.addWidget(event_list_header)

        self.events_table = QTableWidget(0, 6, left)
        self.events_table.setHorizontalHeaderLabels(
            [
                "開始時間",
                "結束時間",
                "照片數",
                "攝影機狀態",
                "結束原因",
                "外接設備",
            ]
        )
        external_header = self.events_table.horizontalHeaderItem(5)
        if external_header is not None:
            external_header.setToolTip(
                "紅字表示事件期間有外接裝置接入、斷開或新裝置輸入"
            )
        self.events_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.events_table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.events_table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.events_table.verticalHeader().setVisible(False)
        event_header = self.events_table.horizontalHeader()
        event_header.setStretchLastSection(True)
        self.events_table.itemSelectionChanged.connect(
            self._on_event_selection_changed
        )
        left_layout.addWidget(self.events_table, 2)

        self.external_device_label = QLabel("外接設備紀錄（所選日期）", left)
        left_layout.addWidget(self.external_device_label)
        self.external_device_table = QTableWidget(0, 3, left)
        self.external_device_table.setHorizontalHeaderLabels(
            ["時間", "動作", "裝置"]
        )
        self.external_device_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.external_device_table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.external_device_table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.external_device_table.verticalHeader().setVisible(False)
        self.external_device_table.horizontalHeader().setStretchLastSection(True)
        left_layout.addWidget(self.external_device_table, 1)

        photo_management = QHBoxLayout()
        photo_management.addWidget(QLabel("照片管理：", left))
        self.delete_day_button = QPushButton("刪除這一天…", left)
        self.delete_day_button.setToolTip("刪除上方所選日期的照片")
        self.delete_day_button.clicked.connect(self._on_delete_day_clicked)
        self.delete_all_button = QPushButton("刪除全部照片…", left)
        self.delete_all_button.clicked.connect(self._on_delete_all_clicked)
        photo_management.addWidget(self.delete_day_button)
        photo_management.addWidget(self.delete_all_button)
        photo_management.addStretch(1)
        left_layout.addLayout(photo_management)
        splitter.addWidget(left)

        right = QWidget(splitter)
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        self.event_detail_title = QLabel("請選擇事件", right)
        self.event_detail_title.setStyleSheet("font-weight: bold;")
        right_layout.addWidget(self.event_detail_title)

        self.photos_label = QLabel(
            "照片縮圖（最多 50 張；單擊縮圖可放大）",
            right,
        )
        right_layout.addWidget(self.photos_label)
        self.photos_note = QLabel("", right)
        self.photos_note.setStyleSheet("color: #666666;")
        right_layout.addWidget(self.photos_note)
        self.photos_list = QListWidget(right)
        self.photos_list.setViewMode(QListWidget.ViewMode.IconMode)
        self.photos_list.setFlow(QListWidget.Flow.LeftToRight)
        self.photos_list.setWrapping(True)
        self.photos_list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.photos_list.setMovement(QListWidget.Movement.Static)
        self.photos_list.setIconSize(QSize(THUMBNAIL_WIDTH, THUMBNAIL_HEIGHT))
        self.photos_list.setGridSize(
            QSize(THUMBNAIL_WIDTH + 14, THUMBNAIL_HEIGHT + 24)
        )
        self.photos_list.setUniformItemSizes(True)
        self.photos_list.setSpacing(4)
        self.photos_list.setSelectionMode(
            QAbstractItemView.SelectionMode.NoSelection
        )
        self.photos_list.setToolTip(
            "單擊縮圖可放大檢視；在預覽視窗中可選擇用相片應用程式開啟。"
        )
        self.photos_list.itemClicked.connect(self._on_photo_item_clicked)
        right_layout.addWidget(self.photos_list, 1)

        self.foreground_label = QLabel("前景視窗紀錄", right)
        right_layout.addWidget(self.foreground_label)
        self.foreground_table = QTableWidget(0, 3, right)
        self.foreground_table.setHorizontalHeaderLabels(
            ["時間", "程序", "視窗標題"]
        )
        self.foreground_table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.foreground_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.foreground_table.verticalHeader().setVisible(False)
        self.foreground_table.horizontalHeader().setStretchLastSection(True)
        right_layout.addWidget(self.foreground_table, 1)
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 5)
        splitter.setStretchFactor(1, 6)
        self.delete_date_edit.dateChanged.connect(self._on_event_date_changed)

    # ------------------------------------------------------------------
    # 對外操作
    # ------------------------------------------------------------------

    def show_and_raise(self) -> None:
        self.show()
        if self.isMinimized():
            self.showNormal()
        self.raise_()
        self.activateWindow()

    def prepare_for_quit(self) -> None:
        """允許關閉（僅在真正結束程式時呼叫）。"""
        self._allow_close = True
        self.close()

    def refresh(self) -> None:
        """重新載入狀態、今日統計與事件列表，保留目前選取的事件。"""
        self._apply_state(self._backend.state)
        try:
            today_events, today_photos = self._backend.today_counts()
        except Exception:
            today_events, today_photos = 0, 0
        self.today_events_label.setText(f"今日事件數：{today_events}")
        self.today_photos_label.setText(f"今日照片數：{today_photos}")
        try:
            events = list(self._backend.list_events())
        except Exception:
            events = []
        selected_day = self.delete_date_edit.date().toString("yyyy-MM-dd")
        events = [
            event
            for event in events
            if _event_day_key(event.get("start_time")) == selected_day
        ]
        self._populate_events(events)
        self._populate_external_device_activity(selected_day)

    # ------------------------------------------------------------------
    # 狀態與按鈕
    # ------------------------------------------------------------------

    def _apply_state(self, state: SentinelState) -> None:
        try:
            current = (
                state if isinstance(state, SentinelState) else SentinelState(state)
            )
        except ValueError:
            current = SentinelState.IDLE
        self.state_label.setText(
            f"目前狀態：{STATE_DISPLAY.get(current, str(current))}"
        )
        self.toggle_button.setText(
            "啟動哨兵" if current is SentinelState.IDLE else "停止哨兵"
        )

    def _on_toggle_clicked(self, _checked: bool = False) -> None:
        if self._backend.state is SentinelState.IDLE:
            self._backend.arm()
        else:
            self._backend.stop()
        self.refresh()

    def _go_to_today(self, _checked: bool = False) -> None:
        today = QDate.currentDate()
        if self.delete_date_edit.date() == today:
            self.refresh()
        else:
            self.delete_date_edit.setDate(today)

    def _on_event_date_changed(self, _selected: QDate) -> None:
        self.refresh()

    # ------------------------------------------------------------------
    # 照片管理：刪除某一天或全部照片（每次都要二次確認）
    # ------------------------------------------------------------------

    def _confirm_deletion(self, title: str, message: str) -> bool:
        first = QMessageBox.question(
            self,
            title,
            message,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if first != QMessageBox.StandardButton.Yes:
            return False
        second = QMessageBox.warning(
            self,
            f"{title}：最後確認",
            "這是最後確認；照片檔案刪除後無法復原。\n\n" + message,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return second == QMessageBox.StandardButton.Yes

    def _describe_delete_report(self, report: Any) -> str:
        removed = int(getattr(report, "removed_files", 0) or 0)
        marked = int(getattr(report, "marked_deleted", 0) or 0)
        failed = len(getattr(report, "failed", []) or [])
        rejected = len(getattr(report, "rejected", []) or [])
        text = (
            f"已刪除 {removed} 個照片檔案，並標記 {marked} 筆照片紀錄為已刪除。\n"
            "事件與活動紀錄已保留。"
        )
        if failed:
            text += f"\n有 {failed} 張照片刪除失敗，請檢查檔案權限。"
        if rejected:
            text += f"\n有 {rejected} 張照片路徑不安全，已拒絕刪除。"
        return text

    def _on_delete_day_clicked(self, _checked: bool = False) -> None:
        qdate = self.delete_date_edit.date()
        target_date = date(qdate.year(), qdate.month(), qdate.day())
        try:
            count = int(self._backend.count_active_photos_for_date(target_date))
        except Exception as exc:
            QMessageBox.warning(
                self,
                "無法讀取照片數量",
                f"{type(exc).__name__}: {exc}",
            )
            return
        if count <= 0:
            QMessageBox.information(
                self,
                "刪除某一天的照片",
                f"{target_date.isoformat()} 沒有可刪除的照片。",
            )
            return
        message = (
            f"將刪除 {target_date.isoformat()} 的 {count} 張照片檔案。\n"
            "事件與活動紀錄會保留。"
        )
        if not self._confirm_deletion("刪除某一天的照片", message):
            return
        try:
            report = self._backend.delete_photos_for_date(target_date)
        except Exception as exc:
            QMessageBox.warning(
                self,
                "照片刪除失敗",
                f"{type(exc).__name__}: {exc}",
            )
            return
        QMessageBox.information(
            self,
            "照片刪除完成",
            self._describe_delete_report(report),
        )
        self.refresh()

    def _on_delete_all_clicked(self, _checked: bool = False) -> None:
        try:
            count = int(self._backend.count_all_active_photos())
        except Exception as exc:
            QMessageBox.warning(
                self,
                "無法讀取照片數量",
                f"{type(exc).__name__}: {exc}",
            )
            return
        if count <= 0:
            QMessageBox.information(
                self,
                "刪除全部照片",
                "目前沒有可刪除的照片。",
            )
            return
        message = (
            f"將刪除全部 {count} 張照片檔案。\n事件與活動紀錄會保留。"
        )
        if not self._confirm_deletion("刪除全部照片", message):
            return
        try:
            report = self._backend.delete_all_photos()
        except Exception as exc:
            QMessageBox.warning(
                self,
                "照片刪除失敗",
                f"{type(exc).__name__}: {exc}",
            )
            return
        QMessageBox.information(
            self,
            "照片刪除完成",
            self._describe_delete_report(report),
        )
        self.refresh()

    # ------------------------------------------------------------------
    # 事件列表
    # ------------------------------------------------------------------

    def _populate_events(self, events: list[dict[str, Any]]) -> None:
        selected_id = self._selected_event_id
        self._events = list(events)
        selected_row: int | None = None
        table = self.events_table
        blocker = QSignalBlocker(table)
        try:
            table.setRowCount(0)
            for row, event in enumerate(self._events):
                table.insertRow(row)
                external_activity = bool(event.get("external_device_activity"))
                values = [
                    format_display_time(event.get("start_time")),
                    format_display_time(event.get("end_time")),
                    str(event.get("photo_count", 0)),
                    CAMERA_STATUS_DISPLAY.get(
                        event.get("camera_status"), str(event.get("camera_status", ""))
                    ),
                    END_REASON_DISPLAY.get(
                        event.get("end_reason"), str(event.get("end_reason") or "—")
                    ),
                    "有" if external_activity else "—",
                ]
                for column, text in enumerate(values):
                    item = QTableWidgetItem(text)
                    if column in (0, 1, 2):
                        item.setTextAlignment(
                            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
                        )
                    if column == 0:
                        item.setData(
                            Qt.ItemDataRole.UserRole, event.get("event_id")
                        )
                    if external_activity:
                        item.setForeground(QBrush(EXTERNAL_DEVICE_ROW_COLOR))
                        if column == 5:
                            item.setToolTip(
                                "此事件期間有外接裝置接入、斷開或新裝置輸入"
                            )
                    table.setItem(row, column, item)
                if event.get("event_id") == selected_id:
                    selected_row = row
            # 依實際字型寬度設定欄寬，避免高 DPI 下時間欄被省略。
            metrics = table.fontMetrics()
            for column in range(table.columnCount()):
                header_item = table.horizontalHeaderItem(column)
                widest = metrics.horizontalAdvance(
                    header_item.text() if header_item is not None else ""
                )
                for row in range(table.rowCount()):
                    cell = table.item(row, column)
                    if cell is not None:
                        widest = max(widest, metrics.horizontalAdvance(cell.text()))
                table.setColumnWidth(column, widest + 28)
            if selected_row is not None:
                table.selectRow(selected_row)
                table.setCurrentCell(selected_row, 0)
            else:
                table.clearSelection()
                selected_id = None
        finally:
            del blocker

        self._selected_event_id = selected_id
        if selected_id is not None:
            self._load_event_detail(selected_id)
        else:
            self._clear_detail()

    def _populate_external_device_activity(self, selected_day: str) -> None:
        try:
            activities = list(
                self._backend.list_external_device_activity(selected_day)
            )
        except Exception:
            activities = []
        table = self.external_device_table
        blocker = QSignalBlocker(table)
        try:
            table.setRowCount(len(activities))
            for row, activity in enumerate(activities):
                kind = str(activity.get("kind") or "")
                values = [
                    format_display_time(activity.get("ts")),
                    EXTERNAL_DEVICE_ACTION_DISPLAY.get(kind, kind or "—"),
                    activity.get("detail") or "（未記錄裝置）",
                ]
                for column, text in enumerate(values):
                    table.setItem(row, column, QTableWidgetItem(str(text)))
            metrics = table.fontMetrics()
            for column in range(table.columnCount()):
                header_item = table.horizontalHeaderItem(column)
                widest = metrics.horizontalAdvance(
                    header_item.text() if header_item is not None else ""
                )
                for row in range(table.rowCount()):
                    cell = table.item(row, column)
                    if cell is not None:
                        widest = max(widest, metrics.horizontalAdvance(cell.text()))
                table.setColumnWidth(column, widest + 28)
        finally:
            del blocker
        self.external_device_label.setText(
            f"外接設備紀錄（所選日期，{len(activities)} 筆）"
        )

    def _on_event_selection_changed(self) -> None:
        row = self.events_table.currentRow()
        if row < 0:
            selected_rows = self.events_table.selectionModel().selectedRows()
            if selected_rows:
                row = selected_rows[0].row()
        if row < 0 or row >= len(self._events):
            self._selected_event_id = None
            self._clear_detail()
            return
        event_id = str(self._events[row].get("event_id"))
        self._selected_event_id = event_id
        self._load_event_detail(event_id)

    # ------------------------------------------------------------------
    # 事件明細：照片縮圖與前景視窗
    # ------------------------------------------------------------------

    def _load_event_detail(self, event_id: str) -> None:
        selected_event = next(
            (e for e in self._events if e.get("event_id") == event_id),
            None,
        )
        title_text = (
            format_display_time(selected_event.get("start_time"))
            if selected_event is not None
            else event_id
        )
        self.event_detail_title.setText(f"事件明細：{title_text}")
        try:
            photos = list(self._backend.list_photos(event_id, limit=MAX_THUMBNAILS))
        except Exception:
            photos = []
        photos = photos[:MAX_THUMBNAILS]
        self.photos_list.clear()
        missing = 0
        for photo in photos:
            file_path = photo.get("file_path")
            resolved: Path | None = None
            try:
                resolved = self._backend.resolve_photo_path(file_path)
                pixmap = QPixmap(str(resolved))
            except Exception:
                pixmap = QPixmap()
            if pixmap.isNull():
                missing += 1
                missing_item = QListWidgetItem("檔案不存在")
                missing_item.setToolTip(
                    str(resolved) if resolved is not None else str(file_path or "")
                )
                self.photos_list.addItem(missing_item)
                continue
            pixmap = pixmap.scaled(
                THUMBNAIL_WIDTH,
                THUMBNAIL_HEIGHT,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            item = QListWidgetItem(
                QIcon(pixmap),
                _clock_time(photo.get("taken_at")),
            )
            item.setToolTip(
                f"{format_display_time(photo.get('taken_at'))}\n{file_path}"
            )
            item.setData(Qt.ItemDataRole.UserRole, str(resolved))
            self.photos_list.addItem(item)
        self.photos_note.setText(
            f"顯示 {len(photos)} 張（最多 {MAX_THUMBNAILS} 張）"
            + (f"；{missing} 個檔案不存在" if missing else "")
        )

        try:
            foreground = list(self._backend.list_foreground_activity(event_id))
        except Exception:
            foreground = []
        table = self.foreground_table
        table.setRowCount(len(foreground))
        for row, activity in enumerate(foreground):
            title = activity.get("window_title")
            values = [
                format_display_time(activity.get("ts")),
                activity.get("process_name") or "（未知）",
                title if title is not None else "（未記錄）",
            ]
            for column, text in enumerate(values):
                table.setItem(row, column, QTableWidgetItem(str(text)))
        metrics = table.fontMetrics()
        for column in range(table.columnCount()):
            header_item = table.horizontalHeaderItem(column)
            widest = metrics.horizontalAdvance(
                header_item.text() if header_item is not None else ""
            )
            for row in range(table.rowCount()):
                cell = table.item(row, column)
                if cell is not None:
                    widest = max(widest, metrics.horizontalAdvance(cell.text()))
            table.setColumnWidth(column, widest + 28)

    def _on_photo_item_clicked(self, item: QListWidgetItem | None) -> None:
        if item is None:
            return
        file_path = item.data(Qt.ItemDataRole.UserRole)
        if not file_path:
            return
        dialog = PhotoPreviewDialog(
            str(file_path),
            self,
            open_url=self._open_url,
        )
        self._preview_dialogs.add(dialog)
        dialog.finished.connect(
            lambda _result, current=dialog: self._preview_dialogs.discard(current)
        )
        # 非同步的視窗模態開啟，不阻塞事件迴圈。
        dialog.open()

    def _clear_detail(self) -> None:
        self.event_detail_title.setText("請選擇事件")
        self.photos_list.clear()
        self.photos_note.setText("")
        self.foreground_table.setRowCount(0)

    # ------------------------------------------------------------------
    # Qt 事件
    # ------------------------------------------------------------------

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self.refresh()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._allow_close:
            event.accept()
            return
        event.ignore()
        self.hide()
