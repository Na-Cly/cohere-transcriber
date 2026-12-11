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


def _ai_free_dialog(monkeypatch, settings=None) -> "SettingsDialog":
    """A Settings dialog with the system probes stubbed out."""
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
    return SettingsDialog(settings or AppSettings())


def test_settings_dialog_lists_both_checkpoints(monkeypatch):
    from transcriber.models import MODEL_SPECS

    dialog = _ai_free_dialog(monkeypatch)
    labels = [dialog._model_combo.itemText(i) for i in range(dialog._model_combo.count())]
    assert any("Nano" in label and "450M" in label for label in labels)
    assert any("Cohere Transcribe 2 —" in label and "2B" in label for label in labels)
    assert labels[-1].startswith("Custom")

    for spec in MODEL_SPECS:
        assert dialog._model_combo.findData(spec.repo_id) >= 0
    dialog.close()


def test_choosing_the_full_model_is_saved_and_reloads(monkeypatch):
    from transcriber.models import MODEL_BY_KEY

    full = MODEL_BY_KEY["full"]
    dialog = _ai_free_dialog(monkeypatch)
    dialog._model_combo.setCurrentIndex(dialog._model_combo.findData(full.repo_id))
    assert dialog._model_id_edit.isEnabled() is False
    assert "4.3 GB" in dialog._model_note.text()

    saved: list[AppSettings] = []
    dialog.settings_saved.connect(saved.append)
    dialog._on_save()
    assert saved and saved[0].model_id == full.repo_id
    dialog.close()


def test_custom_model_id_is_used_verbatim(monkeypatch):
    dialog = _ai_free_dialog(monkeypatch)
    custom_index = dialog._model_combo.findData(settings_dialog_sentinel())
    dialog._model_combo.setCurrentIndex(custom_index)
    assert dialog._model_id_edit.isEnabled() is True
    dialog._model_id_edit.setText("someone/cohere-transcribe-2.0-ft")

    saved: list[AppSettings] = []
    dialog.settings_saved.connect(saved.append)
    dialog._on_save()
    assert saved and saved[0].model_id == "someone/cohere-transcribe-2.0-ft"
    dialog.close()


def test_empty_custom_model_id_blocks_the_save(monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    dialog = _ai_free_dialog(monkeypatch)
    dialog._model_combo.setCurrentIndex(dialog._model_combo.findData(settings_dialog_sentinel()))
    dialog._model_id_edit.setText("")

    warnings: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: warnings.append(a[1])))
    saved: list[AppSettings] = []
    dialog.settings_saved.connect(saved.append)
    dialog._on_save()

    assert warnings == ["Speech Model Missing"]
    assert saved == []
    dialog.close()


def test_saved_model_is_preselected_after_reopening(monkeypatch):
    from transcriber.models import MODEL_BY_KEY

    settings = AppSettings(model_id=MODEL_BY_KEY["full"].repo_id)
    dialog = _ai_free_dialog(monkeypatch, settings)
    assert dialog._selected_model_id() == MODEL_BY_KEY["full"].repo_id
    assert dialog._model_id_edit.isEnabled() is False

    # A key ("full") or an unknown id from a hand-edited settings.json also load.
    dialog.close()
    keyed = _ai_free_dialog(monkeypatch, AppSettings(model_id="nano"))
    assert keyed._selected_model_id() == MODEL_BY_KEY["nano"].repo_id
    keyed.close()

    unknown = _ai_free_dialog(monkeypatch, AppSettings(model_id="someone/other-asr"))
    assert unknown._selected_model_id() == "someone/other-asr"
    assert unknown._model_id_edit.isEnabled() is True
    unknown.close()


def settings_dialog_sentinel() -> str:
    from transcriber.ui.settings_dialog import CUSTOM_MODEL_SENTINEL

    return CUSTOM_MODEL_SENTINEL
