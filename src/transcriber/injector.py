"""Cross-platform text injection into whichever window/input is currently focused.

macOS uses native Quartz `CGEventCreateKeyboardEvent` + `CGEventKeyboardSetUnicodeString`
(and virtual keycode `9` + Command flag for Cmd+V paste), which completely avoids
`pynput`'s HIToolbox `TSMGetInputSourceProperty` calls that crash with SIGTRAP
when invoked outside the macOS main dispatch queue.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import threading
import time
from typing import Protocol

logger = logging.getLogger(__name__)

# macOS virtual keycodes
_MAC_VK_RETURN = 0x24
_MAC_VK_V = 0x09


class AccessibilityPermissionError(PermissionError):
    """Raised on macOS when Accessibility / PostEvent permission blocks synthetic typing."""


def _macos_can_post_events() -> bool:
    """Return True if this process is allowed to post synthetic keyboard events on macOS."""
    if sys.platform != "darwin":
        return True
    try:
        import Quartz  # type: ignore[import-not-found]

        if hasattr(Quartz, "CGPreflightPostEventAccess"):
            return bool(Quartz.CGPreflightPostEventAccess())
    except Exception:
        pass
    try:
        import ApplicationServices  # type: ignore[import-not-found]

        return bool(ApplicationServices.AXIsProcessTrusted())
    except Exception:
        return True


class TextInjectorProtocol(Protocol):
    def inject(self, text: str) -> None: ...


class TextInjector:
    """Types or pastes dictated text into the currently focused application.

    Supports:
      - `auto`: On macOS uses native Quartz Unicode keystrokes (instant,
        Unicode-safe for all 14 languages, never flashes your clipboard!) for
        normal live typing and paste for very large bursts. On Windows/Linux
        uses keystrokes for short ASCII and clipboard-preserving paste for
        Unicode/multi-line bursts.
      - `paste`: Clipboard-preserving Cmd+V (macOS) / Ctrl+V (Windows/Linux).
      - `keystrokes`: Direct virtual keystroke emission.
    """

    def __init__(self, method: str = "auto") -> None:
        self.method = method
        self._lock = threading.Lock()
        self._keyboard = None

    def _get_keyboard(self):
        if self._keyboard is None:
            from pynput.keyboard import Controller

            self._keyboard = Controller()
        return self._keyboard

    def inject(self, text: str) -> None:
        if not text:
            return

        with self._lock:
            if sys.platform == "darwin" and not _macos_can_post_events():
                # Preserve dictated text on clipboard so nothing is lost while user grants access
                _set_clipboard_text(text)
                raise AccessibilityPermissionError(
                    "macOS Accessibility permission is required to type into other apps "
                    "(text copied to clipboard — enable Accessibility in System Settings -> Privacy & Security -> Accessibility)."
                )

            chosen = self._choose_method(text)
            if chosen == "paste":
                self._inject_via_paste(text)
            else:
                self._inject_via_keystrokes(text)
            logger.info("Injected %d chars via %s", len(text), chosen)

    def _choose_method(self, text: str) -> str:
        if self.method in ("paste", "keystrokes"):
            return self.method
        if sys.platform == "darwin":
            # Quartz Unicode CGEvents handle all 14 languages cleanly without clobbering
            # the clipboard; use paste only for very large standard-mode dumps.
            return "paste" if len(text) > 160 else "keystrokes"
        if "\n" in text or not text.isascii() or len(text) > 24:
            return "paste"
        return "keystrokes"

    def _inject_via_keystrokes(self, text: str) -> None:
        if sys.platform == "darwin":
            if self._macos_quartz_type(text):
                return

        # Wayland native typing helper when available
        if sys.platform.startswith("linux") and os.environ.get("WAYLAND_DISPLAY") and shutil.which("wtype"):
            try:
                subprocess.run(["wtype", "--", text], check=True, timeout=5.0)
                return
            except Exception as exc:
                logger.debug("wtype failed, falling back to pynput: %s", exc)

        from pynput.keyboard import Key

        kb = self._get_keyboard()
        parts = text.split("\n")
        for idx, segment in enumerate(parts):
            if segment:
                kb.type(segment)
            if idx < len(parts) - 1:
                kb.press(Key.enter)
                kb.release(Key.enter)

    def _macos_quartz_type(self, text: str) -> bool:
        """Type arbitrary Unicode text on macOS via Quartz CGEvents (HIToolbox-free)."""
        try:
            import Quartz  # type: ignore[import-not-found]
        except Exception as exc:
            logger.debug("Quartz unavailable for macOS typing: %s", exc)
            return False

        tap = Quartz.kCGHIDEventTap
        lines = text.split("\n")
        for line_idx, line in enumerate(lines):
            # CGEventKeyboardSetUnicodeString safely accepts up to 20 UTF-16 code units per event;
            # 10 Python code points guarantees <= 20 UTF-16 units even for surrogate pairs.
            pos = 0
            while pos < len(line):
                chunk = line[pos : pos + 10]
                pos += 10
                utf16_len = len(chunk.encode("utf-16-le")) // 2

                down = Quartz.CGEventCreateKeyboardEvent(None, 0, True)
                Quartz.CGEventSetFlags(down, 0)
                Quartz.CGEventKeyboardSetUnicodeString(down, utf16_len, chunk)
                Quartz.CGEventPost(tap, down)

                up = Quartz.CGEventCreateKeyboardEvent(None, 0, False)
                Quartz.CGEventSetFlags(up, 0)
                Quartz.CGEventKeyboardSetUnicodeString(up, utf16_len, chunk)
                Quartz.CGEventPost(tap, up)
                time.sleep(0.004)

            if line_idx < len(lines) - 1:
                ret_down = Quartz.CGEventCreateKeyboardEvent(None, _MAC_VK_RETURN, True)
                Quartz.CGEventSetFlags(ret_down, 0)
                ret_up = Quartz.CGEventCreateKeyboardEvent(None, _MAC_VK_RETURN, False)
                Quartz.CGEventSetFlags(ret_up, 0)
                Quartz.CGEventPost(tap, ret_down)
                Quartz.CGEventPost(tap, ret_up)
                time.sleep(0.006)

        return True

    def _inject_via_paste(self, text: str) -> None:
        previous = _get_clipboard_text()
        try:
            if not _set_clipboard_text(text):
                self._inject_via_keystrokes(text)
                return

            time.sleep(0.03)
            self._send_paste_shortcut()
            # Give target app time to read clipboard before restoring previous contents
            time.sleep(0.12)
        finally:
            if previous is not None:
                _set_clipboard_text(previous)

    def _send_paste_shortcut(self) -> None:
        if sys.platform == "darwin":
            try:
                import Quartz  # type: ignore[import-not-found]

                tap = Quartz.kCGHIDEventTap
                down = Quartz.CGEventCreateKeyboardEvent(None, _MAC_VK_V, True)
                Quartz.CGEventSetFlags(down, Quartz.kCGEventFlagMaskCommand)
                up = Quartz.CGEventCreateKeyboardEvent(None, _MAC_VK_V, False)
                Quartz.CGEventSetFlags(up, Quartz.kCGEventFlagMaskCommand)
                Quartz.CGEventPost(tap, down)
                Quartz.CGEventPost(tap, up)
                return
            except Exception as exc:
                logger.debug("Quartz Cmd+V failed, falling back to pynput: %s", exc)

        from pynput.keyboard import Key

        kb = self._get_keyboard()
        modifier = Key.cmd if sys.platform == "darwin" else Key.ctrl
        with kb.pressed(modifier):
            kb.press("v")
            kb.release("v")


# ---------------------------------------------------------------------------
# Cross-platform clipboard helpers (no shell=True)
# ---------------------------------------------------------------------------

def _get_clipboard_text() -> str | None:
    try:
        if sys.platform == "darwin":
            res = subprocess.run(["pbpaste"], capture_output=True, text=True, timeout=1.5, check=False)
            return res.stdout if res.returncode == 0 else None
        if os.name == "nt":
            return _win_get_clipboard()
        if os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-paste"):
            res = subprocess.run(["wl-paste", "--no-newline"], capture_output=True, text=True, timeout=1.5, check=False)
            return res.stdout if res.returncode == 0 else None
        for cmd in (["xclip", "-selection", "clipboard", "-o"], ["xsel", "--clipboard", "--output"]):
            if shutil.which(cmd[0]):
                res = subprocess.run(cmd, capture_output=True, text=True, timeout=1.5, check=False)
                return res.stdout if res.returncode == 0 else None
    except Exception:
        return None
    return None


def _set_clipboard_text(text: str) -> bool:
    try:
        if sys.platform == "darwin":
            res = subprocess.run(["pbcopy"], input=text, text=True, timeout=1.5, check=False)
            return res.returncode == 0
        if os.name == "nt":
            return _win_set_clipboard(text)
        if os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-copy"):
            res = subprocess.run(["wl-copy"], input=text, text=True, timeout=1.5, check=False)
            return res.returncode == 0
        for cmd in (["xclip", "-selection", "clipboard", "-i"], ["xsel", "--clipboard", "--input"]):
            if shutil.which(cmd[0]):
                res = subprocess.run(cmd, input=text, text=True, timeout=1.5, check=False)
                return res.returncode == 0
    except Exception as exc:
        logger.debug("Clipboard write failed: %s", exc)
    return False


def _win_get_clipboard() -> str | None:
    try:
        import ctypes

        CF_UNICODETEXT = 13
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        if not user32.OpenClipboard(0):
            return None
        try:
            handle = user32.GetClipboardData(CF_UNICODETEXT)
            if not handle:
                return None
            ptr = kernel32.GlobalLock(handle)
            if not ptr:
                return None
            try:
                return ctypes.wstring_at(ptr)
            finally:
                kernel32.GlobalUnlock(handle)
        finally:
            user32.CloseClipboard()
    except Exception:
        return None


def _win_set_clipboard(text: str) -> bool:
    try:
        import ctypes

        CF_UNICODETEXT = 13
        GMEM_MOVEABLE = 0x0002
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        data = text.encode("utf-16-le") + b"\x00\x00"
        if not user32.OpenClipboard(0):
            return False
        try:
            user32.EmptyClipboard()
            h_mem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
            if not h_mem:
                return False
            ptr = kernel32.GlobalLock(h_mem)
            if not ptr:
                kernel32.GlobalFree(h_mem)
                return False
            try:
                ctypes.memmove(ptr, data, len(data))
            finally:
                kernel32.GlobalUnlock(h_mem)
            if not user32.SetClipboardData(CF_UNICODETEXT, h_mem):
                kernel32.GlobalFree(h_mem)
                return False
            return True
        finally:
            user32.CloseClipboard()
    except Exception:
        return False
