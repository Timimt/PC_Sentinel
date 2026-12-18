"""以 PyInstaller 建立 Windows x64 的 onedir 可攜式版本並壓成 ZIP。

使用方式：
    .\\.venv\\Scripts\\python.exe -m pip install -r requirements-build.txt
    .\\.venv\\Scripts\\python.exe build_windows.py

產物：
    dist\\PC Sentinel\\PC Sentinel.exe 及相依檔案
    dist\\PC_Sentinel-Windows-x64-portable.zip
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist"
BUILD = ROOT / ".build" / "pyinstaller"
APP_NAME = "PC Sentinel"
ZIP_NAME = "PC_Sentinel-Windows-x64-portable.zip"

USAGE_TEXT = """PC Sentinel 可攜式版（Windows 11 x64）

1. 請先將整個壓縮檔解壓縮到任意資料夾（不要在 ZIP 內直接執行）。
2. 雙擊「PC Sentinel.exe」啟動；不需要安裝 Python。
3. 這個版本沒有數位簽章，若 Windows SmartScreen 出現提示，請選
   「更多資訊」→「仍要執行」。
4. 首次啟動後可在「設定」中調整選項；預設會在目前使用者的 Startup
   資料夾建立 PC Sentinel.lnk，下次登入時自動常駐系統匣。
5. 如果之後移動了整個資料夾的位置，請手動執行一次 PC Sentinel.exe，
   它會自動更新 Startup 捷徑。
6. 設定、SQLite、照片與日誌都在 %LOCALAPPDATA%\\PC_Sentinel。
7. 若攝影機無法使用，請確認 Windows 隱私權設定允許桌面應用程式使用
   攝影機，且攝影機沒有被其他程式占用。
8. 本程式不連網，不記錄按鍵內容、剪貼簿、麥克風或螢幕畫面。

詳細說明請見同資料夾的 README.md。
"""


def _run_pyinstaller() -> None:
    BUILD.mkdir(parents=True, exist_ok=True)
    DIST.mkdir(parents=True, exist_ok=True)
    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--windowed",
        "--onedir",
        "--name",
        APP_NAME,
        "--distpath",
        str(DIST),
        "--workpath",
        str(BUILD),
        "--specpath",
        str(BUILD),
        str(ROOT / "main.py"),
    ]
    print("執行：", " ".join(command))
    subprocess.run(command, cwd=ROOT, check=True)


def _copy_docs(app_dir: Path) -> None:
    for name in ("README.md",):
        source = ROOT / name
        if source.is_file():
            shutil.copy2(source, app_dir / name)
    (app_dir / "使用說明.txt").write_text(USAGE_TEXT, encoding="utf-8")


def _zip_app(app_dir: Path) -> Path:
    zip_path = DIST / ZIP_NAME
    if zip_path.exists():
        zip_path.unlink()
    files = sorted(path for path in app_dir.rglob("*") if path.is_file())
    with zipfile.ZipFile(
        zip_path,
        "w",
        compression=zipfile.ZIP_DEFLATED,
        compresslevel=6,
    ) as archive:
        for path in files:
            archive.write(path, (Path(APP_NAME) / path.relative_to(app_dir)).as_posix())
    return zip_path


def main() -> int:
    _run_pyinstaller()
    app_dir = DIST / APP_NAME
    executable = app_dir / f"{APP_NAME}.exe"
    if not executable.is_file():
        raise SystemExit(f"找不到建置產物：{executable}")
    _copy_docs(app_dir)
    zip_path = _zip_app(app_dir)
    size_mb = zip_path.stat().st_size / (1024 * 1024)
    print(f"完成：{zip_path}")
    print(f"大小：{size_mb:.1f} MB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
