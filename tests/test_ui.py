"""Headless PySide6 smoke tests for DictationOverlay, SettingsDialog, and TrayController."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from transcriber.config import AppSettings, ReplacementRule
from transcriber.replacements import AppliedOverride
from transcriber.session import SessionState, TranscriptPreview
from transcriber.ui.overlay import DictationOverlay
from transcriber.ui.settings_dialog import SettingsDialog


def _ensure_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_overlay_updates_state_and_preview():
    _ensure_qapp()
    overlay = DictationOverlay()
    overlay.set_state(SessionState.LISTENING, "Listening")
    overlay.push_audio_level(0.05)
    overlay.update_preview(
        TranscriptPreview(
            text="Hello Cohere Transcribe",
            raw_text="hello cohere transcribe",
            applied_overrides=(
                AppliedOverride(
                    source="cohere transcribe",
                    matched_text="cohere transcribe",
                    replacement="Cohere Transcribe",
                ),
            ),
        )
    )
    assert "Overrides applied" in overlay._override_label.text()
    overlay.close()


def test_settings_dialog_override_tester(monkeypatch):
    _ensure_qapp()
    from transcriber.permissions import PermissionReport, PermissionStatus
    from transcriber.ui import settings_dialog

    monkeypatch.setattr(settings_dialog, "list_microphones", lambda: [])
    monkeypatch.setattr(
        settings_dialog,
        "check_permissions",
        lambda: PermissionReport(
            microphone=PermissionStatus.GRANTED,
            accessibility=PermissionStatus.GRANTED,
            platform="macOS",
            detail="Granted",
        ),
    )

    settings = AppSettings(
        replacements=[ReplacementRule(source="cohere nano", replacement="Cohere Transcribe 2 Nano")]
    )
    dialog = SettingsDialog(settings, ipc_endpoint="http://127.0.0.1:12345/v1/command")
    dialog._test_input.setText("using cohere nano today")
    assert "Cohere Transcribe 2 Nano" in dialog._test_output.text()
    dialog.close()


def test_tray_controller_updates_icon_and_overlay_toggle_label():
    _ensure_qapp()
    from transcriber.ui.tray import TrayController

    tray = TrayController()
    tray.set_shortcuts(enabled=True, toggle="Alt+Space", overlay="Alt+Shift+H")
    tray.set_overlay_visible(False)
    assert "Show Overlay" in tray._overlay_action.text()

    tray.set_state(SessionState.LISTENING, "Listening")
    assert tray._pulse_timer.isActive()
    assert "Stop Dictation" in tray._toggle_action.text()

    tray.set_state(SessionState.IDLE, "Ready")
    assert not tray._pulse_timer.isActive()
    assert "Start Dictation" in tray._toggle_action.text()
    tray.hide()


def test_create_shortcut_button_reports_the_path(monkeypatch, tmp_path):
    """The button must show where the launcher went, and must not open a modal dialog in tests."""
    _ensure_qapp()
    from PySide6.QtWidgets import QMessageBox

    import transcriber.ui.settings_dialog as dialog_module

    written = tmp_path / "cohere-transcriber.desktop"
    monkeypatch.setattr(dialog_module, "create_launcher", lambda: written)
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: None))
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: None))

    dialog = SettingsDialog(AppSettings())
    dialog._create_launcher()
    assert str(written) in dialog._launcher_status.text()
    dialog.close()


def test_create_shortcut_button_reports_a_failure(monkeypatch):
    _ensure_qapp()
    from PySide6.QtWidgets import QMessageBox

    import transcriber.ui.settings_dialog as dialog_module

    def boom():
        raise dialog_module.LauncherError("no Start Menu folder")

    monkeypatch.setattr(dialog_module, "create_launcher", boom)
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: None))

    dialog = SettingsDialog(AppSettings())
    dialog._create_launcher()
    assert "no Start Menu folder" in dialog._launcher_status.text()
    assert dialog._launcher_btn.isEnabled()
    dialog.close()
