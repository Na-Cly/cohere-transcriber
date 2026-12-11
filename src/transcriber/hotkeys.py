"""Cross-platform global keyboard shortcuts managed by the always-visible overlay.

Platform backends:
- macOS: Carbon `RegisterEventHotKey` + `InstallEventHandler` integrated directly
  with the Cocoa/Qt main runloop. Consumes shortcuts cleanly (no stray characters
  typed into the focused app) and requires no Input Monitoring permission.
- Windows: Win32 `user32.RegisterHotKey` + Qt `QAbstractNativeEventFilter` for
  `WM_HOTKEY`. Consumes shortcuts cleanly with zero background threads.
- Linux: `pynput.keyboard.GlobalHotKeys` on X11 (gracefully reports status if on
  restricted Wayland where `transcriber-ctl` can also be used).
"""

from __future__ import annotations

import ctypes
import logging
import os
import sys
from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import QAbstractNativeEventFilter, QCoreApplication, QObject, Signal

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ParsedShortcut:
    raw: str
    ctrl: bool
    alt: bool
    shift: bool
    meta: bool
    key: str  # lowercase canonical key name, e.g. "space", "d", "f8", "escape"


# macOS virtual keycodes (ANSI layout, HIToolbox/Events.h)
_MAC_KEYCODES: dict[str, int] = {
    "a": 0x00, "s": 0x01, "d": 0x02, "f": 0x03, "h": 0x04, "g": 0x05, "z": 0x06,
    "x": 0x07, "c": 0x08, "v": 0x09, "b": 0x0B, "q": 0x0C, "w": 0x0D, "e": 0x0E,
    "r": 0x0F, "y": 0x10, "t": 0x11, "1": 0x12, "2": 0x13, "3": 0x14, "4": 0x15,
    "6": 0x16, "5": 0x17, "=": 0x18, "9": 0x19, "7": 0x1A, "-": 0x1B, "8": 0x1C,
    "0": 0x1D, "]": 0x1E, "o": 0x1F, "u": 0x20, "[": 0x21, "i": 0x22, "p": 0x23,
    "return": 0x24, "enter": 0x24, "l": 0x25, "j": 0x26, "'": 0x27, "k": 0x28,
    ";": 0x29, "\\": 0x2A, ",": 0x2B, "/": 0x2C, "n": 0x2D, "m": 0x2E, ".": 0x2F,
    "tab": 0x30, "space": 0x31, "`": 0x32, "backspace": 0x33, "escape": 0x35,
    "esc": 0x35,
    "f1": 0x7A, "f2": 0x78, "f3": 0x63, "f4": 0x76, "f5": 0x60, "f6": 0x61,
    "f7": 0x62, "f8": 0x64, "f9": 0x65, "f10": 0x6D, "f11": 0x67, "f12": 0x6F,
}

# Windows Virtual-Key codes
_WIN_VK: dict[str, int] = {
    "backspace": 0x08, "tab": 0x09, "return": 0x0D, "enter": 0x0D,
    "escape": 0x1B, "esc": 0x1B, "space": 0x20,
    **{chr(c): c for c in range(ord("0"), ord("9") + 1)},
    **{chr(c).lower(): c for c in range(ord("A"), ord("Z") + 1)},
    **{f"f{i}": 0x6F + i for i in range(1, 13)},
}


def parse_shortcut(spec: str) -> ParsedShortcut | None:
    """Parse a portable shortcut string like 'Alt+Space' or 'Ctrl+Shift+D'."""
    text = (spec or "").strip()
    if not text:
        return None

    parts = [p.strip() for p in text.split("+") if p.strip()]
    if not parts:
        return None

    ctrl = alt = shift = meta = False
    key = ""
    for part in parts:
        low = part.lower()
        if low in ("ctrl", "control"):
            ctrl = True
        elif low in ("alt", "option", "opt"):
            alt = True
        elif low == "shift":
            shift = True
        elif low in ("meta", "cmd", "command", "super", "win"):
            meta = True
        else:
            key = low

    if not key:
        return None
    if key == "esc":
        key = "escape"
    return ParsedShortcut(raw=text, ctrl=ctrl, alt=alt, shift=shift, meta=meta, key=key)


