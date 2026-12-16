"""Phase 3 診斷程式：只監聽 Raw Input 與前景視窗，不開啟攝影機。

* 有效的輸入種類會彙整後寫入 phase3_probe.log（不記按鍵值、座標、按鈕）。
* 前景視窗的程序名稱寫入 probe log；視窗標題只寫入 SQLite 的
  activity_log（kind=foreground_change、detail=phase3_probe）。
* 這個程式不是正式主程式，只用於 Phase 3 的手動驗證。

注意：本機驗證發現，若 Python 程序以低完整性（Low Integrity）執行，
Windows 不會送達 WM_INPUT。請以一般使用者權限（Medium Integrity）
執行，例如正常桌面登入後的 PowerShell；不要用 DSH 沙箱內被標為
Low Mandatory Level 的 .venv Python 來做 Raw Input 手動測試。
"""

from __future__ import annotations

import argparse
import queue
import sys
import threading
import time
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

from config import app_data_root
from foreground import ForegroundChange, ForegroundWatcher
from raw_input import (
    RawInputEvent,
    RawInputKind,
    RawInputWindow,
    get_registered_raw_input_devices,
    run_message_loop,
)
from storage import Storage


EventItem = tuple[str, Any, float]  # (種類, 內容, 收到事件的 monotonic 秒數)


class Win32MessageThread(threading.Thread):
    """執行緒 B 的 Phase 3 版本：只把事件放進 queue，不做其他工作。"""

    def __init__(self, events: "queue.Queue[EventItem]") -> None:
        super().__init__(name="PC-Sentinel-Win32-Phase3", daemon=True)
        self._events = events
        self.ready = threading.Event()
        self.startup_error: BaseException | None = None
        self.window: RawInputWindow | None = None
        self.watcher: ForegroundWatcher | None = None

    def _on_input(self, event: RawInputEvent) -> None:
        self._events.put(("input", event, time.monotonic()))

    def _on_foreground(self, change: ForegroundChange) -> None:
        self._events.put(("foreground", change, time.monotonic()))

    def _on_error(self, message: str) -> None:
        self._events.put(("error", message, time.monotonic()))

    def run(self) -> None:
        try:
            self.window = RawInputWindow(self._on_input, self._on_error)
            self.window.create()
            self.watcher = ForegroundWatcher(self._on_foreground, self._on_error)
            self.watcher.start()
        except BaseException as exc:
            self.startup_error = exc
            self._cleanup()
            self.ready.set()
            return

        self.ready.set()
        try:
            run_message_loop()
        except BaseException as exc:
            self._on_error(f"訊息迴圈結束：{type(exc).__name__}: {exc}")
        finally:
            self._cleanup()

    def _cleanup(self) -> None:
        if self.watcher is not None:
            try:
                self.watcher.stop()
            except Exception as exc:
                self._on_error(f"停止前景監聽失敗：{type(exc).__name__}: {exc}")
        if self.window is not None:
            try:
                self.window.destroy()
            except Exception as exc:
                self._on_error(f"關閉 Raw Input 視窗失敗：{type(exc).__name__}: {exc}")

    def request_close(self) -> bool:
        window = self.window
        if window is None:
            return False
        return window.request_close()


class ProbeLog:
    """UTF-8 診斷 log；不把視窗標題或按鍵資訊交給這個類別。"""

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._handle = open(path, "w", encoding="utf-8", newline="\n")

    def write(self, message: str) -> None:
        stamp = datetime.now().astimezone().isoformat(timespec="milliseconds")
        line = f"{stamp} {message}"
        self._handle.write(line + "\n")
        self._handle.flush()
        print(line, flush=True)

    def close(self) -> None:
        self._handle.close()


