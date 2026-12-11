"""Create a launcher for the app on the current desktop.

The Settings dialog calls `create_launcher()`. Each platform writes its own native entry, so
the user never needs a terminal again:

- Windows: a .lnk file in the Start Menu, written with WScript.Shell through PowerShell.
- macOS: a small .app bundle in ~/Applications, so the Dock gets a real icon.
- Linux: a .desktop file in the application menu, plus a copy on the Desktop when it exists.

Every function is idempotent: a second call overwrites the launcher it wrote before.
The launcher points at the interpreter that runs the app now. If you move or delete the
virtual environment, create the launcher again.
"""

from __future__ import annotations

import os
import shlex
import shutil
import stat
import subprocess
import sys
from pathlib import Path

from . import __version__

LAUNCHER_NAME = "Cohere Transcriber"
BUNDLE_ID = "io.github.nacly.cohere-transcriber"
LINUX_ICON = "audio-input-microphone"


class LauncherError(RuntimeError):
    """A launcher could not be written. The message is safe to show to the user."""


def launch_command() -> list[str]:
    """Command that starts the GUI, using the entry point when it is on PATH."""
    entry_point = shutil.which("transcriber")
    if entry_point:
        return [entry_point]
    return [sys.executable, "-m", "transcriber.app"]


# --------------------------------------------------------------------------- Windows

def windows_shortcut_script(lnk: Path, target: Path, arguments: str, window_style: int) -> str:
    """PowerShell that writes one .lnk file. Single quotes are doubled for PowerShell."""
    def quote(value: str) -> str:
        return "'" + value.replace("'", "''") + "'"

    return (
        f"$s = (New-Object -ComObject WScript.Shell).CreateShortcut({quote(str(lnk))}); "
        f"$s.TargetPath = {quote(str(target))}; "
        f"$s.Arguments = {quote(arguments)}; "
        f"$s.WorkingDirectory = {quote(str(target.parent))}; "
        f"$s.WindowStyle = {window_style}; "
        f"$s.Description = {quote(LAUNCHER_NAME)}; "
        f"$s.IconLocation = {quote(str(target) + ',0')}; "
        f"$s.Save()"
    )


def _write_windows(home: Path) -> Path:
    appdata = os.environ.get("APPDATA")
    if not appdata:
        raise LauncherError("APPDATA is not set, so the Start Menu folder is unknown.")
    lnk = Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / f"{LAUNCHER_NAME}.lnk"
    lnk.parent.mkdir(parents=True, exist_ok=True)

    # pythonw.exe starts the app without a console window. Fall back to the console script
    # and ask Windows to start it minimised.
    interpreter = Path(sys.executable)
    pythonw = interpreter.with_name("pythonw.exe")
    if pythonw.exists():
        target, arguments, window_style = pythonw, "-m transcriber.app", 1
    else:
        command = launch_command()
        target = Path(command[0])
        arguments = " ".join(command[1:])
        window_style = 7

    script = windows_shortcut_script(lnk, target, arguments, window_style)
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise LauncherError(f"PowerShell could not run: {error}") from error
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        raise LauncherError(f"Windows refused to write the shortcut. {detail}")
    if not lnk.exists():
        raise LauncherError("The shortcut file was not created. Check the Start Menu folder.")
    return lnk


# --------------------------------------------------------------------------- macOS

def macos_launcher_script(command: list[str]) -> str:
    """Shell stub inside the bundle. Quotes every argument for the shell."""
    exec_line = " ".join(shlex.quote(part) for part in command)
    return f'#!/bin/sh\nexec {exec_line}\n'


def macos_info_plist(version: str = __version__) -> str:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleName</key>
    <string>{LAUNCHER_NAME}</string>
    <key>CFBundleDisplayName</key>
    <string>{LAUNCHER_NAME}</string>
    <key>CFBundleExecutable</key>
    <string>cohere-transcriber</string>
    <key>CFBundleIdentifier</key>
    <string>{BUNDLE_ID}</string>
    <key>CFBundlePackageType</key>
    <string>APPL</string>
    <key>CFBundleShortVersionString</key>
    <string>{version}</string>
    <key>CFBundleVersion</key>
    <string>{version}</string>
    <key>NSHighResolutionCapable</key>
    <true/>
</dict>
</plist>
"""


def _write_macos(home: Path) -> Path:
    bundle = home / "Applications" / f"{LAUNCHER_NAME}.app"
    macos_dir = bundle / "Contents" / "MacOS"
    resources = bundle / "Contents" / "Resources"
    try:
        macos_dir.mkdir(parents=True, exist_ok=True)
        resources.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        raise LauncherError(f"Could not create the app bundle: {error}") from error

    stub = macos_dir / "cohere-transcriber"
    stub.write_text(macos_launcher_script(launch_command()), encoding="utf-8")
    stub.chmod(stat.S_IRWXU | stat.S_IRGRP | stat.S_IXGRP | stat.S_IROTH | stat.S_IXOTH)
    (bundle / "Contents" / "Info.plist").write_text(macos_info_plist(), encoding="utf-8")
    return bundle


# --------------------------------------------------------------------------- Linux

def linux_desktop_entry(command: list[str]) -> str:
    exec_line = " ".join(shlex.quote(part) for part in command)
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        f"Name={LAUNCHER_NAME}\n"
        "Comment=Local dictation with Cohere Transcribe 2 Nano\n"
        f"Exec={exec_line}\n"
        f"Icon={LINUX_ICON}\n"
        "Terminal=false\n"
        "Categories=Utility;AudioVideo;\n"
        "StartupWMClass=cohere-transcriber\n"
    )


def _write_linux(home: Path, data_home: Path) -> Path:
    entry_dir = data_home / "applications"
    try:
        entry_dir.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        raise LauncherError(f"Could not create {entry_dir}: {error}") from error

    content = linux_desktop_entry(launch_command())
    entry = entry_dir / "cohere-transcriber.desktop"
    entry.write_text(content, encoding="utf-8")
    entry.chmod(0o755)

    desktop = home / "Desktop"
    if desktop.is_dir():
        copy = desktop / "cohere-transcriber.desktop"
        try:
            copy.write_text(content, encoding="utf-8")
            copy.chmod(0o755)
            # GNOME refuses to run a desktop file until the desktop marks it trusted.
            subprocess.run(["gio", "set", str(copy), "metadata::trusted", "true"],
                           capture_output=True, timeout=10, check=False)
        except (OSError, subprocess.SubprocessError):
            pass

    try:
        subprocess.run(["update-desktop-database", str(entry_dir)],
                       capture_output=True, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError):
        # The helper is part of desktop-file-utils. The entry works without it.
        pass
    return entry


# --------------------------------------------------------------------------- entry point

def create_launcher(
    *,
    system: str | None = None,
    home: Path | None = None,
    data_home: Path | None = None,
) -> Path:
    """Write the launcher for this desktop. Return the path of the entry that was written."""
    platform_name = system or sys.platform
    home_dir = home or Path.home()

    if platform_name.startswith("win"):
        return _write_windows(home_dir)
    if platform_name == "darwin":
        return _write_macos(home_dir)

    data_dir = data_home
    if data_dir is None:
        xdg = os.environ.get("XDG_DATA_HOME")
        data_dir = Path(xdg) if xdg else home_dir / ".local" / "share"
    if platform_name.startswith("linux"):
        return _write_linux(home_dir, data_dir)
    raise LauncherError(f"This system is not supported: {platform_name}")