def format_shortcut_display(spec: str) -> str:
    """Format a portable shortcut string cleanly for the current OS UI."""
    parsed = parse_shortcut(spec)
    if parsed is None:
        return ""

    key_disp = parsed.key.upper() if len(parsed.key) == 1 or parsed.key.startswith("f") else parsed.key.capitalize()
    if key_disp == "Escape":
        key_disp = "Esc"

    if sys.platform == "darwin":
        # Note: Qt maps Meta -> Control and Ctrl -> Command on macOS QKeySequence,
        # while our canonical strings use Alt=Option, Ctrl=Control, Meta=Command.
        mods = ""
        if parsed.ctrl:
            mods += "⌃"
        if parsed.alt:
            mods += "⌥"
        if parsed.shift:
            mods += "⇧"
        if parsed.meta:
            mods += "⌘"
        return f"{mods}{key_disp}"

    tokens: list[str] = []
    if parsed.ctrl:
        tokens.append("Ctrl")
    if parsed.alt:
        tokens.append("Alt")
    if parsed.shift:
        tokens.append("Shift")
    if parsed.meta:
        tokens.append("Super" if sys.platform.startswith("linux") else "Win")
    tokens.append(key_disp)
    return "+".join(tokens)


# ---------------------------------------------------------------------------
# macOS Carbon RegisterEventHotKey backend
# ---------------------------------------------------------------------------

def _fourcc(code: str) -> int:
    raw = code.encode("ascii")
    return (raw[0] << 24) | (raw[1] << 16) | (raw[2] << 8) | raw[3]


class _EventTypeSpec(ctypes.Structure):
    _fields_ = [("eventClass", ctypes.c_uint32), ("eventKind", ctypes.c_uint32)]


class _EventHotKeyID(ctypes.Structure):
    _fields_ = [("signature", ctypes.c_uint32), ("id", ctypes.c_uint32)]


_CARBON_CALLBACK = ctypes.CFUNCTYPE(ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)


class _MacCarbonHotkeys:
    def __init__(self, on_trigger: Callable[[str], None]) -> None:
        self._on_trigger = on_trigger
        self._carbon = ctypes.CDLL("/System/Library/Frameworks/Carbon.framework/Carbon")
        self._configure_signatures()
        self._handler_ref = ctypes.c_void_p()
        self._callback_ref = None
        self._registered_refs: list[ctypes.c_void_p] = []
        self._id_to_action: dict[int, str] = {}
        self._next_id = 1
        self._sig = _fourcc("CTRN")

    def _configure_signatures(self) -> None:
        c = self._carbon
        c.GetApplicationEventTarget.restype = ctypes.c_void_p
        c.GetApplicationEventTarget.argtypes = []
        c.InstallEventHandler.restype = ctypes.c_int32
        c.InstallEventHandler.argtypes = [
            ctypes.c_void_p, _CARBON_CALLBACK, ctypes.c_uint32,
            ctypes.POINTER(_EventTypeSpec), ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p),
        ]
        c.RemoveEventHandler.restype = ctypes.c_int32
        c.RemoveEventHandler.argtypes = [ctypes.c_void_p]
        c.RegisterEventHotKey.restype = ctypes.c_int32
        c.RegisterEventHotKey.argtypes = [
            ctypes.c_uint32, ctypes.c_uint32, _EventHotKeyID,
            ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p),
        ]
        c.UnregisterEventHotKey.restype = ctypes.c_int32
        c.UnregisterEventHotKey.argtypes = [ctypes.c_void_p]
        c.GetEventParameter.restype = ctypes.c_int32
        c.GetEventParameter.argtypes = [
            ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32,
            ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_void_p,
        ]

    def _ensure_handler(self) -> bool:
        if self._handler_ref.value:
            return True

        kEventParamDirectObject = _fourcc("----")
        typeEventHotKeyID = _fourcc("hkid")

        @_CARBON_CALLBACK
        def _handler(next_handler, event, user_data):  # noqa: ANN001
            del next_handler, user_data
            hk_id = _EventHotKeyID()
            st = self._carbon.GetEventParameter(
                event,
                kEventParamDirectObject,
                typeEventHotKeyID,
                None,
                ctypes.sizeof(hk_id),
                None,
                ctypes.byref(hk_id),
            )
            if st == 0 and hk_id.signature == self._sig:
                action = self._id_to_action.get(int(hk_id.id))
                if action:
                    try:
                        self._on_trigger(action)
                    except Exception:
                        logger.exception("Error handling hotkey action '%s'", action)
            return 0

        self._callback_ref = _handler
        spec = _EventTypeSpec(_fourcc("keyb"), 5)  # kEventClassKeyboard, kEventHotKeyPressed
        target = self._carbon.GetApplicationEventTarget()
        st = self._carbon.InstallEventHandler(
            target, self._callback_ref, 1, ctypes.byref(spec), None, ctypes.byref(self._handler_ref)
        )
        return st == 0

    def register(self, action: str, shortcut: ParsedShortcut) -> tuple[bool, str]:
        keycode = _MAC_KEYCODES.get(shortcut.key)
        if keycode is None:
            return False, f"Unsupported key '{shortcut.key}' on macOS."

        if not self._ensure_handler():
            return False, "Failed to install macOS Carbon hotkey handler."

        # Carbon modifier masks: cmdKey=0x0100, shiftKey=0x0200, optionKey=0x0800, controlKey=0x1000
        mods = 0
        if shortcut.meta:
            mods |= 0x0100
        if shortcut.shift:
            mods |= 0x0200
        if shortcut.alt:
            mods |= 0x0800
        if shortcut.ctrl:
            mods |= 0x1000

        hk_num = self._next_id
        self._next_id += 1
        hk_id = _EventHotKeyID(self._sig, hk_num)
        hk_ref = ctypes.c_void_p()
        target = self._carbon.GetApplicationEventTarget()
        st = self._carbon.RegisterEventHotKey(keycode, mods, hk_id, target, 0, ctypes.byref(hk_ref))
        if st != 0:
            return False, f"macOS could not register '{shortcut.raw}' (may conflict with another shortcut, err={st})."

        self._registered_refs.append(hk_ref)
        self._id_to_action[hk_num] = action
        return True, "Registered via macOS Carbon HotKey"

    def unregister_all(self) -> None:
        for ref in self._registered_refs:
            if ref.value:
                self._carbon.UnregisterEventHotKey(ref)
        self._registered_refs.clear()
        self._id_to_action.clear()
        if self._handler_ref.value:
            self._carbon.RemoveEventHandler(self._handler_ref)
            self._handler_ref = ctypes.c_void_p()
            self._callback_ref = None


