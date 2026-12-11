"""Cross-platform automatic microphone (and macOS Accessibility) permission manager.

Platform behavior:
- macOS:
  * Checks `AVCaptureDevice.authorizationStatusForMediaType_(AVMediaTypeAudio)`.
  * Checks whether the running bundle's `Info.plist` declares
    `NSMicrophoneUsageDescription`. Calling `requestAccessForMediaType:` without
    that key causes macOS TCC to terminate the process with SIGKILL.
  * When `NSMicrophoneUsageDescription` is present (e.g. packaged `.app`), uses
    Qt's `QMicrophonePermission` / `AVCaptureDevice.requestAccessForMediaType_`
    to display the native macOS consent prompt.
  * When running from a bare Python binary / terminal (where `Python.app` lacks
    `NSMicrophoneUsageDescription`), opens and reads from a short CoreAudio
    `sounddevice.InputStream`, which safely triggers the native macOS TCC prompt
    against the responsible host app without crashing.
  * Also checks/prompts macOS Accessibility (`AXIsProcessTrustedWithOptions`),
    which is required to type/paste into other apps.
- Windows:
  * Inspects both `ConsentStore\\microphone` and `ConsentStore\\microphone\\NonPackaged`
    ("Let desktop apps access your microphone") in HKCU, plus probes WASAPI via
    `sounddevice.InputStream`. If blocked, opens `ms-settings:privacy-microphone`.
- Linux:
  * Probes PipeWire / PulseAudio / ALSA by opening and reading a small block from
    `sounddevice.InputStream`. If denied or unavailable, provides guidance and
    opens desktop sound settings (`gnome-control-center`, `systemsettings`, or
    `pavucontrol`).
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
from dataclasses import dataclass
from enum import Enum

logger = logging.getLogger(__name__)


class PermissionStatus(str, Enum):
    GRANTED = "granted"
    DENIED = "denied"
    NOT_DETERMINED = "not_determined"
    UNAVAILABLE = "unavailable"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class PermissionReport:
    microphone: PermissionStatus
    accessibility: PermissionStatus
    platform: str
    detail: str = ""
    can_open_settings: bool = True


def _probe_sounddevice_stream() -> tuple[bool, str]:
    """Open and read a short audio block to verify capture and trigger OS prompts.

    Reading at least one block (not just opening the stream) is required on macOS
    CoreAudio and Linux PipeWire to reliably trigger OS microphone authorization.
    """
    try:
        import sounddevice as sd
    except Exception as exc:
        return False, f"Audio backend unavailable: {exc}"

    rates_to_try = [16000]
    try:
        dev = sd.query_devices(None, "input")
        native_rate = int(round(float(dev.get("default_samplerate", 44100))))
        if native_rate > 0 and native_rate != 16000:
            rates_to_try.append(native_rate)
    except Exception:
        pass

    last_err = ""
    for rate in rates_to_try:
        try:
            with sd.InputStream(channels=1, samplerate=rate, dtype="float32", blocksize=256) as stream:
                stream.read(256)
            return True, "Microphone input stream opened and read successfully."
        except Exception as exc:
            last_err = str(exc)

    return False, last_err or "Failed to open microphone input stream."


# ---------------------------------------------------------------------------
# macOS (AVFoundation + CoreAudio + ApplicationServices Accessibility)
# ---------------------------------------------------------------------------

def _macos_has_mic_usage_description() -> bool:
    """Return True if the current process bundle declares NSMicrophoneUsageDescription."""
    try:
        import Foundation  # type: ignore[import-not-found]

        bundle = Foundation.NSBundle.mainBundle()
        info = bundle.infoDictionary() if bundle is not None else None
        return bool(info and info.get("NSMicrophoneUsageDescription"))
    except Exception:
        return False


def _macos_mic_status() -> PermissionStatus:
    try:
        import AVFoundation  # type: ignore[import-not-found]

        status = AVFoundation.AVCaptureDevice.authorizationStatusForMediaType_(
            AVFoundation.AVMediaTypeAudio
        )
        # 0 = NotDetermined, 1 = Restricted, 2 = Denied, 3 = Authorized
        if status == 3:
            return PermissionStatus.GRANTED
        if status in (1, 2):
            return PermissionStatus.DENIED
        return PermissionStatus.NOT_DETERMINED
    except Exception:
        return PermissionStatus.UNKNOWN


def _macos_request_mic_permission(timeout: float = 30.0) -> PermissionStatus:
    """Trigger the native macOS microphone permission prompt safely."""
    current = _macos_mic_status()
    if current == PermissionStatus.GRANTED:
        return PermissionStatus.GRANTED
    if current == PermissionStatus.DENIED:
        return PermissionStatus.DENIED

    # Only call AVFoundation.requestAccessForMediaType_ when NSMicrophoneUsageDescription
    # is declared in Info.plist; otherwise macOS TCC kills the process with SIGKILL.
    if _macos_has_mic_usage_description():
        try:
            import AVFoundation  # type: ignore[import-not-found]

            event = threading.Event()
            granted_box = [False]

            def _handler(granted: bool) -> None:
                granted_box[0] = bool(granted)
                event.set()

            AVFoundation.AVCaptureDevice.requestAccessForMediaType_completionHandler_(
                AVFoundation.AVMediaTypeAudio,
                _handler,
            )
            event.wait(timeout=timeout)
            if event.is_set():
                return PermissionStatus.GRANTED if granted_box[0] else PermissionStatus.DENIED
        except Exception as exc:
            logger.debug("AVFoundation prompt failed, falling back to CoreAudio probe: %s", exc)

    # Opening & reading a CoreAudio InputStream safely triggers the macOS TCC
    # microphone prompt for the responsible host app (Terminal / IDE / .app).
    ok, _ = _probe_sounddevice_stream()
    after = _macos_mic_status()
    if after in (PermissionStatus.GRANTED, PermissionStatus.DENIED):
        return after
    return PermissionStatus.GRANTED if ok else PermissionStatus.DENIED


def _macos_accessibility_status(prompt: bool = False) -> PermissionStatus:
    try:
        import ApplicationServices  # type: ignore[import-not-found]

        if prompt:
            options = {ApplicationServices.kAXTrustedCheckOptionPrompt: True}
            trusted = bool(ApplicationServices.AXIsProcessTrustedWithOptions(options))
            if not trusted:
                try:
                    import Quartz  # type: ignore[import-not-found]

                    Quartz.CGRequestPostEventAccess()
                except Exception:
                    pass
        else:
            trusted = bool(ApplicationServices.AXIsProcessTrusted())
        return PermissionStatus.GRANTED if trusted else PermissionStatus.DENIED
    except Exception:
        return PermissionStatus.UNKNOWN


# ---------------------------------------------------------------------------
# Windows (ConsentStore registry — global + NonPackaged desktop apps — & WASAPI)
# ---------------------------------------------------------------------------

def _windows_registry_mic_allowed() -> bool | None:
    """Check both global and desktop-app (NonPackaged) microphone privacy toggles."""
    try:
        import winreg  # type: ignore[import-not-found]

        keys = (
            r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone",
            r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone\NonPackaged",
        )
        saw_any = False
        for key_path in keys:
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
                    value, _ = winreg.QueryValueEx(key, "Value")
                    saw_any = True
                    if str(value).strip().lower() == "deny":
                        return False
            except OSError:
                continue
        return True if saw_any else None
    except Exception:
        return None


def _windows_mic_status() -> tuple[PermissionStatus, str]:
    reg_allowed = _windows_registry_mic_allowed()
    if reg_allowed is False:
        return (
            PermissionStatus.DENIED,
            "Windows privacy settings block desktop apps from accessing the microphone. "
            "Enable 'Microphone access' and 'Let desktop apps access your microphone'.",
        )

    ok, detail = _probe_sounddevice_stream()
    if ok:
        return PermissionStatus.GRANTED, "Windows Microphone access granted."
    return PermissionStatus.DENIED, detail


# ---------------------------------------------------------------------------
# Linux (PipeWire / PulseAudio / ALSA probe)
# ---------------------------------------------------------------------------

def _linux_mic_status() -> tuple[PermissionStatus, str]:
    ok, detail = _probe_sounddevice_stream()
    if ok:
        return PermissionStatus.GRANTED, detail
    lower = detail.lower()
    if "permission" in lower or "access" in lower or "denied" in lower:
        return PermissionStatus.DENIED, detail
    if "no default input" in lower or "invalid device" in lower or "no input" in lower:
        return PermissionStatus.UNAVAILABLE, detail
    return PermissionStatus.DENIED, detail


# ---------------------------------------------------------------------------
# Public cross-platform API
# ---------------------------------------------------------------------------

def check_permissions() -> PermissionReport:
    """Check microphone (and input injection accessibility) permissions on the current OS."""
    plat = sys.platform
    if plat == "darwin":
        mic = _macos_mic_status()
        if mic == PermissionStatus.UNKNOWN:
            ok, detail = _probe_sounddevice_stream()
            mic = PermissionStatus.GRANTED if ok else PermissionStatus.DENIED
        elif mic == PermissionStatus.GRANTED:
            detail = "macOS Microphone access granted."
        elif mic == PermissionStatus.NOT_DETERMINED:
            detail = "macOS has not asked for Microphone access yet."
        else:
            detail = "macOS Microphone access is denied. Enable it in System Settings -> Privacy & Security -> Microphone."
        ax = _macos_accessibility_status(prompt=False)
        return PermissionReport(
            microphone=mic,
            accessibility=ax,
            platform="macOS",
            detail=detail,
            can_open_settings=True,
        )

    if os.name == "nt":
        mic, detail = _windows_mic_status()
        return PermissionReport(
            microphone=mic,
            accessibility=PermissionStatus.GRANTED,
            platform="Windows",
            detail=detail,
            can_open_settings=True,
        )

    mic, detail = _linux_mic_status()
    return PermissionReport(
        microphone=mic,
        accessibility=PermissionStatus.GRANTED,
        platform="Linux",
        detail=detail,
        can_open_settings=True,
    )


def request_microphone_permission() -> PermissionReport:
    """Actively request microphone access using the OS-native mechanism."""
    plat = sys.platform
    if plat == "darwin":
        status = _macos_request_mic_permission()
        ax = _macos_accessibility_status(prompt=False)
        detail = (
            "macOS Microphone access granted."
            if status == PermissionStatus.GRANTED
            else "macOS denied Microphone access. Grant it in System Settings -> Privacy & Security -> Microphone."
        )
        return PermissionReport(
            microphone=status,
            accessibility=ax,
            platform="macOS",
            detail=detail,
            can_open_settings=True,
        )

    if os.name == "nt":
        status, detail = _windows_mic_status()
        return PermissionReport(
            microphone=status,
            accessibility=PermissionStatus.GRANTED,
            platform="Windows",
            detail=detail,
            can_open_settings=True,
        )

    status, detail = _linux_mic_status()
    return PermissionReport(
        microphone=status,
        accessibility=PermissionStatus.GRANTED,
        platform="Linux",
        detail=detail,
        can_open_settings=True,
    )


def request_accessibility_permission() -> PermissionStatus:
    """Trigger the macOS Accessibility prompt (no-op returning GRANTED on other OSes)."""
    if sys.platform == "darwin":
        return _macos_accessibility_status(prompt=True)
    return PermissionStatus.GRANTED


def open_os_microphone_settings() -> bool:
    """Open the OS-native Microphone privacy/audio settings panel safely (no shell=True)."""
    try:
        if sys.platform == "darwin":
            subprocess.Popen(
                [
                    "open",
                    "x-apple.systempreferences:com.apple.preference.security?Privacy_Microphone",
                ]
            )
            return True
        if os.name == "nt":
            os.startfile("ms-settings:privacy-microphone")  # type: ignore[attr-defined]
            return True
        # Linux desktop environments
        for cmd in (
            ["gnome-control-center", "sound"],
            ["systemsettings", "kcm_pulseaudio"],
            ["pavucontrol"],
        ):
            try:
                subprocess.Popen(cmd)
                return True
            except FileNotFoundError:
                continue
    except Exception as exc:
        logger.warning("Could not open OS microphone settings: %s", exc)
    return False


def open_os_accessibility_settings() -> bool:
    """Open macOS Accessibility privacy settings (needed for typing into other apps)."""
    if sys.platform != "darwin":
        return False
    try:
        subprocess.Popen(
            [
                "open",
                "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility",
            ]
        )
        return True
    except Exception as exc:
        logger.warning("Could not open macOS Accessibility settings: %s", exc)
    return False
