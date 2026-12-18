"""Windows 使用者的 Startup 捷徑管理（不需要管理員權限）。

開始功能表的「啟動」資料夾是使用者層級的位置；不修改登錄檔或系統設定。
原始碼模式以 pythonw.exe 啟動 ``main.py --background``；打包後的 frozen exe
則直接以自己加 ``--background`` 啟動，所以登入後只會看到系統匣圖示，
不會跳出控制面板或 console 視窗。
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping

logger = logging.getLogger("pc_sentinel.autostart")

SHORTCUT_NAME = "PC Sentinel.lnk"
SHORTCUT_DESCRIPTION = "PC Sentinel 背景哨兵"
PROJECT_ROOT = Path(__file__).resolve().parent


class AutostartError(RuntimeError):
    """建立或移除 Startup 捷徑失敗。"""


@dataclass(frozen=True, slots=True)
class ShortcutSpec:
    shortcut_path: Path
    target: Path
    arguments: str
    working_directory: Path
    description: str = SHORTCUT_DESCRIPTION


def startup_folder(environ: Mapping[str, str] | None = None) -> Path:
    env = os.environ if environ is None else environ
    appdata = env.get("APPDATA")
    if not appdata:
        raise AutostartError("找不到 APPDATA，無法定位使用者的 Startup 資料夾")
    return (
        Path(appdata)
        / "Microsoft"
        / "Windows"
        / "Start Menu"
        / "Programs"
        / "Startup"
    )


def default_pythonw(project_root: Path | None = None) -> Path:
    """優先使用目前 Python 同資料夾的 pythonw.exe，其次才用專案 .venv。"""
    root = Path(project_root) if project_root is not None else PROJECT_ROOT
    candidates = [
        Path(sys.executable).with_name("pythonw.exe"),
        root / ".venv" / "Scripts" / "pythonw.exe",
        Path(sys.executable),
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return Path(sys.executable)


def build_shortcut_spec(
    *,
    project_root: Path | None = None,
    startup_dir: Path | None = None,
    pythonw: Path | None = None,
) -> ShortcutSpec:
    folder = Path(startup_dir) if startup_dir is not None else startup_folder()
    if getattr(sys, "frozen", False) and project_root is None and pythonw is None:
        executable = Path(sys.executable)
        return ShortcutSpec(
            shortcut_path=folder / SHORTCUT_NAME,
            target=executable,
            arguments="--background",
            working_directory=executable.parent,
        )
    root = Path(project_root) if project_root is not None else PROJECT_ROOT
    entry_point = root / "main.py"
    target = Path(pythonw) if pythonw is not None else default_pythonw(root)
    return ShortcutSpec(
        shortcut_path=folder / SHORTCUT_NAME,
        target=target,
        arguments=f'"{entry_point}" --background',
        working_directory=root,
    )


def _ps_quote(value: str | Path) -> str:
    """PowerShell 單引號字串跳脫（單引號本身寫成兩個單引號）。"""
    return "'" + str(value).replace("'", "''") + "'"


def build_shortcut_script(spec: ShortcutSpec) -> str:
    lines = [
        "$ErrorActionPreference = 'Stop'",
        "$shell = New-Object -ComObject WScript.Shell",
        f"$shortcut = $shell.CreateShortcut({_ps_quote(spec.shortcut_path)})",
        f"$shortcut.TargetPath = {_ps_quote(spec.target)}",
        f"$shortcut.Arguments = {_ps_quote(spec.arguments)}",
        f"$shortcut.WorkingDirectory = {_ps_quote(spec.working_directory)}",
        f"$shortcut.Description = {_ps_quote(spec.description)}",
        "$shortcut.WindowStyle = 7",
        "$shortcut.Save()",
    ]
    return "; ".join(lines)


def _decode_output(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value or "")


def create_shortcut(
    spec: ShortcutSpec,
    *,
    runner: Callable[..., Any] = subprocess.run,
) -> Path:
    """以 PowerShell 5.1 相容的 WScript.Shell 建立 Startup .lnk。"""
    spec.shortcut_path.parent.mkdir(parents=True, exist_ok=True)
    command = [
        "powershell.exe",
        "-NoProfile",
        "-NonInteractive",
        "-ExecutionPolicy",
        "Bypass",
        "-Command",
        build_shortcut_script(spec),
    ]
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        result = runner(
            command,
            capture_output=True,
            timeout=30,
            creationflags=creationflags,
        )
    except OSError as exc:
        raise AutostartError(f"無法執行 PowerShell 建立 Startup 捷徑：{exc}") from exc
    if int(getattr(result, "returncode", 1)) != 0:
        stderr = _decode_output(getattr(result, "stderr", "")).strip()
        raise AutostartError(
            "建立 Startup 捷徑失敗"
            + (f"：{stderr}" if stderr else f"（PowerShell 結束碼 {result.returncode}）")
        )
    if not spec.shortcut_path.is_file():
        raise AutostartError(
            f"PowerShell 回報成功，但找不到 Startup 捷徑：{spec.shortcut_path}"
        )
    return spec.shortcut_path


def remove_shortcut(spec: ShortcutSpec) -> bool:
    """只移除 PC Sentinel 自己的 Startup 捷徑；其他檔案一概不動。"""
    if spec.shortcut_path.name != SHORTCUT_NAME:
        raise AutostartError("拒絕移除不是 PC Sentinel 的 Startup 捷徑")
    try:
        spec.shortcut_path.unlink()
    except FileNotFoundError:
        return False
    return True


def sync_autostart(
    enabled: bool,
    *,
    force: bool = False,
    project_root: Path | None = None,
    startup_dir: Path | None = None,
    pythonw: Path | None = None,
    runner: Callable[..., Any] = subprocess.run,
) -> bool:
    """依設定建立或移除 Startup 捷徑；回傳是否有變更。

    enabled=True 且捷徑已存在時，除非 force=True 否則不重新執行 PowerShell。
    """
    spec = build_shortcut_spec(
        project_root=project_root,
        startup_dir=startup_dir,
        pythonw=pythonw,
    )
    if enabled:
        if spec.shortcut_path.exists() and not force:
            return False
        create_shortcut(spec, runner=runner)
        logger.info("已建立 Startup 捷徑：%s", spec.shortcut_path)
        return True
    removed = remove_shortcut(spec)
    if removed:
        logger.info("已移除 Startup 捷徑：%s", spec.shortcut_path)
    return removed
