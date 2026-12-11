"""Cross-platform Settings dialog: Audio/Mic, Model, Text Replacements, Shortcuts, Permissions."""

from __future__ import annotations

import copy
import shutil
import sys
import threading
from pathlib import Path
from urllib.parse import urlsplit

from PySide6.QtCore import Qt, QObject, QTimer, Signal
from PySide6.QtGui import QGuiApplication, QKeySequence
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QKeySequenceEdit,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSlider,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..audio import AudioRecorder, list_microphones
from ..config import (
    SHORTCUT_DEFAULTS,
    SUPPORTED_LANGUAGES,
    AppSettings,
    ReplacementRule,
    export_rules,
    import_rules,
)
from ..launcher import LauncherError, create_launcher
from ..permissions import (
    PermissionReport,
    PermissionStatus,
    check_permissions,
    open_os_accessibility_settings,
    open_os_microphone_settings,
    request_accessibility_permission,
    request_microphone_permission,
)
from ..models import MODEL_SPECS, get_model_spec
from ..postprocess import (
    DEFAULT_SYSTEM_PROMPT,
    PROVIDER_PRESETS,
    PostProcessConfig,
    PostProcessor,
    PostProcessResult,
    get_preset,
)
from ..replacements import TextReplacementEngine, validate_rule
from ..updater import (
    STATE_AVAILABLE,
    STATE_UNKNOWN,
    UpdateResult,
    UpdateStatus,
    apply as apply_update,
    check as check_for_update,
)
from .styles import APP_STYLESHEET


CUSTOM_MODEL_SENTINEL = "__custom__"


def _muted_label(text: str) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    label.setObjectName("MutedLabel")
    return label


def _resolve_ctl_command() -> str:
    """Return the most reliable command path for invoking `transcriber-ctl`."""
    found = shutil.which("transcriber-ctl")
    if found:
        return found
    candidate = Path(sys.executable).resolve().parent / (
        "transcriber-ctl.exe" if sys.platform == "win32" else "transcriber-ctl"
    )
    if candidate.exists():
        return str(candidate)
    return f"{sys.executable} -m transcriber.ctl"


AI_TEST_SAMPLE = (
    "so um i think we should move the release to friday — no wait, thursday, "
    "and uh let me know if that works for you"
)


class _PostProcessProbe(QObject):
    """Carries a Test-button result back from the worker thread to the GUI thread."""

    finished = Signal(object)  # PostProcessResult


class _UpdateProbe(QObject):
    """Carries an update check or an update run back to the GUI thread."""

    finished = Signal(object)  # UpdateStatus or UpdateResult


