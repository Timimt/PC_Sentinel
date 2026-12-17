"""Phase 4 獨立攝影機測試腳本：開啟、暖機、拍一張、釋放。

執行前必須先提醒使用者「接下來會開啟攝影機」並取得確認。
這個腳本不整合事件引擎、不寫入 SQLite、不改變 Windows 隱私權設定。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from camera import (
    CAPTURE_HEIGHT,
    CAPTURE_WIDTH,
    DEFAULT_CAMERA_INDICES,
    CameraError,
    CameraSession,
)
from clock import SystemClock
from config import app_data_root


def build_argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="PC Sentinel Phase 4 獨立攝影機測試（開啟、暖機、拍一張、釋放）"
    )
    parser.add_argument(
        "--index",
        type=int,
        default=0,
        choices=DEFAULT_CAMERA_INDICES,
        help="攝影機索引 0–3（預設 0；不使用設定檔）",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="照片輸出資料夾（預設 %%LOCALAPPDATA%%\\PC_Sentinel\\Photos\\Phase4_Test）",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_argument_parser().parse_args(argv)
    if args.output_dir is not None:
        output_dir = args.output_dir
    else:
        try:
            output_dir = app_data_root() / "Photos" / "Phase4_Test"
        except RuntimeError as exc:
            print(f"無法取得照片資料夾：{exc}", file=sys.stderr)
            return 2

    print("Phase 4 獨立攝影機測試：只做開啟、暖機、拍一張、釋放。")
    print(f"攝影機索引：{args.index}")
    session = CameraSession(args.index, clock=SystemClock())
    exit_code = 0
    captured = None
    released = False

    try:
        print("正在開啟攝影機（CAP_DSHOW）...")
        session.open()
        print("攝影機已開啟，開始暖機（丟棄前 30 個畫面且至少 1.5 秒）...")
        warmup = session.warm_up()
        print(
            f"暖機完成：丟棄 {warmup.discarded_frames} 個畫面，"
            f"經過 {warmup.elapsed_seconds:.3f} 秒"
        )
        captured = session.capture_photo(output_dir)
        print(f"照片已儲存：{captured.file_path}")
        print(
            f"影像尺寸：{captured.width} x {captured.height}"
            f"（要求 {CAPTURE_WIDTH} x {CAPTURE_HEIGHT}）"
        )
        print(
            f"平均亮度：{captured.brightness:.2f}；"
            f"is_dark={captured.is_dark}；檔案大小：{captured.file_size} bytes"
        )
        if (captured.width, captured.height) != (CAPTURE_WIDTH, CAPTURE_HEIGHT):
            print(
                "備註：此攝影機未套用 1280 x 720；已依使用者 2026-12-17 的確認，"
                "接受這台筆電以原生解析度拍攝，並在文件註明。"
            )
    except CameraError as exc:
        print(f"攝影機測試失敗：{exc}")
        exit_code = 1
    finally:
        try:
            released = session.release()
        except CameraError as exc:
            print(f"釋放攝影機失敗：{exc}")
            released = False
        if released:
            print("攝影機已釋放（isOpened() 確認為 false）。")
        else:
            print("警告：無法確認攝影機已釋放。")

    if not released:
        return 1
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
