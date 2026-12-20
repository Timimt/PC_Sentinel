from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import autostart
from autostart import (
    SHORTCUT_NAME,
    AutostartError,
    build_shortcut_spec,
    create_shortcut,
    default_pythonw,
    remove_shortcut,
    startup_folder,
    sync_autostart,
)


def test_startup_folder_uses_appdata_and_requires_it(tmp_path):
    folder = startup_folder({"APPDATA": str(tmp_path)})
    assert folder == (
        tmp_path
        / "Microsoft"
        / "Windows"
        / "Start Menu"
        / "Programs"
        / "Startup"
    )
    with pytest.raises(AutostartError):
        startup_folder({})


def test_default_pythonw_prefers_current_interpreter_sibling(tmp_path, monkeypatch):
    current_exe = tmp_path / "current" / "python.exe"
    sibling_pythonw = current_exe.with_name("pythonw.exe")
    sibling_pythonw.parent.mkdir(parents=True)
    current_exe.write_bytes(b"fake")
    sibling_pythonw.write_bytes(b"fake")
    monkeypatch.setattr(autostart.sys, "executable", str(current_exe))
    project = tmp_path / "project"
    venv_pythonw = project / ".venv" / "Scripts" / "pythonw.exe"
    venv_pythonw.parent.mkdir(parents=True)
    venv_pythonw.write_bytes(b"fake")
    assert default_pythonw(project) == sibling_pythonw


def test_default_pythonw_falls_back_to_project_venv(tmp_path, monkeypatch):
    current_exe = tmp_path / "current" / "python.exe"
    current_exe.parent.mkdir(parents=True)
    current_exe.write_bytes(b"fake")
    monkeypatch.setattr(autostart.sys, "executable", str(current_exe))
    project = tmp_path / "project"
    venv_pythonw = project / ".venv" / "Scripts" / "pythonw.exe"
    venv_pythonw.parent.mkdir(parents=True)
    venv_pythonw.write_bytes(b"fake")
    assert default_pythonw(project) == venv_pythonw


def test_build_shortcut_spec_targets_pythonw_with_background(tmp_path):
    project = tmp_path / "PC Sentinel Test"
    startup = tmp_path / "Startup"
    pythonw = project / ".venv" / "Scripts" / "pythonw.exe"
    spec = build_shortcut_spec(
        project_root=project,
        startup_dir=startup,
        pythonw=pythonw,
    )
    assert spec.shortcut_path == startup / SHORTCUT_NAME
    assert spec.target == pythonw
    assert spec.working_directory == project
    assert spec.arguments == f'"{project / "main.py"}" --background'
    script = autostart.build_shortcut_script(spec)
    assert "WScript.Shell" in script
    assert "CreateShortcut" in script
    assert "--background" in script


def test_frozen_shortcut_targets_bundled_exe_with_only_background_flag(
    tmp_path, monkeypatch
):
    executable = tmp_path / "PC Sentinel" / "PC Sentinel.exe"
    executable.parent.mkdir(parents=True)
    executable.write_bytes(b"MZ")
    monkeypatch.setattr(autostart.sys, "frozen", True, raising=False)
    monkeypatch.setattr(autostart.sys, "executable", str(executable))
    spec = build_shortcut_spec(startup_dir=tmp_path / "Startup")
    assert spec.shortcut_path == tmp_path / "Startup" / SHORTCUT_NAME
    assert spec.target == executable
    assert spec.arguments == "--background"
    assert spec.working_directory == executable.parent


def test_create_shortcut_reports_powershell_failure(tmp_path):
    spec = build_shortcut_spec(
        project_root=tmp_path / "project",
        startup_dir=tmp_path / "Startup",
        pythonw=tmp_path / "pythonw.exe",
    )
    calls = []

    def fake_failure(command, **kwargs):
        calls.append(command)
        return SimpleNamespace(returncode=1, stderr=b"boom")

    with pytest.raises(AutostartError, match="boom"):
        create_shortcut(spec, runner=fake_failure)
    assert calls and calls[0][0] == "powershell.exe"
    assert not spec.shortcut_path.exists()


