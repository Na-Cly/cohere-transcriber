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
from typing import Callable, Protocol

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


KEYEVENTF_UNICODE = 0x0004
KEYEVENTF_KEYUP = 0x0002
VK_RETURN = 0x0D


def windows_input_events(text: str) -> list[tuple[bool, int]]:
    """Split text into (is_key, code) pairs for SendInput.

    A character becomes its UTF-16 code unit with KEYEVENTF_UNICODE. A newline becomes the
    Enter virtual key, because many apps ignore a literal carriage return.
    """
    events: list[tuple[bool, int]] = []
    for char in text:
        if char == "\n":
            events.append((True, VK_RETURN))
            continue
        encoded = char.encode("utf-16-le")
        for index in range(0, len(encoded), 2):
            code_unit = encoded[index] | (encoded[index + 1] << 8)
            events.append((False, code_unit))
    return events


def _windows_send_unicode(text: str) -> bool:
    """Post the whole string to the focused window in one SendInput call."""
    try:
        import ctypes
        from ctypes import wintypes
    except Exception:
        return False

    class _KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.c_void_p),
        ]

    class _MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", wintypes.LONG),
            ("dy", wintypes.LONG),
            ("mouseData", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.c_void_p),
        ]

    class _INPUTUNION(ctypes.Union):
        _fields_ = [("ki", _KEYBDINPUT), ("mi", _MOUSEINPUT)]

    class _INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("union", _INPUTUNION)]

    events = windows_input_events(text)
    if not events:
        return True

    payload = (_INPUT * (len(events) * 2))()
    index = 0
    for is_key, code in events:
        if is_key:
            down_args = {"wVk": code, "wScan": 0, "dwFlags": 0}
            up_args = {"wVk": code, "wScan": 0, "dwFlags": KEYEVENTF_KEYUP}
        else:
            down_args = {"wVk": 0, "wScan": code, "dwFlags": KEYEVENTF_UNICODE}
            up_args = {"wVk": 0, "wScan": code, "dwFlags": KEYEVENTF_UNICODE | KEYEVENTF_KEYUP}

        for args in (down_args, up_args):
            entry = payload[index]
            entry.type = 1  # INPUT_KEYBOARD
            entry.union = _INPUTUNION(ki=_KEYBDINPUT(time=0, dwExtraInfo=None, **args))
            index += 1

    try:
        sent = ctypes.windll.user32.SendInput(
            len(payload), payload, ctypes.sizeof(_INPUT)
        )
    except Exception as error:
        logger.debug("SendInput failed: %s", error)
        return False
    return sent == len(payload)


def _restore_clipboard_later(previous: str, token_check: Callable[[], bool], delay: float) -> None:
    """Restore the clipboard after the target app has read our paste, without blocking."""

    def worker() -> None:
        time.sleep(delay)
        if token_check():
            _set_clipboard_text(previous)

    threading.Thread(target=worker, daemon=True, name="clipboard-restore").start()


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
        self._clipboard_token = 0
        # Filled in by inject(). The measuring script reads it.
        self.last_stats: dict[str, object] = {
            "method": "",
            "chars": 0,
            "blocking_ms": 0.0,
            "events": 0,
        }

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
            started = time.perf_counter()
            if chosen == "paste":
                self._inject_via_paste(text)
            else:
                self._inject_via_keystrokes(text)
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            self.last_stats = {
                "method": chosen,
                "chars": len(text),
                "blocking_ms": round(elapsed_ms, 2),
                "events": len(windows_input_events(text)) * 2,
            }
            logger.info("Injected %d chars via %s in %.1f ms", len(text), chosen, elapsed_ms)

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

        if sys.platform == "win32":
            # One SendInput call for the whole string: about 1 ms for 1000 characters,
            # against one press and one release per character through pynput.
            if _windows_send_unicode(text):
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
        """Type arbitrary Unicode text on macOS via Quartz CGEvents (HIToolbox-free).

        Chunks are 20 UTF-16 units, the largest string one event carries reliably, and they
        are posted without sleeps. CGEventPost queues them in order, so the old 4 ms pause per
        chunk only added latency.
        """
        try:
            import Quartz  # type: ignore[import-not-found]
        except Exception as exc:
            logger.debug("Quartz unavailable for macOS typing: %s", exc)
            return False

        tap = Quartz.kCGHIDEventTap
        lines = text.split("\n")
        for line_idx, line in enumerate(lines):
            pos = 0
            while pos < len(line):
                # 20 UTF-16 units per event; take code points until the limit is reached.
                chunk = ""
                units = 0
                while pos < len(line) and units < 20:
                    char = line[pos]
                    units += len(char.encode("utf-16-le")) // 2
                    if units > 20:
                        break
                    chunk += char
                    pos += 1
                if not chunk:
                    break

                utf16_len = len(chunk.encode("utf-16-le")) // 2
                down = Quartz.CGEventCreateKeyboardEvent(None, 0, True)
                Quartz.CGEventSetFlags(down, 0)
                Quartz.CGEventKeyboardSetUnicodeString(down, utf16_len, chunk)
                Quartz.CGEventPost(tap, down)

                up = Quartz.CGEventCreateKeyboardEvent(None, 0, False)
                Quartz.CGEventSetFlags(up, 0)
                Quartz.CGEventKeyboardSetUnicodeString(up, utf16_len, chunk)
                Quartz.CGEventPost(tap, up)

            if line_idx < len(lines) - 1:
                ret_down = Quartz.CGEventCreateKeyboardEvent(None, _MAC_VK_RETURN, True)
                Quartz.CGEventSetFlags(ret_down, 0)
                ret_up = Quartz.CGEventCreateKeyboardEvent(None, _MAC_VK_RETURN, False)
                Quartz.CGEventSetFlags(ret_up, 0)
                Quartz.CGEventPost(tap, ret_down)
                Quartz.CGEventPost(tap, ret_up)

        return True

    def _inject_via_paste(self, text: str) -> None:
        """Set the clipboard, paste, and restore the old clipboard off the hot path.

        The old version slept 30 ms before the paste and 120 ms after it. The paste needs no
        delay, because the clipboard write is synchronous. The restore runs on a timer thread
        after the target app has had time to read the selection.
        """
        previous = _get_clipboard_text()
        if not _set_clipboard_text(text):
            self._inject_via_keystrokes(text)
            return

        if sys.platform.startswith("linux") and not os.environ.get("WAYLAND_DISPLAY"):
            # X11 owns a selection through the client process, so give the owner a moment
            # to answer the paste request.
            time.sleep(0.01)

        self._send_paste_shortcut()

        if previous is not None:
            self._clipboard_token += 1
            token = self._clipboard_token
            _restore_clipboard_later(
                previous,
                lambda: token == self._clipboard_token,
                0.25,
            )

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
