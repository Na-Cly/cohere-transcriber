"""Headless PySide6 smoke tests for DictationOverlay, SettingsDialog, and TrayController."""

from __future__ import annotations

import os

import pytest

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


def test_settings_dialog_ai_cleanup_tab_defaults_and_save(monkeypatch):
    _ensure_qapp()
    from transcriber.permissions import PermissionReport, PermissionStatus
    from transcriber.postprocess import get_preset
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

    dialog = SettingsDialog(AppSettings(), ipc_endpoint="http://127.0.0.1:12345/v1/command")
    assert dialog._tabs.count() == 5
    assert dialog._tabs.tabText(2) == "AI Cleanup"

    # Choosing a hosted preset fills its endpoint, model, and env var.
    dialog._ai_preset_combo.setCurrentIndex(dialog._ai_preset_combo.findData("anthropic"))
    preset = get_preset("anthropic")
    assert dialog._ai_base_url_edit.text() == preset.base_url
    assert dialog._ai_model_edit.text() == preset.model
    assert dialog._ai_key_env_edit.text() == preset.api_key_env
    assert dialog._collect_postprocess_config().style == "anthropic"

    # Enabling with a missing key must block the save, not silently store nothing.
    dialog._ai_enabled_chk.setChecked(True)
    dialog._ai_key_env_edit.setText("")
    with pytest.raises(ValueError, match="API key"):
        dialog._collect_postprocess_config(strict=True)

    # A keyless loopback endpoint saves.
    dialog._ai_preset_combo.setCurrentIndex(dialog._ai_preset_combo.findData("local"))
    dialog._ai_model_edit.setText("qwen3")
    dialog._ai_key_edit.setText("")
    dialog._ai_timeout_spin.setValue(6.5)
    saved: list[AppSettings] = []
    dialog.settings_saved.connect(saved.append)
    dialog._on_save()

    assert saved and saved[0].postprocess.enabled is True
    assert saved[0].postprocess.base_url == get_preset("local").base_url
    assert saved[0].postprocess.model == "qwen3"
    assert saved[0].postprocess.timeout_s == 6.5
    dialog.close()


def test_overlay_shows_ai_cleanup_badge():
    _ensure_qapp()
    overlay = DictationOverlay()
    overlay.update_preview(
        TranscriptPreview(text="Hello.", raw_text="hello", applied_overrides=(), ai_cleaned=True)
    )
    assert overlay._ai_label.isVisibleTo(overlay)
    overlay.update_preview(
        TranscriptPreview(text="Hello.", raw_text="hello", applied_overrides=(), ai_cleaned=False)
    )
    assert not overlay._ai_label.isVisibleTo(overlay)
    overlay.close()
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


def test_overlay_clears_the_transcript_after_the_timeout():
    _ensure_qapp()
    from PySide6.QtCore import QElapsedTimer

    overlay = DictationOverlay()
    overlay.set_state(SessionState.IDLE, "Done")
    overlay.set_text_timeout(0.05)
    overlay.update_preview(
        TranscriptPreview(text="hello there", raw_text="hello there", applied_overrides=())
    )
    assert not overlay._preview_label.isHidden()

    waited = QElapsedTimer()
    waited.start()
    while waited.elapsed() < 1000 and not overlay._preview_label.isHidden():
        QApplication.processEvents()

    assert overlay._preview_label.isHidden()
    assert overlay._preview_label.text() == ""
    assert overlay._status_label.text() == "Ready"
    overlay.close()


def test_clearing_the_text_leaves_a_busy_state_alone():
    _ensure_qapp()
    overlay = DictationOverlay()
    overlay.set_state(SessionState.LISTENING)
    overlay.clear_transcript_text()

    assert overlay._status_label.text().startswith("Listening")
    overlay.close()


def test_overlay_keeps_the_transcript_when_the_timeout_is_zero():
    _ensure_qapp()
    from PySide6.QtCore import QElapsedTimer

    overlay = DictationOverlay()
    overlay.set_text_timeout(0)
    overlay.update_preview(
        TranscriptPreview(text="keep me", raw_text="keep me", applied_overrides=())
    )

    waited = QElapsedTimer()
    waited.start()
    while waited.elapsed() < 300:
        QApplication.processEvents()

    assert not overlay._preview_label.isHidden()
    assert overlay._text_timer.isActive() is False
    overlay.close()


def test_changing_the_timeout_restarts_the_clock():
    _ensure_qapp()
    overlay = DictationOverlay()
    overlay.set_text_timeout(60)
    overlay.update_preview(
        TranscriptPreview(text="read me", raw_text="read me", applied_overrides=())
    )

    assert overlay._text_timer.isActive()
    assert overlay._text_timer.interval() == 60000
    overlay.close()


def test_settings_dialog_round_trips_the_transcript_timeout(monkeypatch):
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
            platform="Linux",
            detail="Granted",
        ),
    )

    settings = AppSettings()
    settings.overlay_text_timeout_s = 12.0
    dialog = SettingsDialog(settings)
    assert dialog._text_timeout_spin.value() == 12.0

    dialog._text_timeout_spin.setValue(3)
    saved: list[AppSettings] = []
    dialog.settings_saved.connect(saved.append)
    dialog._on_save()
    assert saved and saved[0].overlay_text_timeout_s == 3.0
    dialog.close()


def test_settings_dialog_shows_the_keep_forever_label():
    _ensure_qapp()
    dialog = SettingsDialog(AppSettings())
    dialog._text_timeout_spin.setValue(0)
    assert dialog._text_timeout_spin.text() == "Keep until the next dictation"
    dialog.close()


def test_update_buttons_start_in_the_safe_state():
    """Install and Restart are inert until a check finds something to install."""
    _ensure_qapp()
    from transcriber import __version__

    dialog = SettingsDialog(AppSettings())

    assert __version__ in dialog._version_label.text()
    assert dialog._update_check_btn.isEnabled()
    assert not dialog._update_install_btn.isEnabled()
    assert dialog._update_restart_btn.isHidden()
    dialog.close()


def test_update_check_enables_the_install_button(monkeypatch):
    """A reported update arms Download and Install; a clean tree leaves it dark."""
    _ensure_qapp()
    import transcriber.ui.settings_dialog as dialog_module
    from transcriber.updater import STATE_AVAILABLE, STATE_CURRENT, UpdateStatus

    dialog = SettingsDialog(AppSettings())

    dialog._on_update_finished(
        UpdateStatus(STATE_CURRENT, "Up to date with origin/main.", local_sha="abc1234")
    )
    assert not dialog._update_install_btn.isEnabled()
    assert "abc1234" in dialog._version_label.text()

    dialog._on_update_finished(
        UpdateStatus(STATE_AVAILABLE, "2 new commit(s) on origin/main.", local_sha="abc1234")
    )
    assert dialog._update_install_btn.isEnabled()
    assert "2 new commit" in dialog._update_status.text()
    dialog.close()


def test_update_result_offers_a_restart(monkeypatch):
    """A finished pull shows the log and reveals Restart Now, without restarting anything."""
    _ensure_qapp()
    from transcriber.updater import UpdateResult

    dialog = SettingsDialog(AppSettings())
    restarted: list[bool] = []
    dialog.restart_requested.connect(lambda: restarted.append(True))

    dialog._on_update_finished(
        UpdateResult(True, "Updated aaa1111 -> bbb2222 (3 file(s) changed). Restart to use it.", "a.py", True)
    )

    assert not dialog._update_restart_btn.isHidden()
    assert "a.py" in dialog._update_log.toPlainText()
    assert bool(restarted) is False  # only the button may emit, never the result handler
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