class SettingsDialog(QDialog):
    """Multi-tab cross-platform configuration window."""

    settings_saved = Signal(object)  # emits AppSettings
    restart_requested = Signal()  # the user asked to relaunch after an update

    def __init__(
        self,
        settings: AppSettings,
        *,
        ipc_endpoint: str = "",
        hotkey_status: dict[str, str] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("SettingsRoot")
        self.setWindowTitle("Cohere Transcriber — Settings")
        self.setMinimumSize(760, 560)
        self.setStyleSheet(APP_STYLESHEET)

        self._settings = copy.deepcopy(settings)
        self._ipc_endpoint = ipc_endpoint
        self._hotkey_status = dict(hotkey_status or {})
        self._test_recorder: AudioRecorder | None = None
        self._test_level = 0.0
        self._probe_result = _PostProcessProbe(self)
        self._probe_result.finished.connect(self._on_probe_finished)
        self._probe_running = False
        self._update_probe = _UpdateProbe(self)
        self._update_probe.finished.connect(self._on_update_finished)
        self._update_busy = False
        self._update_ready = False
        self._level_timer = QTimer(self)
        self._level_timer.setInterval(50)
        self._level_timer.timeout.connect(self._refresh_mic_meter)

        self._build_ui()
        self._load_into_widgets()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(12)

        self._tabs = QTabWidget(self)
        self._tabs.addTab(self._build_general_tab(), "Audio && Model")
        self._tabs.addTab(self._build_replacements_tab(), "Text Replacements")
        self._tabs.addTab(self._build_postprocess_tab(), "AI Cleanup")
        self._tabs.addTab(self._build_shortcuts_tab(), "Shortcuts")
        self._tabs.addTab(self._build_permissions_tab(), "Permissions")
        root.addWidget(self._tabs, stretch=1)

        footer = QHBoxLayout()
        footer.addStretch(1)

        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        footer.addWidget(cancel_btn)

        save_btn = QPushButton("Save Settings")
        save_btn.setObjectName("PrimaryButton")
        save_btn.clicked.connect(self._on_save)
        footer.addWidget(save_btn)
        root.addLayout(footer)

    # -----------------------------------------------------------------------
    # Tab 1: Audio & Model
    # -----------------------------------------------------------------------

    def _build_general_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setSpacing(10)

        mic_group = QGroupBox("Microphone Input")
        mic_form = QFormLayout(mic_group)

        mic_row = QHBoxLayout()
        self._mic_combo = QComboBox()
        mic_row.addWidget(self._mic_combo, stretch=1)

        refresh_btn = QPushButton("Refresh")
        refresh_btn.clicked.connect(self._populate_microphones)
        mic_row.addWidget(refresh_btn)

        self._mic_test_btn = QPushButton("Test Mic")
        self._mic_test_btn.setCheckable(True)
        self._mic_test_btn.toggled.connect(self._toggle_mic_test)
        mic_row.addWidget(self._mic_test_btn)
        mic_form.addRow("Microphone:", mic_row)

        self._mic_meter = QProgressBar()
        self._mic_meter.setRange(0, 100)
        self._mic_meter.setValue(0)
        self._mic_meter.setTextVisible(False)
        mic_form.addRow("Input Level:", self._mic_meter)
        layout.addWidget(mic_group)

        model_group = QGroupBox("Speech Model, Language & Text Injection")
        model_form = QFormLayout(model_group)

        self._model_combo = QComboBox()
        for spec in MODEL_SPECS:
            self._model_combo.addItem(
                f"{spec.label} — {spec.params} params, {spec.download_gb:g} GB", spec.repo_id
            )
        self._model_combo.addItem("Custom Hugging Face model id…", CUSTOM_MODEL_SENTINEL)
        self._model_combo.currentIndexChanged.connect(self._on_model_selected)
        model_form.addRow("Speech model:", self._model_combo)

        self._model_id_edit = QLineEdit()
        self._model_id_edit.setPlaceholderText("org/model on Hugging Face, e.g. CohereLabs/cohere-transcribe-2.0")
        self._model_id_edit.setEnabled(False)
        self._model_id_edit.textChanged.connect(self._refresh_model_note)
        model_form.addRow("Model id:", self._model_id_edit)

        self._model_note = QLabel("")
        self._model_note.setWordWrap(True)
        self._model_note.setObjectName("MutedLabel")
        model_form.addRow("", self._model_note)
        model_form.addRow(
            "",
            _muted_label(
                "Saved per machine in settings.json, so a desktop can run the full model "
                "while a laptop keeps Nano."
            ),
        )

        self._lang_combo = QComboBox()
        for code, label in SUPPORTED_LANGUAGES.items():
            self._lang_combo.addItem(f"{label} ({code})", code)
        model_form.addRow("Language:", self._lang_combo)

        self._transcript_mode_combo = QComboBox()
        self._transcript_mode_combo.addItem("Clean — strips fillers like 'uh' (recommended for dictation)", "clean")
        self._transcript_mode_combo.addItem("Verbatim — keeps fillers and repetitions as spoken", "verbatim")
        model_form.addRow("Transcript Style:", self._transcript_mode_combo)

        self._device_combo = QComboBox()
        self._device_combo.addItem("Auto (CUDA / Apple MPS / CPU)", "auto")
        self._device_combo.addItem("Apple Silicon (MPS)", "mps")
        self._device_combo.addItem("NVIDIA GPU (CUDA)", "cuda")
        self._device_combo.addItem("CPU", "cpu")
        model_form.addRow("Compute Device:", self._device_combo)

        self._injection_combo = QComboBox()
        self._injection_combo.addItem("Auto (recommended — Unicode-safe typing)", "auto")
        self._injection_combo.addItem("Clipboard Paste (preserves clipboard, best for all 14 languages)", "paste")
        self._injection_combo.addItem("Direct Keystrokes (best for terminals)", "keystrokes")
        model_form.addRow("Typing Method:", self._injection_combo)

        opts_row = QHBoxLayout()
        self._trailing_space_chk = QCheckBox("Append trailing space after utterances")
        self._hide_idle_chk = QCheckBox("Hide floating overlay while idle")
        opts_row.addWidget(self._trailing_space_chk)
        opts_row.addWidget(self._hide_idle_chk)
        model_form.addRow("Behavior:", opts_row)

        self._opacity_slider = QSlider(Qt.Orientation.Horizontal)
        self._opacity_slider.setRange(50, 100)
        model_form.addRow("Overlay Opacity:", self._opacity_slider)

        self._text_timeout_spin = QDoubleSpinBox()
        self._text_timeout_spin.setRange(0.0, 600.0)
        self._text_timeout_spin.setSingleStep(1.0)
        self._text_timeout_spin.setDecimals(0)
        self._text_timeout_spin.setSuffix(" s")
        self._text_timeout_spin.setSpecialValueText("Keep until the next dictation")
        model_form.addRow("Clear Transcript After:", self._text_timeout_spin)

        layout.addWidget(model_group)

        launcher_group = QGroupBox("Application Shortcut")
        launcher_layout = QVBoxLayout(launcher_group)
        launcher_row = QHBoxLayout()
        self._launcher_btn = QPushButton("Create Shortcut")
        self._launcher_btn.clicked.connect(self._create_launcher)
        launcher_row.addWidget(self._launcher_btn)
        launcher_row.addStretch(1)
        launcher_layout.addLayout(launcher_row)

        self._launcher_status = QLabel(
            "Adds Cohere Transcriber to the Start Menu on Windows, to ~/Applications on macOS, "
            "and to the application menu on Linux. No terminal needed after this."
        )
        self._launcher_status.setWordWrap(True)
        self._launcher_status.setObjectName("MutedLabel")
        launcher_layout.addWidget(self._launcher_status)
        layout.addWidget(launcher_group)

        updates_group = QGroupBox("Updates")
        updates_layout = QVBoxLayout(updates_group)

        updates_row = QHBoxLayout()
        self._version_label = QLabel(f"Version {__version__}")
        self._version_label.setObjectName("MutedLabel")
        updates_row.addWidget(self._version_label)
        updates_row.addStretch(1)

        self._update_check_btn = QPushButton("Check for Updates")
        self._update_check_btn.clicked.connect(self._check_for_updates)
        updates_row.addWidget(self._update_check_btn)

        self._update_install_btn = QPushButton("Download and Install")
        self._update_install_btn.setEnabled(False)
        self._update_install_btn.clicked.connect(self._install_update)
        updates_row.addWidget(self._update_install_btn)

        self._update_restart_btn = QPushButton("Restart Now")
        self._update_restart_btn.setVisible(False)
        self._update_restart_btn.clicked.connect(self.restart_requested.emit)
        updates_row.addWidget(self._update_restart_btn)
        updates_layout.addLayout(updates_row)

        self._update_status = QLabel(
            "Updates come from the git checkout this copy was installed from. "
            "No terminal needed. Restart the app afterwards to use the new code."
        )
        self._update_status.setWordWrap(True)
        self._update_status.setObjectName("MutedLabel")
        updates_layout.addWidget(self._update_status)

        self._update_log = QPlainTextEdit()
        self._update_log.setReadOnly(True)
        self._update_log.setMaximumHeight(130)
        self._update_log.setVisible(False)
        updates_layout.addWidget(self._update_log)

        layout.addWidget(updates_group)

        layout.addStretch(1)
        return page

    def _create_launcher(self) -> None:
        """Write the OS launcher and report the path, or the reason it failed."""
        self._launcher_btn.setEnabled(False)
        try:
            path = create_launcher()
        except LauncherError as error:
            self._launcher_status.setText(f"Could not create the shortcut. {error}")
            QMessageBox.warning(self, "Application Shortcut", str(error))
            return
        except Exception as error:  # never let a launcher problem close the dialog
            self._launcher_status.setText(f"Could not create the shortcut. {error}")
            QMessageBox.warning(self, "Application Shortcut", str(error))
            return
        finally:
            self._launcher_btn.setEnabled(True)

        self._launcher_status.setText(f"Shortcut created: {path}")
        QMessageBox.information(self, "Application Shortcut", f"Shortcut created:\n{path}")

    def _on_model_selected(self, _index: int) -> None:
        repo_id = str(self._model_combo.currentData() or "")
        custom = repo_id == CUSTOM_MODEL_SENTINEL
        self._model_id_edit.setEnabled(custom)
        if not custom:
            self._model_id_edit.setText(repo_id)
        self._refresh_model_note()

    def _refresh_model_note(self, *_args: object) -> None:
        if not hasattr(self, "_model_note"):
            return
        spec = get_model_spec(self._selected_model_id())
        if spec is None:
            typed = self._model_id_edit.text().strip()
            self._model_note.setText(
                f"Custom id: {typed or 'nothing typed yet'}. The app loads it as-is and downloads it "
                "on the first dictation; it must be a Cohere Transcribe 2 compatible checkpoint."
            )
            return
        self._model_note.setText(f"{spec.note} Best for: {spec.best_for}.")

    def _selected_model_id(self) -> str:
        repo_id = str(self._model_combo.currentData() or "")
        if repo_id == CUSTOM_MODEL_SENTINEL:
            return self._model_id_edit.text().strip()
        return repo_id

    # -----------------------------------------------------------------------
    # Updates (pull the git checkout this copy was installed from)
    # -----------------------------------------------------------------------

    def _begin_update(self, message: str) -> None:
        self._update_busy = True
        self._update_check_btn.setEnabled(False)
        self._update_install_btn.setEnabled(False)
        self._update_restart_btn.setVisible(False)
        self._update_log.setVisible(False)
        self._update_status.setText(message)

    def _emit_update_result(self, result: object) -> None:
        try:
            self._update_probe.finished.emit(result)
        except RuntimeError:
            pass  # dialog closed while the request was in flight

    def _check_for_updates(self) -> None:
        """Fetch origin on a worker thread and count the commits behind it."""
        if self._update_busy:
            return
        self._begin_update("Checking origin for new commits...")

        def _worker() -> None:
            try:
                result: object = check_for_update()
            except Exception as exc:  # noqa: BLE001 - report, never crash the worker
                result = UpdateStatus(STATE_UNKNOWN, str(exc))
            self._emit_update_result(result)

        threading.Thread(target=_worker, name="transcriber-update-check", daemon=True).start()

    def _install_update(self) -> None:
        """Pull the checkout, reinstall when the metadata moved, offer a restart."""
        if self._update_busy:
            return
        self._begin_update("Downloading and installing. Keep the app open until this finishes...")

        def _worker() -> None:
            try:
                result: object = apply_update()
            except Exception as exc:  # noqa: BLE001 - report, never crash the worker
                result = UpdateResult(False, str(exc))
            self._emit_update_result(result)

        threading.Thread(target=_worker, name="transcriber-update-install", daemon=True).start()

    def _on_update_finished(self, result: object | None) -> None:
        self._update_busy = False
        self._update_check_btn.setEnabled(True)

        if isinstance(result, UpdateStatus):
            if result.local_sha:
                self._version_label.setText(f"Version {__version__} · {result.local_sha}")
            self._update_status.setText(result.detail)
            self._update_install_btn.setEnabled(result.state == STATE_AVAILABLE)
            return

        if isinstance(result, UpdateResult):
            self._update_install_btn.setEnabled(False)
            self._update_status.setText(result.detail)
            if result.log:
                self._update_log.setPlainText(result.log)
                self._update_log.setVisible(True)
            self._update_restart_btn.setVisible(result.restart_needed)
            return

        self._update_status.setText("The update stopped without an answer. Check the log and try again.")

    # -----------------------------------------------------------------------
    # Tab 2: Text Replacements (Manual Overrides)
    # -----------------------------------------------------------------------

    def _build_replacements_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setSpacing(10)

        hint = QLabel(
            "Define manual overrides that replace text returned by the speech model. "
            "Use \\n in the Replace With column to insert line breaks."
        )
        hint.setWordWrap(True)
        hint.setObjectName("MutedLabel")
        layout.addWidget(hint)

        toolbar = QHBoxLayout()
        add_btn = QPushButton("+ Add Rule")
        add_btn.setObjectName("PrimaryButton")
        add_btn.clicked.connect(self._add_rule_row)
        toolbar.addWidget(add_btn)

        del_btn = QPushButton("Delete Selected")
        del_btn.setObjectName("DangerButton")
        del_btn.clicked.connect(self._delete_selected_rules)
        toolbar.addWidget(del_btn)

        up_btn = QPushButton("Move Up")
        up_btn.clicked.connect(lambda: self._move_selected_rule(-1))
        toolbar.addWidget(up_btn)

        down_btn = QPushButton("Move Down")
        down_btn.clicked.connect(lambda: self._move_selected_rule(1))
        toolbar.addWidget(down_btn)

        toolbar.addStretch(1)

        import_btn = QPushButton("Import JSON")
        import_btn.clicked.connect(self._import_rules_dialog)
        toolbar.addWidget(import_btn)

        export_btn = QPushButton("Export JSON")
        export_btn.clicked.connect(self._export_rules_dialog)
        toolbar.addWidget(export_btn)
        layout.addLayout(toolbar)

        self._rules_table = QTableWidget(0, 6)
        self._rules_table.setHorizontalHeaderLabels(
            ["On", "Spoken Trigger / Pattern", "Replace With", "Case", "Whole Word", "Regex"]
        )
        self._rules_table.setAlternatingRowColors(True)
        self._rules_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        header = self._rules_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        self._rules_table.itemChanged.connect(self._update_override_tester)
        layout.addWidget(self._rules_table, stretch=1)

        tester_group = QGroupBox("Override Tester")
        tester_layout = QVBoxLayout(tester_group)

        self._test_input = QLineEdit()
        self._test_input.setPlaceholderText(
            "Type sample model output here (e.g. 'hello cohere transcribe new line world') to preview overrides..."
        )
        self._test_input.textChanged.connect(self._update_override_tester)
        tester_layout.addWidget(self._test_input)

        self._test_output = QLabel("Preview output will appear here.")
        self._test_output.setWordWrap(True)
        self._test_output.setObjectName("CodeBlock")
        tester_layout.addWidget(self._test_output)
        layout.addWidget(tester_group)

        return page

    # -----------------------------------------------------------------------
    # Tab 3: AI Cleanup (optional post-ASR pass)
    # -----------------------------------------------------------------------

    def _build_postprocess_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setSpacing(10)

        hint = QLabel(
            "Optional second pass that fixes punctuation, casing, and names the speech model misheard. "
            "It runs before your replacement rules, and if the endpoint errors, times out, or answers "
            "with something implausible, the raw transcript is typed instead."
        )
        hint.setWordWrap(True)
        hint.setObjectName("MutedLabel")
        layout.addWidget(hint)

        self._ai_enabled_chk = QCheckBox("Clean up each transcript with an AI model before typing")
        self._ai_enabled_chk.toggled.connect(self._refresh_ai_summary)
        layout.addWidget(self._ai_enabled_chk)

        endpoint_group = QGroupBox("Endpoint")
        endpoint_form = QFormLayout(endpoint_group)

        self._ai_preset_combo = QComboBox()
        for preset in PROVIDER_PRESETS:
            self._ai_preset_combo.addItem(preset.label, preset.key)
        self._ai_preset_combo.currentIndexChanged.connect(self._on_preset_changed)
        endpoint_form.addRow("Provider:", self._ai_preset_combo)

        self._ai_preset_note = QLabel("")
        self._ai_preset_note.setWordWrap(True)
        self._ai_preset_note.setObjectName("MutedLabel")
        endpoint_form.addRow("", self._ai_preset_note)

        self._ai_base_url_edit = QLineEdit()
        self._ai_base_url_edit.setPlaceholderText("http://127.0.0.1:8080/v1")
        self._ai_base_url_edit.textChanged.connect(self._refresh_ai_summary)
        endpoint_form.addRow("Base URL:", self._ai_base_url_edit)

        self._ai_model_edit = QLineEdit()
        self._ai_model_edit.setPlaceholderText("model id, exactly as the endpoint spells it")
        self._ai_model_edit.textChanged.connect(self._refresh_ai_summary)
        endpoint_form.addRow("Model:", self._ai_model_edit)

        self._ai_key_edit = QLineEdit()
        self._ai_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self._ai_key_edit.setPlaceholderText("optional — leave empty for a keyless local server")
        self._ai_key_edit.setClearButtonEnabled(True)
        self._ai_key_edit.textChanged.connect(self._refresh_ai_summary)
        endpoint_form.addRow("API key:", self._ai_key_edit)

        self._ai_key_env_edit = QLineEdit()
        self._ai_key_env_edit.setPlaceholderText("e.g. OPENAI_API_KEY — wins over the key above")
        self._ai_key_env_edit.textChanged.connect(self._refresh_ai_summary)
        endpoint_form.addRow("API key env var:", self._ai_key_env_edit)

        self._ai_timeout_spin = QDoubleSpinBox()
        self._ai_timeout_spin.setRange(1.0, 60.0)
        self._ai_timeout_spin.setSingleStep(1.0)
        self._ai_timeout_spin.setDecimals(1)
        self._ai_timeout_spin.setSuffix(" s")
        endpoint_form.addRow("Timeout:", self._ai_timeout_spin)

        self._ai_max_tokens_spin = QSpinBox()
        self._ai_max_tokens_spin.setRange(0, 4096)
        self._ai_max_tokens_spin.setSingleStep(64)
        self._ai_max_tokens_spin.setSpecialValueText("Endpoint default")
        endpoint_form.addRow("Max output tokens:", self._ai_max_tokens_spin)

        key_note = QLabel(
            "The key is stored in settings.json inside your user config directory, which is created "
            "readable by your account only. Set the env var instead if you sync or share that file."
        )
        key_note.setWordWrap(True)
        key_note.setObjectName("MutedLabel")
        endpoint_form.addRow("", key_note)

        layout.addWidget(endpoint_group)

        prompt_group = QGroupBox("Prompt")
        prompt_layout = QVBoxLayout(prompt_group)

        self._ai_glossary_chk = QCheckBox(
            "Include my replacement rules as a glossary, so the model prefers those spellings"
        )
        prompt_layout.addWidget(self._ai_glossary_chk)

        self._ai_prompt_edit = QPlainTextEdit()
        self._ai_prompt_edit.setMinimumHeight(120)
        self._ai_prompt_edit.setPlaceholderText(DEFAULT_SYSTEM_PROMPT)
        prompt_layout.addWidget(self._ai_prompt_edit, stretch=1)

        prompt_row = QHBoxLayout()
        reset_prompt_btn = QPushButton("Reset Prompt to Default")
        reset_prompt_btn.clicked.connect(
            lambda: self._ai_prompt_edit.setPlainText(DEFAULT_SYSTEM_PROMPT)
        )
        prompt_row.addWidget(reset_prompt_btn)
        prompt_row.addStretch(1)
        prompt_layout.addLayout(prompt_row)
        layout.addWidget(prompt_group, stretch=1)

        test_row = QHBoxLayout()
        self._ai_test_btn = QPushButton("Test Endpoint")
        self._ai_test_btn.clicked.connect(self._probe_ai)
        test_row.addWidget(self._ai_test_btn)

        self._ai_summary_label = QLabel("")
        self._ai_summary_label.setWordWrap(True)
        self._ai_summary_label.setObjectName("MutedLabel")
        test_row.addWidget(self._ai_summary_label, stretch=1)
        layout.addLayout(test_row)

        self._ai_test_status = QLabel("")
        self._ai_test_status.setWordWrap(True)
        self._ai_test_status.setTextFormat(Qt.TextFormat.PlainText)
        self._ai_test_status.setObjectName("CodeBlock")
        self._ai_test_status.setVisible(False)
        layout.addWidget(self._ai_test_status)

        return page

    def _on_preset_changed(self, _index: int) -> None:
        key = str(self._ai_preset_combo.currentData() or "custom")
        preset = get_preset(key)
        if preset is None:
            return
        self._ai_base_url_edit.setText(preset.base_url)
        self._ai_model_edit.setText(preset.model)
        self._ai_key_env_edit.setText(preset.api_key_env)
        self._ai_preset_note.setText(preset.note)
        self._refresh_ai_summary()

    def _refresh_ai_summary(self, *_args: object) -> None:
        if not hasattr(self, "_ai_summary_label"):
            return
        try:
            config = self._collect_postprocess_config(strict=False)
            ready, reason = config.readiness()
        except Exception:  # noqa: BLE001 - a half-typed URL must not break the dialog
            return

        if not self._ai_enabled_chk.isChecked():
            text = "Off — transcripts never leave this machine."
        elif not ready:
            text = f"Needs attention before it can be saved: {reason}"
        elif config.is_loopback:
            text = f"Each dictation goes to {config.base_url} on this machine."
        else:
            host = urlsplit(config.base_url).hostname or config.base_url
            text = f"Each dictation is sent to {host}. The audio itself is never sent, only the transcript."
        self._ai_summary_label.setText(text)

    def _probe_ai(self) -> None:
        if self._probe_running:
            return
        config = self._collect_postprocess_config(strict=False)
        config.enabled = True
        processor = PostProcessor(config)
        self._probe_running = True
        self._ai_test_btn.setEnabled(False)
        self._ai_test_btn.setText("Testing...")
        self._ai_test_status.setVisible(True)
        self._ai_test_status.setText(f"Sending a sample sentence to {config.base_url}...")

        def _worker() -> None:
            try:
                result = processor.test_connection(AI_TEST_SAMPLE)
            except Exception as exc:  # noqa: BLE001 - report, never crash the probe thread
                result = PostProcessResult.unchanged(AI_TEST_SAMPLE, error=str(exc))
            try:
                self._probe_result.finished.emit(result)
            except RuntimeError:
                pass  # dialog closed while the request was in flight

        threading.Thread(target=_worker, name="transcriber-ai-probe", daemon=True).start()

    def _on_probe_finished(self, result: PostProcessResult | None) -> None:
        self._probe_running = False
        self._ai_test_btn.setEnabled(True)
        self._ai_test_btn.setText("Test Endpoint")
        if result is None:
            self._ai_test_status.setText("No response.")
            return
        if result.error:
            self._ai_test_status.setText(f"Failed: {result.error}")
            self._ai_test_status.setStyleSheet("color: #FCA5A5;")
            return
        self._ai_test_status.setStyleSheet("color: #A7F3D0;")
        self._ai_test_status.setText(f"OK in {result.elapsed_s:.2f} s -> {result.text}")

    def _collect_postprocess_config(self, *, strict: bool = False) -> PostProcessConfig:
        key = str(self._ai_preset_combo.currentData() or "custom")
        config = copy.deepcopy(self._settings.postprocess)
        config.enabled = self._ai_enabled_chk.isChecked()
        config.preset = key
        preset = get_preset(key)
        if preset is not None:
            config.style = preset.style
        config.base_url = self._ai_base_url_edit.text().strip()
        config.model = self._ai_model_edit.text().strip()
        config.api_key = self._ai_key_edit.text().strip()
        config.api_key_env = self._ai_key_env_edit.text().strip()
        config.timeout_s = float(self._ai_timeout_spin.value())
        config.max_output_tokens = int(self._ai_max_tokens_spin.value())
        config.include_rules_as_glossary = self._ai_glossary_chk.isChecked()
        config.system_prompt = self._ai_prompt_edit.toPlainText()
        config.validate()
        if strict and config.enabled:
            ready, reason = config.readiness()
            if not ready:
                raise ValueError(reason)
        return config

    def _load_postprocess_into_widgets(self) -> None:
        config = self._settings.postprocess
        self._ai_enabled_chk.setChecked(config.enabled)

        self._ai_preset_combo.blockSignals(True)
        index = self._ai_preset_combo.findData(config.preset)
        if index < 0:
            index = self._ai_preset_combo.findData("custom")
        self._ai_preset_combo.setCurrentIndex(max(0, index))
        self._ai_preset_combo.blockSignals(False)

        self._ai_base_url_edit.setText(config.base_url)
        self._ai_model_edit.setText(config.model)
        self._ai_key_edit.setText(config.api_key)
        self._ai_key_env_edit.setText(config.api_key_env)
        self._ai_timeout_spin.setValue(float(config.timeout_s))
        self._ai_max_tokens_spin.setValue(int(config.max_output_tokens))
        self._ai_glossary_chk.setChecked(config.include_rules_as_glossary)
        self._ai_prompt_edit.setPlainText(config.system_prompt)

        preset = get_preset(config.preset)
        self._ai_preset_note.setText(preset.note if preset is not None else "")
        self._refresh_ai_summary()

    # -----------------------------------------------------------------------
    # Tab 4: Overlay Keyboard Shortcuts (+ Optional External CLI Control)
    # -----------------------------------------------------------------------

    def _build_shortcuts_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setSpacing(10)

        hk_group = QGroupBox("Overlay Global Keyboard Shortcuts")
        hk_form = QFormLayout(hk_group)

        self._hotkeys_enabled_chk = QCheckBox(
            "Handle global keyboard shortcuts in the overlay (works from any app)"
        )
        hk_form.addRow(self._hotkeys_enabled_chk)

        self._toggle_key_edit = QKeySequenceEdit()
        self._toggle_key_edit.setMaximumSequenceLength(1)
        toggle_row = self._make_shortcut_row(self._toggle_key_edit, "toggle")
        hk_form.addRow("Toggle Dictation (Start / Stop):", toggle_row)

        self._cancel_key_edit = QKeySequenceEdit()
        self._cancel_key_edit.setMaximumSequenceLength(1)
        cancel_row = self._make_shortcut_row(self._cancel_key_edit, "cancel")
        hk_form.addRow("Cancel Dictation:", cancel_row)

        self._overlay_key_edit = QKeySequenceEdit()
        self._overlay_key_edit.setMaximumSequenceLength(1)
        overlay_row = self._make_shortcut_row(self._overlay_key_edit, "overlay")
        hk_form.addRow("Show / Hide Overlay:", overlay_row)

        reset_row = QHBoxLayout()
        reset_btn = QPushButton("Reset Default Shortcuts")
        reset_btn.clicked.connect(self._reset_default_shortcuts)
        reset_row.addWidget(reset_btn)
        reset_row.addStretch(1)
        hk_form.addRow("", reset_row)

        hint = QLabel(
            "Click any shortcut box and press your desired key combination. The defaults use three "
            "keys, because two-key combinations clash with other apps. Avoid Ctrl+Alt plus a letter: "
            "with an international keyboard layout that is AltGr and it types a character instead."
        )
        hint.setWordWrap(True)
        hint.setObjectName("MutedLabel")
        hk_form.addRow(hint)
        layout.addWidget(hk_group)

        ctl_cmd = _resolve_ctl_command()
        cmd_group = QGroupBox("Optional External CLI Control (for Scripting / Wayland)")
        cmd_layout = QVBoxLayout(cmd_group)

        for title, full_cmd in (
            ("Toggle Dictation ON / OFF:", f"{ctl_cmd} toggle"),
            ("Show / Hide Overlay:", f"{ctl_cmd} overlay"),
            ("Check Status (JSON):", f"{ctl_cmd} status"),
        ):
            cmd_layout.addWidget(QLabel(title))
            row = QHBoxLayout()
            line = QLineEdit(full_cmd)
            line.setReadOnly(True)
            row.addWidget(line, stretch=1)
            copy_btn = QPushButton("Copy")
            copy_btn.clicked.connect(lambda _checked=False, text=full_cmd: self._copy_text(text))
            row.addWidget(copy_btn)
            cmd_layout.addLayout(row)

        ipc_label = QLabel(
            f"Local IPC Endpoint: {self._ipc_endpoint or '127.0.0.1 (auto)'} • Authenticated via 0600 runtime token"
        )
        ipc_label.setObjectName("MutedLabel")
        cmd_layout.addWidget(ipc_label)
        layout.addWidget(cmd_group)
        layout.addStretch(1)
        return page

    def _make_shortcut_row(self, editor: QKeySequenceEdit, action_key: str) -> QHBoxLayout:
        row = QHBoxLayout()
        row.addWidget(editor, stretch=1)

        clear_btn = QPushButton("Clear")
        clear_btn.setFixedWidth(64)
        clear_btn.clicked.connect(editor.clear)
        row.addWidget(clear_btn)

        status_text = self._hotkey_status.get(action_key, "")
        status_label = QLabel(status_text)
        status_label.setObjectName("MutedLabel")
        if status_text == "Active":
            status_label.setStyleSheet("color: #4ADE80; font-size: 12px; font-weight: 600;")
        elif status_text:
            status_label.setStyleSheet("color: #FCA5A5; font-size: 12px;")
        row.addWidget(status_label)
        return row

    def _reset_default_shortcuts(self) -> None:
        self._hotkeys_enabled_chk.setChecked(True)
        self._toggle_key_edit.setKeySequence(_portable_to_qt_seq(SHORTCUT_DEFAULTS["shortcut_toggle"]))
        self._cancel_key_edit.setKeySequence(_portable_to_qt_seq(SHORTCUT_DEFAULTS["shortcut_cancel"]))
        self._overlay_key_edit.setKeySequence(_portable_to_qt_seq(SHORTCUT_DEFAULTS["shortcut_overlay"]))

    # -----------------------------------------------------------------------
    # Tab 5: Cross-Platform Permissions
    # -----------------------------------------------------------------------

    def _build_permissions_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setSpacing(12)

        mic_group = QGroupBox("Microphone Permission (All Operating Systems)")
        mic_layout = QVBoxLayout(mic_group)

        self._mic_perm_status = QLabel("Checking...")
        self._mic_perm_status.setWordWrap(True)
        mic_layout.addWidget(self._mic_perm_status)

        mic_btns = QHBoxLayout()
        req_mic_btn = QPushButton("Request Microphone Permission")
        req_mic_btn.setObjectName("PrimaryButton")
        req_mic_btn.clicked.connect(self._on_request_mic_permission)
        mic_btns.addWidget(req_mic_btn)

        open_mic_btn = QPushButton("Open OS Microphone Settings")
        open_mic_btn.clicked.connect(open_os_microphone_settings)
        mic_btns.addWidget(open_mic_btn)
        mic_btns.addStretch(1)
        mic_layout.addLayout(mic_btns)
        layout.addWidget(mic_group)

        ax_group = QGroupBox("Typing / Accessibility Permission")
        ax_layout = QVBoxLayout(ax_group)
        self._ax_perm_status = QLabel("Checking...")
        self._ax_perm_status.setWordWrap(True)
        ax_layout.addWidget(self._ax_perm_status)

        if sys.platform == "darwin":
            ax_btns = QHBoxLayout()
            req_ax_btn = QPushButton("Prompt macOS Accessibility")
            req_ax_btn.clicked.connect(self._on_request_accessibility)
            ax_btns.addWidget(req_ax_btn)

            open_ax_btn = QPushButton("Open macOS Accessibility Settings")
            open_ax_btn.clicked.connect(open_os_accessibility_settings)
            ax_btns.addWidget(open_ax_btn)
            ax_btns.addStretch(1)
            ax_layout.addLayout(ax_btns)

        layout.addWidget(ax_group)

        recheck_btn = QPushButton("Re-check Permissions Now")
        recheck_btn.clicked.connect(self.refresh_permissions_view)
        layout.addWidget(recheck_btn, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addStretch(1)
        return page

    # -----------------------------------------------------------------------
    # Data Loading & Saving
    # -----------------------------------------------------------------------

    def _load_into_widgets(self) -> None:
        self._populate_microphones()
        self._load_model_into_widgets()
        self._select_combo_data(self._lang_combo, self._settings.language)
        self._select_combo_data(self._transcript_mode_combo, self._settings.transcript_mode)
        self._select_combo_data(self._device_combo, self._settings.device)
        self._select_combo_data(self._injection_combo, self._settings.injection_method)
        self._trailing_space_chk.setChecked(self._settings.append_trailing_space)
        self._hide_idle_chk.setChecked(self._settings.hide_overlay_when_idle)
        self._opacity_slider.setValue(int(round(self._settings.overlay_opacity * 100)))
        self._text_timeout_spin.setValue(float(self._settings.overlay_text_timeout_s))

        self._hotkeys_enabled_chk.setChecked(self._settings.hotkeys_enabled)
        self._toggle_key_edit.setKeySequence(_portable_to_qt_seq(self._settings.shortcut_toggle))
        self._cancel_key_edit.setKeySequence(_portable_to_qt_seq(self._settings.shortcut_cancel))
        self._overlay_key_edit.setKeySequence(_portable_to_qt_seq(self._settings.shortcut_overlay))

        self._populate_rules_table(self._settings.replacements)
        self._load_postprocess_into_widgets()
        self.refresh_permissions_view()

    def _load_model_into_widgets(self) -> None:
        # Accept a saved repo id, a saved key ("nano"/"full"), or a custom id.
        saved = (self._settings.model_id or "").strip()
        spec = get_model_spec(saved)
        saved = spec.repo_id if spec is not None else saved

        self._model_combo.blockSignals(True)
        index = self._model_combo.findData(saved)
        custom = index < 0
        if custom:
            index = self._model_combo.findData(CUSTOM_MODEL_SENTINEL)
        self._model_combo.setCurrentIndex(max(0, index))
        self._model_combo.blockSignals(False)

        self._model_id_edit.setText(saved)
        self._model_id_edit.setEnabled(custom)
        self._refresh_model_note()

    def _populate_microphones(self) -> None:
        current = self._mic_combo.currentData() if self._mic_combo.count() > 0 else self._settings.microphone_name
        self._mic_combo.clear()
        self._mic_combo.addItem("System Default Microphone", "")
        for dev in list_microphones():
            suffix = " (Default)" if dev.is_default else ""
            self._mic_combo.addItem(f"{dev.name}{suffix}", dev.name)
        self._select_combo_data(self._mic_combo, current or "")

    @staticmethod
    def _select_combo_data(combo: QComboBox, value: str) -> None:
        idx = combo.findData(value)
        if idx >= 0:
            combo.setCurrentIndex(idx)

    def _populate_rules_table(self, rules: list[ReplacementRule]) -> None:
        self._rules_table.blockSignals(True)
        self._rules_table.setRowCount(0)
        for rule in rules:
            self._append_rule_row(rule)
        self._rules_table.blockSignals(False)
        self._update_override_tester()

    def _append_rule_row(self, rule: ReplacementRule) -> None:
        row = self._rules_table.rowCount()
        self._rules_table.insertRow(row)

        enabled_item = QTableWidgetItem()
        enabled_item.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
        enabled_item.setCheckState(Qt.CheckState.Checked if rule.enabled else Qt.CheckState.Unchecked)
        self._rules_table.setItem(row, 0, enabled_item)

        self._rules_table.setItem(row, 1, QTableWidgetItem(rule.source))
        self._rules_table.setItem(row, 2, QTableWidgetItem(_encode_escapes(rule.replacement)))

        for col, flag in ((3, rule.case_sensitive), (4, rule.whole_word), (5, rule.is_regex)):
            item = QTableWidgetItem()
            item.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            item.setCheckState(Qt.CheckState.Checked if flag else Qt.CheckState.Unchecked)
            self._rules_table.setItem(row, col, item)

    def _collect_rules_from_table(self, *, strict: bool = False) -> list[ReplacementRule]:
        rules: list[ReplacementRule] = []
        for row in range(self._rules_table.rowCount()):
            enabled_item = self._rules_table.item(row, 0)
            src_item = self._rules_table.item(row, 1)
            rep_item = self._rules_table.item(row, 2)
            case_item = self._rules_table.item(row, 3)
            word_item = self._rules_table.item(row, 4)
            regex_item = self._rules_table.item(row, 5)

            source = (src_item.text() if src_item else "").strip()
            replacement = _decode_escapes(rep_item.text() if rep_item else "")
            if not source:
                continue

            rule = ReplacementRule(
                source=source,
                replacement=replacement,
                enabled=(enabled_item.checkState() == Qt.CheckState.Checked) if enabled_item else True,
                case_sensitive=(case_item.checkState() == Qt.CheckState.Checked) if case_item else False,
                whole_word=(word_item.checkState() == Qt.CheckState.Checked) if word_item else True,
                is_regex=(regex_item.checkState() == Qt.CheckState.Checked) if regex_item else False,
            )
            error = validate_rule(rule)
            if error is not None:
                if strict:
                    raise ValueError(f"Row {row + 1} ('{source}'): {error}")
                continue
            rules.append(rule)
        return rules

    def _add_rule_row(self) -> None:
        self._rules_table.blockSignals(True)
        self._append_rule_row(ReplacementRule(source="spoken phrase", replacement="Replacement"))
        self._rules_table.blockSignals(False)
        last_row = self._rules_table.rowCount() - 1
        self._rules_table.selectRow(last_row)
        self._rules_table.editItem(self._rules_table.item(last_row, 1))
        self._update_override_tester()

    def _delete_selected_rules(self) -> None:
        selected = sorted({idx.row() for idx in self._rules_table.selectedIndexes()}, reverse=True)
        for row in selected:
            self._rules_table.removeRow(row)
        self._update_override_tester()

    def _move_selected_rule(self, delta: int) -> None:
        row = self._rules_table.currentRow()
        target = row + delta
        if row < 0 or target < 0 or target >= self._rules_table.rowCount():
            return
        rules = self._collect_rules_from_table(strict=False)
        if row >= len(rules) or target >= len(rules):
            return
        rules[row], rules[target] = rules[target], rules[row]
        self._populate_rules_table(rules)
        self._rules_table.selectRow(target)

    def _import_rules_dialog(self) -> None:
        file_path, _ = QFileDialog.getOpenFileName(
            self, "Import Text Replacement Rules", "", "JSON Files (*.json)"
        )
        if not file_path:
            return
        try:
            loaded = import_rules(Path(file_path))
        except Exception as exc:
            QMessageBox.warning(self, "Import Failed", str(exc))
            return
        existing = self._collect_rules_from_table(strict=False)
        self._populate_rules_table(existing + loaded)

    def _export_rules_dialog(self) -> None:
        file_path, _ = QFileDialog.getSaveFileName(
            self, "Export Text Replacement Rules", "overrides.json", "JSON Files (*.json)"
        )
        if not file_path:
            return
        try:
            rules = self._collect_rules_from_table(strict=True)
            export_rules(rules, Path(file_path))
        except Exception as exc:
            QMessageBox.warning(self, "Export Failed", str(exc))

    def _update_override_tester(self) -> None:
        sample = self._test_input.text()
        if not sample:
            self._test_output.setText("Preview output will appear here.")
            return
        rules = self._collect_rules_from_table(strict=False)
        engine = TextReplacementEngine(rules)
        result = engine.apply(sample)
        display = result.text.replace("\n", "↵\n")
        if result.applied:
            self._test_output.setText(f"{display}\n\n[{len(result.applied)} override(s) applied]")
        else:
            self._test_output.setText(f"{display}\n\n[No overrides matched]")

    # -----------------------------------------------------------------------
    # Mic Test & Permissions
    # -----------------------------------------------------------------------

    def _toggle_mic_test(self, checked: bool) -> None:
        if checked:
            mic_name = str(self._mic_combo.currentData() or "")
            self._test_level = 0.0
            try:
                self._test_recorder = AudioRecorder(
                    microphone_name=mic_name,
                    on_level=self._on_test_level,
                )
                self._test_recorder.start()
                self._level_timer.start()
                self._mic_test_btn.setText("Stop Test")
            except Exception as exc:
                self._mic_test_btn.setChecked(False)
                QMessageBox.warning(self, "Microphone Test Failed", str(exc))
        else:
            self._stop_mic_test()

    def _on_test_level(self, rms: float) -> None:
        self._test_level = rms

    def _refresh_mic_meter(self) -> None:
        val = int(min(100, round(self._test_level * 450)))
        self._mic_meter.setValue(val)

    def _stop_mic_test(self) -> None:
        self._level_timer.stop()
        if self._test_recorder is not None:
            self._test_recorder.stop()
            self._test_recorder = None
        self._mic_meter.setValue(0)
        self._mic_test_btn.setText("Test Mic")

    def refresh_permissions_view(self, report: PermissionReport | None = None) -> None:
        rep = report or check_permissions()
        self._mic_perm_status.setText(
            f"Platform: {rep.platform}   |   Status: {rep.microphone.value.upper()}\n{rep.detail}"
        )
        if rep.platform == "macOS":
            ax_detail = (
                "Accessibility permission granted — text can be typed into any focused app."
                if rep.accessibility == PermissionStatus.GRANTED
                else "macOS requires Accessibility permission for typing/pasting into other apps."
            )
            self._ax_perm_status.setText(f"Status: {rep.accessibility.value.upper()}\n{ax_detail}")
        else:
            self._ax_perm_status.setText(
                f"Platform: {rep.platform} — No extra accessibility permission required."
            )

    def _on_request_mic_permission(self) -> None:
        report = request_microphone_permission()
        self.refresh_permissions_view(report)
        if report.microphone != PermissionStatus.GRANTED:
            reply = QMessageBox.warning(
                self,
                "Microphone Access Needed",
                f"{report.detail}\n\nWould you like to open your OS Microphone Privacy settings now?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if reply == QMessageBox.StandardButton.Yes:
                open_os_microphone_settings()

    def _on_request_accessibility(self) -> None:
        request_accessibility_permission()
        self.refresh_permissions_view()

    def select_tab(self, index: int) -> None:
        self._tabs.setCurrentIndex(index)

    @staticmethod
    def _copy_text(text: str) -> None:
        clipboard = QGuiApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(text)

    def _on_save(self) -> None:
        self._stop_mic_test()
        try:
            rules = self._collect_rules_from_table(strict=True)
        except ValueError as exc:
            QMessageBox.warning(self, "Invalid Replacement Rule", str(exc))
            self._tabs.setCurrentIndex(1)
            return

        try:
            postprocess = self._collect_postprocess_config(strict=True)
        except ValueError as exc:
            QMessageBox.warning(
                self,
                "AI Cleanup Not Ready",
                f"{exc}\n\nUncheck 'Clean up each transcript with an AI model' to save without it.",
            )
            self._tabs.setCurrentIndex(2)
            return

        model_id = self._selected_model_id()
        if not model_id:
            QMessageBox.warning(
                self,
                "Speech Model Missing",
                "Choose a speech model, or type a Hugging Face model id for 'Custom'.",
            )
            self._tabs.setCurrentIndex(0)
            return

        updated = copy.deepcopy(self._settings)
        updated.model_id = model_id
        updated.microphone_name = str(self._mic_combo.currentData() or "")
        updated.language = str(self._lang_combo.currentData() or "en")
        updated.transcript_mode = str(self._transcript_mode_combo.currentData() or "clean")
        updated.device = str(self._device_combo.currentData() or "auto")
        updated.injection_method = str(self._injection_combo.currentData() or "auto")
        updated.append_trailing_space = self._trailing_space_chk.isChecked()
        updated.hide_overlay_when_idle = self._hide_idle_chk.isChecked()
        updated.overlay_opacity = self._opacity_slider.value() / 100.0
        updated.overlay_text_timeout_s = float(self._text_timeout_spin.value())
        updated.hotkeys_enabled = self._hotkeys_enabled_chk.isChecked()
        updated.shortcut_toggle = _qt_seq_to_portable(self._toggle_key_edit.keySequence())
        updated.shortcut_cancel = _qt_seq_to_portable(self._cancel_key_edit.keySequence())
        updated.shortcut_overlay = _qt_seq_to_portable(self._overlay_key_edit.keySequence())
        updated.postprocess = postprocess
        updated.replacements = rules
        updated.validate()

        self._settings = updated
        self.settings_saved.emit(updated)
        self.accept()

    def closeEvent(self, event) -> None:  # noqa: ANN001, N802
        self._stop_mic_test()
        try:
            self._probe_result.finished.disconnect()
        except (RuntimeError, TypeError):
            pass
        super().closeEvent(event)


def _swap_mac_ctrl_meta(spec: str) -> str:
    """Qt maps Command <-> Ctrl and Control <-> Meta on macOS; swap so physical keys match."""
    if sys.platform != "darwin" or not spec:
        return spec
    parts = [p.strip() for p in spec.split("+") if p.strip()]
    swapped: list[str] = []
    for p in parts:
        low = p.lower()
        if low == "ctrl":
            swapped.append("Meta")
        elif low == "meta":
            swapped.append("Ctrl")
        else:
            swapped.append(p)
    return "+".join(swapped)


def _portable_to_qt_seq(spec: str) -> QKeySequence:
    if not spec:
        return QKeySequence()
    return QKeySequence(_swap_mac_ctrl_meta(spec))


def _qt_seq_to_portable(seq: QKeySequence) -> str:
    raw = seq.toString(QKeySequence.SequenceFormat.PortableText).strip()
    if not raw:
        return ""
    first = raw.split(",")[0].strip()
    return _swap_mac_ctrl_meta(first)


def _encode_escapes(text: str) -> str:
    return text.replace("\\", "\\\\").replace("\n", "\\n").replace("\t", "\\t")


def _decode_escapes(text: str) -> str:
    out: list[str] = []
    idx = 0
    length = len(text)
    while idx < length:
        ch = text[idx]
        if ch == "\\" and idx + 1 < length:
            nxt = text[idx + 1]
            if nxt == "n":
                out.append("\n")
                idx += 2
                continue
            if nxt == "t":
                out.append("\t")
                idx += 2
                continue
            if nxt == "\\":
                out.append("\\")
                idx += 2
                continue
        out.append(ch)
        idx += 1
    return "".join(out)