# ---------------------------------------------------------------------------
# Windows RegisterHotKey + Qt NativeEventFilter backend
# ---------------------------------------------------------------------------

class _WinHotkeyFilter(QAbstractNativeEventFilter):
    WM_HOTKEY = 0x0312

    def __init__(self, on_id: Callable[[int], None]) -> None:
        super().__init__()
        self._on_id = on_id

    def nativeEventFilter(self, eventType, message):  # noqa: ANN001, N802
        if eventType in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            try:
                import ctypes.wintypes as wt

                msg = wt.MSG.from_address(int(message))
                if msg.message == self.WM_HOTKEY:
                    self._on_id(int(msg.wParam))
                    return True, 0
            except Exception:
                pass
        return False, 0


class _WinHotkeys:
    def __init__(self, on_trigger: Callable[[str], None]) -> None:
        self._on_trigger = on_trigger
        self._id_to_action: dict[int, str] = {}
        self._next_id = 100
        self._filter = _WinHotkeyFilter(self._dispatch)
        self._installed = False

    def _dispatch(self, hk_id: int) -> None:
        action = self._id_to_action.get(hk_id)
        if action:
            self._on_trigger(action)

    def register(self, action: str, shortcut: ParsedShortcut) -> tuple[bool, str]:
        vk = _WIN_VK.get(shortcut.key)
        if vk is None:
            return False, f"Unsupported key '{shortcut.key}' on Windows."

        if not self._installed:
            app = QCoreApplication.instance()
            if app is not None:
                app.installNativeEventFilter(self._filter)
                self._installed = True

        # MOD_ALT=0x0001, MOD_CONTROL=0x0002, MOD_SHIFT=0x0004, MOD_WIN=0x0008, MOD_NOREPEAT=0x4000
        mods = 0x4000
        if shortcut.alt:
            mods |= 0x0001
        if shortcut.ctrl:
            mods |= 0x0002
        if shortcut.shift:
            mods |= 0x0004
        if shortcut.meta:
            mods |= 0x0008

        hk_id = self._next_id
        self._next_id += 1
        ok = bool(ctypes.windll.user32.RegisterHotKey(None, hk_id, mods, vk))
        if not ok:
            return False, f"Windows could not register '{shortcut.raw}' (already in use)."
        self._id_to_action[hk_id] = action
        return True, "Registered via Windows RegisterHotKey"

    def unregister_all(self) -> None:
        for hk_id in list(self._id_to_action):
            try:
                ctypes.windll.user32.UnregisterHotKey(None, hk_id)
            except Exception:
                pass
        self._id_to_action.clear()
        if self._installed:
            app = QCoreApplication.instance()
            if app is not None:
                app.removeNativeEventFilter(self._filter)
            self._installed = False