def run_probe(
    *,
    duration: float,
    log_path: Path,
    db_path: Path,
) -> int:
    probe_log = ProbeLog(log_path)
    storage: Storage | None = None
    message_thread: Win32MessageThread | None = None
    events: "queue.Queue[EventItem]" = queue.Queue()
    errors = 0
    foreground_recorded = 0
    foreground_skipped = 0
    pending: Counter[str] = Counter()

    try:
        storage = Storage(db_path)
        message_thread = Win32MessageThread(events)
        message_thread.start()
        if not message_thread.ready.wait(timeout=10.0):
            probe_log.write("probe_startup_failed reason=Win32 訊息執行緒啟動逾時")
            return 2
        if message_thread.startup_error is not None:
            probe_log.write(
                "probe_startup_failed reason="
                f"{type(message_thread.startup_error).__name__}: "
                f"{message_thread.startup_error}"
            )
            return 2

        probe_log.write(
            "probe_started camera=off (本診斷程式不開啟攝影機；"
            f"log={log_path} db={db_path})"
        )
        try:
            registered = get_registered_raw_input_devices()
            probe_log.write(f"raw_input_registration devices={registered}")
        except Exception as exc:
            errors += 1
            probe_log.write(
                f"probe_error 查詢 Raw Input 註冊失敗：{type(exc).__name__}: {exc}"
            )

        last_flush = time.monotonic()
        last_raw_diagnostics: dict[str, int] | None = None
        last_foreground_hwnd: int | None = None
        last_foreground_recorded_mono: float | None = None
        started = time.monotonic()
        deadline = started + duration if duration > 0 else None

        def flush_inputs() -> None:
            nonlocal pending, last_flush, last_raw_diagnostics
            if pending:
                probe_log.write(
                    "input_summary "
                    f"key_down={pending.get('key_down', 0)} "
                    f"mouse_click={pending.get('mouse_click', 0)} "
                    f"mouse_move={pending.get('mouse_move', 0)} "
                    f"mouse_wheel={pending.get('mouse_wheel', 0)}"
                )
            window = message_thread.window if message_thread is not None else None
            if window is not None:
                diagnostics = window.diagnostics()
                if diagnostics != last_raw_diagnostics:
                    last_raw_diagnostics = diagnostics
                    probe_log.write(
                        "raw_input_diag "
                        f"wm_input_messages={diagnostics.get('wm_input_messages', 0)} "
                        f"raw_events_emitted={diagnostics.get('raw_events_emitted', 0)}"
                    )
            pending = Counter()
            last_flush = time.monotonic()

        while True:
            now = time.monotonic()
            if deadline is not None and now >= deadline:
                break
            timeout = 0.1 if deadline is None else min(0.1, max(0.0, deadline - now))
            try:
                category, payload, received_mono = events.get(timeout=timeout)
            except queue.Empty:
                if now - last_flush >= 1.0:
                    flush_inputs()
                continue

            if category == "input":
                pending[payload.kind.value] += 1
            elif category == "foreground":
                change: ForegroundChange = payload
                is_duplicate = (
                    last_foreground_hwnd == change.hwnd
                    and last_foreground_recorded_mono is not None
                    and (received_mono - last_foreground_recorded_mono) < 1.0
                )
                if is_duplicate:
                    foreground_skipped += 1
                else:
                    last_foreground_hwnd = change.hwnd
                    last_foreground_recorded_mono = received_mono
                    try:
                        assert storage is not None
                        activity_id = storage.add_activity(
                            datetime.now().astimezone(),
                            "foreground_change",
                            event_id=None,
                            process_name=change.process_name,
                            window_title=change.window_title,
                            detail="phase3_probe",
                        )
                        foreground_recorded += 1
                        probe_log.write(
                            "foreground_change "
                            f"process={change.process_name or '(unknown)'} "
                            f"activity_id={activity_id} "
                            "title=written_to_activity_log"
                        )
                    except Exception as exc:
                        errors += 1
                        probe_log.write(
                            "foreground_record_failed "
                            f"error={type(exc).__name__}: {exc}"
                        )
            elif category == "error":
                errors += 1
                probe_log.write(f"probe_error {payload}")
            else:
                errors += 1
                probe_log.write(f"probe_error unknown_event_category={category}")

            if time.monotonic() - last_flush >= 1.0:
                flush_inputs()

        flush_inputs()
    except KeyboardInterrupt:
        try:
            probe_log.write("probe_interrupted")
        except Exception:
            pass
    except Exception as exc:
        errors += 1
        try:
            probe_log.write(
                f"probe_fatal error={type(exc).__name__}: {exc}"
            )
        except Exception:
            pass
        return 1
    finally:
        if message_thread is not None:
            try:
                message_thread.request_close()
            except Exception:
                pass
            message_thread.join(timeout=5.0)
            if message_thread.is_alive():
                errors += 1
                try:
                    probe_log.write("probe_error 訊息執行緒未能在 5 秒內結束")
                except Exception:
                    pass
            else:
                # 把關閉階段可能產生的事件也計入；不影響計數正確性。
                while True:
                    try:
                        category, payload, _ = events.get_nowait()
                    except queue.Empty:
                        break
                    if category == "error":
                        errors += 1
                        probe_log.write(f"probe_error {payload}")
                    elif category == "input":
                        # 關閉前最後一刻的輸入，計入統計。
                        pending[payload.kind.value] += 1
        try:
            if pending:
                probe_log.write(
                    "input_summary_final "
                    f"key_down={pending.get('key_down', 0)} "
                    f"mouse_click={pending.get('mouse_click', 0)} "
                    f"mouse_move={pending.get('mouse_move', 0)} "
                    f"mouse_wheel={pending.get('mouse_wheel', 0)}"
                )
        except Exception:
            pass
        if storage is not None:
            try:
                storage.close()
            except Exception as exc:
                errors += 1
                try:
                    probe_log.write(
                        f"probe_error 關閉資料庫失敗：{type(exc).__name__}: {exc}"
                    )
                except Exception:
                    pass
        try:
            probe_log.write(
                "probe_stopped "
                f"foreground_recorded={foreground_recorded} "
                f"foreground_duplicate_skipped={foreground_skipped} "
                f"errors={errors}"
            )
            probe_log.close()
        except Exception:
            pass

    return 0 if errors == 0 else 1


def build_argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="PC Sentinel Phase 3 診斷程式（不開啟攝影機）"
    )
    parser.add_argument(
        "--duration",
        type=float,
        default=600.0,
        help="執行秒數；0 表示執行到按下 Ctrl+C（預設 600 秒）",
    )
    parser.add_argument(
        "--log",
        type=Path,
        default=None,
        help="probe log 路徑（預設 %%LOCALAPPDATA%%\\PC_Sentinel\\Logs\\phase3_probe.log）",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=None,
        help="activity_log 資料庫路徑（預設 %%LOCALAPPDATA%%\\PC_Sentinel\\Database\\sentinel.db）",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_argument_parser()
    args = parser.parse_args(argv)
    if args.duration < 0:
        parser.error("--duration 不可為負數")

    try:
        root = app_data_root()
    except RuntimeError as exc:
        print(f"無法取得資料根目錄：{exc}", file=sys.stderr)
        return 2

    log_path = args.log if args.log is not None else root / "Logs" / "phase3_probe.log"
    db_path = (
        args.db
        if args.db is not None
        else root / "Database" / "sentinel.db"
    )
    return run_probe(duration=args.duration, log_path=log_path, db_path=db_path)


if __name__ == "__main__":
    raise SystemExit(main())
