"""PC Sentinel 程式進入點：Qt、背景執行期、系統匣、控制面板與開機常駐。"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

# 以系統 Python 啟動時（例如 Startup 捷徑），仍可載入專案虛擬環境的套件。
_PROJECT_ROOT = Path(__file__).resolve().parent
_VENV_SITE_PACKAGES = _PROJECT_ROOT / ".venv" / "Lib" / "site-packages"
if _VENV_SITE_PACKAGES.is_dir() and str(_VENV_SITE_PACKAGES) not in sys.path:
    sys.path.insert(0, str(_VENV_SITE_PACKAGES))

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from autostart import sync_autostart
from config import ConfigStore, photos_dir_warning_reasons
from event_engine import SentinelState
from runtime import SentinelRuntime
from single_instance import SingleInstanceGuard, request_existing_instance
from tray import TrayController, make_state_icon
from ui_auth import PanelAccessController
from ui_main import MainWindow
from ui_settings import SettingsDialog

logger = logging.getLogger("pc_sentinel")


class RuntimeBridge(QObject):
    """把背景執行緒的回呼轉成 Qt 訊號（AutoConnection 會排進主執行緒）。"""

    state_changed = Signal(object)
    data_changed = Signal()
    notified = Signal(str, str)
    error = Signal(str)
    show_panel_requested = Signal()


def configure_logging(root_dir: Path) -> Path:
    """設定 application.log（UTF-8）；不記錄視窗標題或按鍵內容。"""
    log_dir = Path(root_dir) / "Logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / "application.log"
    handler = logging.FileHandler(log_path, encoding="utf-8")
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    )
    logger.setLevel(logging.INFO)
    logger.addHandler(handler)
    logger.propagate = False
    return log_path


def build_argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="PC Sentinel Windows 11 哨兵程式")
    parser.add_argument(
        "--background",
        action="store_true",
        help="只顯示系統匣圖示，不自動開啟控制面板",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """單一實例入口；第二次啟動只請既有實例顯示控制面板。"""
    arguments = list(sys.argv if argv is None else argv)
    parser = build_argument_parser()
    parsed, qt_arguments = parser.parse_known_args(arguments[1:])
    guard = SingleInstanceGuard()
    if not guard.acquire():
        request_existing_instance()
        return 0
    try:
        return _run_application(arguments, parsed, qt_arguments)
    finally:
        guard.close()


def _run_application(
    arguments: list[str],
    parsed: argparse.Namespace,
    qt_arguments: list[str],
) -> int:

    app = QApplication.instance()
    if app is None:
        app = QApplication([arguments[0] if arguments else "pc_sentinel", *qt_arguments])
    app.setApplicationName("PC Sentinel")
    app.setQuitOnLastWindowClosed(False)

    try:
        config_store = ConfigStore()
        config = config_store.load_or_create()
    except Exception as exc:
        QMessageBox.critical(
            None,
            "PC Sentinel 啟動失敗",
            f"無法載入設定：{type(exc).__name__}: {exc}",
        )
        return 1

    try:
        configure_logging(config_store.root_dir)
    except Exception:
        # 即使不能寫 log 也盡量讓程式啟動；後續錯誤仍可從系統匣通知看到。
        logging.basicConfig(level=logging.INFO)
    logger.info("PC Sentinel 啟動（background=%s）", parsed.background)

    bridge = RuntimeBridge()
    runtime = SentinelRuntime(
        config_store,
        config,
        on_state_changed=bridge.state_changed.emit,
        on_data_changed=bridge.data_changed.emit,
        on_notify=bridge.notified.emit,
        on_error=bridge.error.emit,
        on_show_panel_requested=bridge.show_panel_requested.emit,
    )

    try:
        window = MainWindow(runtime)
        app.setWindowIcon(make_state_icon(SentinelState.IDLE))
        tray = TrayController(runtime)
    except Exception as exc:
        logger.exception("介面建立失敗")
        QMessageBox.critical(
            None,
            "PC Sentinel 啟動失敗",
            f"無法建立系統匣或控制面板：{type(exc).__name__}: {exc}",
        )
        try:
            runtime.shutdown()
        except Exception:
            logger.exception("關閉執行期失敗")
        return 1

    shutting_down = {"started": False}

    def handle_error(message: str) -> None:
        logger.error("執行期錯誤：%s", message)
        tray.notify("app_error", f"發生錯誤：{message}")

    def notify_panel_access(message: str) -> None:
        tray.notify("panel_auth", message)

    panel_access = PanelAccessController(
        window,
        notify=notify_panel_access,
        parent=window,
    )

    bridge.state_changed.connect(tray.update_state)
    bridge.state_changed.connect(lambda _state: window.refresh())
    bridge.data_changed.connect(window.refresh)
    bridge.notified.connect(tray.notify)
    bridge.error.connect(handle_error)
    bridge.show_panel_requested.connect(panel_access.request_open)

    def sync_autostart_setting(
        enabled: bool,
        *,
        force: bool = False,
        notify_with_dialog: bool = False,
    ) -> None:
        try:
            changed = sync_autostart(enabled, force=force)
            if changed:
                logger.info(
                    "開機常駐 Startup 捷徑已同步（enabled=%s）",
                    enabled,
                )
        except Exception as exc:
            logger.exception("同步開機常駐設定失敗")
            message = f"無法更新開機常駐捷徑：{type(exc).__name__}: {exc}"
            if notify_with_dialog:
                QMessageBox.warning(
                    window,
                    "無法更新開機常駐",
                    message,
                )
            else:
                tray.notify("app_error", message)

    def open_settings() -> None:
        dialog = SettingsDialog(
            runtime.get_config(),
            on_save=runtime.apply_config,
            parent=window,
            environ=os.environ,
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            logger.info("設定已儲存")
            sync_autostart_setting(
                runtime.get_config().autostart,
                force=True,
                notify_with_dialog=True,
            )
            window.refresh()

    window.settings_requested.connect(open_settings)

    def shutdown_runtime_once() -> None:
        if shutting_down["started"]:
            return
        shutting_down["started"] = True
        try:
            runtime.shutdown()
        except Exception:
            logger.exception("關閉執行期失敗")

    def request_quit() -> None:
        if shutting_down["started"]:
            return
        if runtime.state is not SentinelState.IDLE:
            answer = QMessageBox.question(
                window if window.isVisible() else None,
                "結束 PC Sentinel",
                "哨兵目前仍在運作中。確定要結束程式嗎？\n"
                "進行中的事件會以「程式結束」收尾。",
                QMessageBox.StandardButton.Yes
                | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        tray.shutdown()
        window.prepare_for_quit()
        shutdown_runtime_once()
        app.quit()

    tray.quit_requested.connect(request_quit)
    tray.open_panel_requested.connect(panel_access.request_open)
    app.aboutToQuit.connect(shutdown_runtime_once)

    # 先接好 Qt 訊號再啟動執行期，才知道啟動時發生的異常復原／磁碟不足通知。
    try:
        runtime.start()
    except Exception as exc:
        logger.exception("執行期啟動失敗")
        tray.shutdown()
        window.prepare_for_quit()
        QMessageBox.critical(
            None,
            "PC Sentinel 啟動失敗",
            f"無法啟動背景服務：{type(exc).__name__}: {exc}",
        )
        return 1

    if not parsed.background:
        panel_access.request_open()

    def show_startup_photos_warning() -> None:
        try:
            reasons = photos_dir_warning_reasons(runtime.get_config().photos_dir)
        except Exception:
            return
        if not reasons:
            return
        QMessageBox.warning(
            window if window.isVisible() else None,
            "照片資料夾警告",
            "\n".join(reasons) + "\n\n如需更換照片資料夾，請開啟控制面板的「設定」。",
        )

    QTimer.singleShot(0, show_startup_photos_warning)
    QTimer.singleShot(
        0,
        lambda: sync_autostart_setting(
            runtime.get_config().autostart,
            force=True,
        ),
    )
    try:
        exit_code = app.exec()
    finally:
        tray.shutdown()
        shutdown_runtime_once()
        logger.info("PC Sentinel 結束")
    return int(exit_code)


if __name__ == "__main__":
    raise SystemExit(main())