def test_sync_autostart_noop_force_remove_and_no_other_files(tmp_path):
    project = tmp_path / "project"
    startup = tmp_path / "Startup"
    startup.mkdir()
    unrelated = startup / "OtherApp.lnk"
    unrelated.write_bytes(b"keep")
    spec = build_shortcut_spec(
        project_root=project,
        startup_dir=startup,
        pythonw=tmp_path / "pythonw.exe",
    )
    calls = []

    def fake_runner(command, **kwargs):
        calls.append(command)
        spec.shortcut_path.write_bytes(b"fake-lnk")
        return SimpleNamespace(returncode=0, stderr=b"")

    assert sync_autostart(
        True,
        project_root=project,
        startup_dir=startup,
        pythonw=tmp_path / "pythonw.exe",
        runner=fake_runner,
    )
    assert spec.shortcut_path.is_file()
    assert len(calls) == 1
    assert sync_autostart(
        True,
        project_root=project,
        startup_dir=startup,
        pythonw=tmp_path / "pythonw.exe",
        runner=fake_runner,
    ) is False
    assert len(calls) == 1
    assert sync_autostart(
        True,
        force=True,
        project_root=project,
        startup_dir=startup,
        pythonw=tmp_path / "pythonw.exe",
        runner=fake_runner,
    ) is True
    assert len(calls) == 2
    assert sync_autostart(
        False,
        project_root=project,
        startup_dir=startup,
        pythonw=tmp_path / "pythonw.exe",
        runner=fake_runner,
    ) is True
    assert not spec.shortcut_path.exists()
    assert unrelated.exists()
    assert sync_autostart(
        False,
        project_root=project,
        startup_dir=startup,
        pythonw=tmp_path / "pythonw.exe",
        runner=fake_runner,
    ) is False


def test_remove_shortcut_refuses_unexpected_name(tmp_path):
    other = build_shortcut_spec(
        project_root=tmp_path,
        startup_dir=tmp_path,
        pythonw=tmp_path / "pythonw.exe",
    )
    unexpected = autostart.ShortcutSpec(
        shortcut_path=tmp_path / "Other.lnk",
        target=other.target,
        arguments=other.arguments,
        working_directory=other.working_directory,
    )
    with pytest.raises(AutostartError):
        remove_shortcut(unexpected)


@pytest.mark.skipif(
    shutil.which("powershell.exe") is None,
    reason="Windows PowerShell 5.1 不在 PATH",
)
def test_real_startup_shortcut_is_created_and_points_to_project(tmp_path):
    startup = tmp_path / "Startup"
    project_root = autostart.PROJECT_ROOT
    pythonw = default_pythonw(project_root)
    assert pythonw.is_file()
    assert pythonw.name.lower() == "pythonw.exe"
    spec = build_shortcut_spec(
        project_root=project_root,
        startup_dir=startup,
    )
    assert spec.target == pythonw
    assert sync_autostart(
        True,
        project_root=project_root,
        startup_dir=startup,
    ) is True
    try:
        assert spec.shortcut_path.is_file()
        assert spec.shortcut_path.name == SHORTCUT_NAME
        script = (
            "$s = (New-Object -ComObject WScript.Shell).CreateShortcut("
            + autostart._ps_quote(spec.shortcut_path)
            + "); Write-Output $s.TargetPath; Write-Output $s.Arguments; "
            "Write-Output $s.WorkingDirectory"
        )
        result = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                script,
            ],
            capture_output=True,
            timeout=30,
        )
        assert result.returncode == 0, result.stderr
        lines = [
            line.strip()
            for line in result.stdout.decode("utf-8", errors="replace").splitlines()
            if line.strip()
        ]
        # 沒有非 ASCII 路徑時，Windows PowerShell 的輸出就是這三行。
        assert Path(lines[0]) == pythonw
        assert "main.py" in lines[1]
        assert "--background" in lines[1]
        assert Path(lines[2]) == project_root
    finally:
        sync_autostart(
            False,
            project_root=project_root,
            startup_dir=startup,
        )
    assert not spec.shortcut_path.exists()
