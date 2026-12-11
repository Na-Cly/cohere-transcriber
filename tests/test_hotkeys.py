"""Tests for cross-platform overlay global shortcut parsing and registration."""

from __future__ import annotations

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from transcriber.hotkeys import GlobalHotkeyManager, format_shortcut_display, parse_shortcut


def test_parse_shortcut_variants():
    p1 = parse_shortcut("Alt+Space")
    assert p1 is not None
    assert p1.alt is True and p1.ctrl is False and p1.key == "space"

    p2 = parse_shortcut("Meta+Shift+D")
    assert p2 is not None
    assert p2.meta is True and p2.shift is True and p2.key == "d"

    p3 = parse_shortcut("Alt+Esc")
    assert p3 is not None
    assert p3.key == "escape"

    assert parse_shortcut("") is None
    assert parse_shortcut("Ctrl+Alt") is None


def test_format_shortcut_display():
    disp = format_shortcut_display("Alt+Space")
    if sys.platform == "darwin":
        assert disp == "⌥Space"
    else:
        assert disp == "Alt+Space"


def test_global_hotkey_manager_register_and_clear():
    app = QApplication.instance() or QApplication([])
    del app
    mgr = GlobalHotkeyManager()
    status = mgr.apply(
        {"toggle": "Alt+Space", "cancel": "Alt+Escape", "overlay": "Alt+Shift+H"},
        enabled=True,
    )
    if sys.platform == "darwin":
        assert status["toggle"] == "Active"
        assert status["cancel"] == "Active"
        assert status["overlay"] == "Active"
    mgr.clear()
    assert mgr.status == {}
