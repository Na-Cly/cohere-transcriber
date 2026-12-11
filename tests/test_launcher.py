"""Tests for desktop launcher creation.

The Windows writer calls PowerShell, so these tests cover the PowerShell text it builds and
run the Linux and macOS writers against a temporary home directory.
"""

from __future__ import annotations

import stat
from pathlib import Path

import pytest

from transcriber.launcher import (
    LauncherError,
    create_launcher,
    linux_desktop_entry,
    macos_info_plist,
    macos_launcher_script,
    windows_shortcut_script,
)


def test_linux_entry_points_at_the_app():
    entry = linux_desktop_entry(["/opt/v2t/.venv/bin/transcriber"])
    assert "[Desktop Entry]" in entry
    assert "Exec=/opt/v2t/.venv/bin/transcriber" in entry
    assert "Terminal=false" in entry
    assert "Type=Application" in entry


def test_linux_entry_quotes_paths_with_spaces():
    entry = linux_desktop_entry(["/home/a b/.venv/bin/transcriber", "--settings"])
    assert "Exec='/home/a b/.venv/bin/transcriber' --settings" in entry


def test_create_launcher_linux_writes_an_executable_entry(tmp_path: Path):
    data_home = tmp_path / "share"
    entry = create_launcher(system="linux", home=tmp_path, data_home=data_home)

    assert entry == data_home / "applications" / "cohere-transcriber.desktop"
    assert entry.is_file()
    assert entry.stat().st_mode & stat.S_IXUSR
    assert "Exec=" in entry.read_text()


def test_create_launcher_linux_overwrites_on_second_call(tmp_path: Path):
    data_home = tmp_path / "share"
    first = create_launcher(system="linux", home=tmp_path, data_home=data_home)
    second = create_launcher(system="linux", home=tmp_path, data_home=data_home)
    assert first == second
    assert second.is_file()


def test_windows_script_escapes_single_quotes(tmp_path: Path):
    script = windows_shortcut_script(
        Path("C:/Users/o'brien/Start Menu/Cohere Transcriber.lnk"),
        Path("C:/Python/pythonw.exe"),
        "-m transcriber.app",
        1,
    )
    assert "o''brien" in script
    assert "TargetPath" in script
    assert "WindowStyle = 1" in script
    assert script.count("Save()") == 1


def test_macos_script_quotes_arguments():
    script = macos_launcher_script(["/home/a b/.venv/bin/python", "-m", "transcriber.app"])
    assert script.startswith("#!/bin/sh\nexec ")
    assert "'/home/a b/.venv/bin/python' -m transcriber.app" in script


def test_macos_plist_declares_the_bundle():
    plist = macos_info_plist()
    assert "CFBundleExecutable" in plist
    assert "cohere-transcriber" in plist
    assert "CFBundlePackageType" in plist


def test_create_launcher_macos_builds_a_runnable_bundle(tmp_path: Path):
    bundle = create_launcher(system="darwin", home=tmp_path)

    assert bundle == tmp_path / "Applications" / "Cohere Transcriber.app"
    stub = bundle / "Contents" / "MacOS" / "cohere-transcriber"
    assert stub.is_file()
    assert stub.stat().st_mode & stat.S_IXUSR
    assert "exec " in stub.read_text()
    assert (bundle / "Contents" / "Info.plist").is_file()


def test_unknown_system_is_rejected(tmp_path: Path):
    with pytest.raises(LauncherError):
        create_launcher(system="plan9", home=tmp_path, data_home=tmp_path)