# ---------------------------------------------------------------------------
# Linux pynput GlobalHotKeys backend (X11)
# ---------------------------------------------------------------------------

def _to_pynput_combo(shortcut: ParsedShortcut) -> str:
    parts: list[str] = []
    if shortcut.ctrl:
        parts.append("<ctrl>")
    if shortcut.alt:
        parts.append("<alt>")
    if shortcut.shift:
        parts.append("<shift>")
    if shortcut.meta:
        parts.append("<cmd>")
    if len(shortcut.key) == 1:
        parts.append(shortcut.key)
    else:
        parts.append(f"<{shortcut.key}>")
    return "+".join(parts)


class _LinuxHotkeys:
    def __init__(self, on_trigger: Callable[[str], None]) -> None:
        self._on_trigger = on_trigger
        self._listener = None
        self._bindings: dict[str, Callable[[], None]] = {}

    def register(self, action: str, shortcut: ParsedShortcut) -> tuple[bool, str]:
        if os.environ.get("WAYLAND_DISPLAY") and not os.environ.get("DISPLAY"):
            return False, "Wayland blocks app-level global hotkeys; bind 'transcriber-ctl toggle' in your compositor."
        combo = _to_pynput_combo(shortcut)
        self._bindings[combo] = lambda a=action: self._on_trigger(a)
        return True, "Queued for X11 GlobalHotKeys"

    def commit(self) -> None:
        if not self._bindings:
            return
        try:
            from pynput.keyboard import GlobalHotKeys

            self._listener = GlobalHotKeys(self._bindings)
            self._listener.daemon = True
            self._listener.start()
        except Exception as exc:
            logger.warning("Could not start Linux X11 GlobalHotKeys: %s", exc)

    def unregister_all(self) -> None:
        if self._listener is not None:
            try:
                self._listener.stop()
            except Exception:
                pass
            self._listener = None
        self._bindings.clear()


# ---------------------------------------------------------------------------
# Public Cross-Platform Manager
# ---------------------------------------------------------------------------

class GlobalHotkeyManager(QObject):
    """Registers and dispatches global shortcuts onto the Qt main thread."""

    triggered = Signal(str)  # action name: "toggle" | "mode" | "cancel"

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._backend = None
        self._status: dict[str, str] = {}

    @property
    def status(self) -> dict[str, str]:
        return dict(self._status)

    def _create_backend(self):
        emit = self.triggered.emit
        if sys.platform == "darwin":
            return _MacCarbonHotkeys(emit)
        if os.name == "nt":
            return _WinHotkeys(emit)
        return _LinuxHotkeys(emit)

    def apply(self, bindings: dict[str, str], *, enabled: bool = True) -> dict[str, str]:
        """Replace active global shortcut bindings (`{action: shortcut_spec}`)."""
        self.clear()
        self._status = {}
        if not enabled:
            return {}

        try:
            backend = self._create_backend()
        except Exception as exc:
            logger.warning("Global hotkey backend unavailable: %s", exc)
            self._status = {action: f"Unavailable: {exc}" for action in bindings}
            return dict(self._status)

        self._backend = backend
        for action, spec in bindings.items():
            if not spec or not spec.strip():
                continue
            parsed = parse_shortcut(spec)
            if parsed is None:
                self._status[action] = f"Invalid shortcut: '{spec}'"
                continue
            ok, msg = backend.register(action, parsed)
            self._status[action] = "Active" if ok else msg
            if ok:
                logger.info("Registered global shortcut '%s' -> %s", spec, action)
            else:
                logger.warning("Shortcut '%s' (%s): %s", spec, action, msg)

        if hasattr(backend, "commit"):
            backend.commit()

        return dict(self._status)

    def clear(self) -> None:
        if self._backend is not None:
            try:
                self._backend.unregister_all()
            except Exception:
                pass
            self._backend = None
        self._status.clear()
