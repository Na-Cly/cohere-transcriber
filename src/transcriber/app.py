"""Main PySide6 desktop application entrypoint & runtime coordinator."""

from __future__ import annotations

import argparse
import logging
import signal
import sys
import threading
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QObject, Qt, QThread, QTimer, Signal
from PySide6.QtWidgets import QApplication, QMessageBox

from .config import AppSettings, load_settings, save_settings
from .hotkeys import GlobalHotkeyManager
from .injector import AccessibilityPermissionError, TextInjector
from .ipc import LocalIPCServer
from .model import CohereTranscribeEngine
from .models import model_label
from .permissions import (
    PermissionReport,
    PermissionStatus,
    check_permissions,
    open_os_accessibility_settings,
    open_os_microphone_settings,
    request_accessibility_permission,
    request_microphone_permission,
)
from .postprocess import PostProcessor
from .replacements import TextReplacementEngine
from .session import DictationSession, SessionState, TranscriptPreview
from .single_instance import RESTART_GRACE_MS, InstanceLock, notify_running_instance
from .ui.overlay import DictationOverlay
from .ui.styles import APP_STYLESHEET
from .ui.tray import TrayController
from .updater import spawn_restart

if TYPE_CHECKING:
    from .ui.settings_dialog import SettingsDialog

logger = logging.getLogger(__name__)


class _UiBridge(QObject):
    """Marshals background worker callbacks safely onto the Qt GUI thread."""

    state_changed = Signal(object, str)
    level_updated = Signal(float)
    preview_updated = Signal(object)
    error_occurred = Signal(str)
    ipc_command_received = Signal(str, dict)
    permission_result = Signal(object, bool)  # (PermissionReport, start_after_grant)
    inject_requested = Signal(str)


class _MainThreadInjector:
    """Routes text injection onto the Qt main thread to prevent OS main-queue crashes (macOS HIToolbox)."""

    def __init__(self, backend: TextInjector, bridge: _UiBridge) -> None:
        self._backend = backend
        self._bridge = bridge

    @property
    def method(self) -> str:
        return self._backend.method

    @method.setter
    def method(self, value: str) -> None:
        self._backend.method = value

    def inject(self, text: str) -> None:
        if not text:
            return
        app = QApplication.instance()
        if app is not None and QThread.currentThread() == app.thread():
            self._backend.inject(text)
            return
        self._bridge.inject_requested.emit(text)


class TranscriberApplication:
    """Coordinates GUI, overlay hotkeys, tray, IPC server, permissions, model, and dictation session."""

    def __init__(
        self,
        *,
        preload_model: bool = True,
        open_settings_on_start: bool = False,
        model_override: str | None = None,
    ) -> None:
        self._settings: AppSettings = load_settings()
        if model_override:
            # A one-off choice for this launch; Settings still holds the saved model.
            self._settings.model_id = model_override.strip()
        self._preload_model = preload_model
        self._open_settings_on_start = open_settings_on_start

        self._bridge = _UiBridge()
        self._replacements = TextReplacementEngine(self._settings.replacements)
        self._model = CohereTranscribeEngine(
            model_id=self._settings.model_id,
            device=self._settings.device,
        )
        self._raw_injector = TextInjector(method=self._settings.injection_method)
        self._injector = _MainThreadInjector(self._raw_injector, self._bridge)
        self._postprocessor = PostProcessor(self._settings.postprocess)
        self._session = DictationSession(
            self._settings,
            self._model,
            self._replacements,
            self._injector,
            postprocessor=self._postprocessor,
            on_state_change=lambda st, detail: self._bridge.state_changed.emit(st, detail),
            on_level=lambda rms: self._bridge.level_updated.emit(rms),
            on_preview=lambda preview: self._bridge.preview_updated.emit(preview),
            on_error=lambda msg: self._bridge.error_occurred.emit(msg),
        )

        self._overlay = DictationOverlay()
        self._overlay.setWindowOpacity(self._settings.overlay_opacity)
        self._overlay.set_text_timeout(self._settings.overlay_text_timeout_s)
        self._overlay.position_on_screen(self._settings.overlay_x, self._settings.overlay_y)

        self._hotkeys = GlobalHotkeyManager(parent=self._overlay)
        self._tray = TrayController()

        self._settings_dialog: SettingsDialog | None = None
        self._ax_prompted_this_run = False
        self._overlay_manually_hidden = False
        self._ipc = LocalIPCServer(self._handle_ipc_from_worker, port=self._settings.ipc_port)

        self._connect_signals()

    def _connect_signals(self) -> None:
        self._bridge.state_changed.connect(self._on_state_changed)
        self._bridge.level_updated.connect(self._overlay.push_audio_level)
        self._bridge.preview_updated.connect(self._on_preview_updated)
        self._bridge.error_occurred.connect(self._on_error)
        self._bridge.ipc_command_received.connect(self._execute_ipc_on_main_thread)
        self._bridge.permission_result.connect(self._on_permission_result)
        self._bridge.inject_requested.connect(
            self._inject_on_main_thread,
            Qt.ConnectionType.QueuedConnection,
        )

        self._hotkeys.triggered.connect(self._on_hotkey_triggered)

        self._overlay.toggle_requested.connect(self.toggle_dictation)
        self._overlay.cancel_requested.connect(self._session.cancel)
        self._overlay.settings_requested.connect(self.open_settings)
        self._overlay.hide_requested.connect(self.hide_overlay)
        self._overlay.position_changed.connect(self._on_overlay_moved)

        self._tray.toggle_requested.connect(self.toggle_dictation)
        self._tray.toggle_overlay_requested.connect(self.toggle_overlay_visibility)
        self._tray.settings_requested.connect(self.open_settings)
        self._tray.permissions_requested.connect(lambda: self.open_settings(tab_index=4))
        self._tray.quit_requested.connect(self.shutdown)

    def start(self) -> None:
        self._ipc.start()
        self._apply_overlay_hotkeys()
        self._tray.show()
        if not self._settings.hide_overlay_when_idle:
            self._overlay.show()
            self._tray.set_overlay_visible(True)
        else:
            self._tray.set_overlay_visible(False)

        if self._preload_model:
            QTimer.singleShot(0, self._preload_model_async)

        QTimer.singleShot(50, self._ensure_microphone_permission_on_startup)

        if self._open_settings_on_start:
            QTimer.singleShot(0, self.open_settings)

    def _apply_overlay_hotkeys(self) -> None:
        self._hotkeys.apply(
            {
                "toggle": self._settings.shortcut_toggle,
                "cancel": self._settings.shortcut_cancel,
                "overlay": self._settings.shortcut_overlay,
            },
            enabled=self._settings.hotkeys_enabled,
        )
        self._overlay.set_shortcuts(
            enabled=self._settings.hotkeys_enabled,
            toggle=self._settings.shortcut_toggle,
            cancel=self._settings.shortcut_cancel,
            overlay=self._settings.shortcut_overlay,
        )
        self._tray.set_shortcuts(
            enabled=self._settings.hotkeys_enabled,
            toggle=self._settings.shortcut_toggle,
            overlay=self._settings.shortcut_overlay,
        )

    def _on_hotkey_triggered(self, action: str) -> None:
        if action == "toggle":
            self.toggle_dictation()
        elif action == "cancel":
            if self._session.is_listening:
                self._session.cancel()
        elif action == "overlay":
            self.toggle_overlay_visibility()

    def _inject_on_main_thread(self, text: str) -> None:
        try:
            self._raw_injector.inject(text)
        except AccessibilityPermissionError as exc:
            logger.warning("%s", exc)
            self._on_error(str(exc))
            if not self._ax_prompted_this_run:
                self._ax_prompted_this_run = True
                request_accessibility_permission()
                open_os_accessibility_settings()
        except Exception as exc:
            logger.exception("Text injection failed")
            self._on_error(f"Could not type text: {exc}")

    def _preload_model_async(self) -> None:
        def _worker() -> None:
            try:
                self._bridge.state_changed.emit(
                    SessionState.LOADING_MODEL,
                    f"Loading {model_label(self._settings.model_id)}...",
                )
                self._model.load(
                    progress_callback=lambda msg: self._bridge.state_changed.emit(
                        SessionState.LOADING_MODEL, msg
                    )
                )
                if self._session.state == SessionState.IDLE:
                    self._bridge.state_changed.emit(
                        SessionState.IDLE,
                        f"Ready ({self._model.device_label})",
                    )
            except Exception as exc:
                logger.exception("Model preload failed")
                self._bridge.error_occurred.emit(f"Model load failed: {exc}")

        threading.Thread(target=_worker, name="transcriber-preload", daemon=True).start()

    def _ensure_microphone_permission_on_startup(self) -> None:
        """Request OS microphone permission only if undetermined; never nag on every launch."""
        def _worker() -> None:
            report = check_permissions()
            if report.microphone == PermissionStatus.GRANTED:
                if self._settings.mic_prompt_dismissed:
                    self._settings.mic_prompt_dismissed = False
                    save_settings(self._settings)
                return

            if report.microphone in (PermissionStatus.NOT_DETERMINED, PermissionStatus.UNKNOWN):
                report = request_microphone_permission()
                if report.microphone == PermissionStatus.GRANTED:
                    return

            if not self._settings.mic_prompt_dismissed:
                self._bridge.permission_result.emit(report, False)

        threading.Thread(target=_worker, name="transcriber-mic-perm", daemon=True).start()

    def _on_permission_result(self, report: PermissionReport, start_after_grant: bool) -> None:
        if report.microphone != PermissionStatus.GRANTED:
            self._show_mic_permission_dialog(report.detail)
            return

        if start_after_grant:
            if not self._overlay_manually_hidden:
                self._overlay.show()
                self._tray.set_overlay_visible(True)
            self._session.start()

    def _show_mic_permission_dialog(self, detail: str) -> None:
        box = QMessageBox()
        box.setStyleSheet(APP_STYLESHEET)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Microphone Permission Required")
        box.setText("Cohere Transcriber needs microphone access to dictate speech.")
        box.setInformativeText(
            f"{detail}\n\nClick 'Open System Settings' to grant microphone access."
        )
        open_btn = box.addButton("Open System Settings", QMessageBox.ButtonRole.AcceptRole)
        retry_btn = box.addButton("Try Requesting Again", QMessageBox.ButtonRole.ActionRole)
        later_btn = box.addButton("Later", QMessageBox.ButtonRole.RejectRole)
        box.exec()

        clicked = box.clickedButton()
        if clicked == open_btn:
            open_os_microphone_settings()
        elif clicked == retry_btn:
            updated = request_microphone_permission()
            if updated.microphone != PermissionStatus.GRANTED:
                open_os_microphone_settings()
        elif clicked == later_btn:
            self._settings.mic_prompt_dismissed = True
            save_settings(self._settings)

    # -----------------------------------------------------------------------
    # IPC Handling (optional external CLI via `transcriber-ctl`)
    # -----------------------------------------------------------------------

    def _handle_ipc_from_worker(self, command: str, args: dict[str, Any]) -> dict[str, Any]:
        if command == "ping":
            return {"pong": True}
        if command == "status":
            return {
                "state": self._session.state.value,
                "model_loaded": self._model.is_loaded,
                "device": self._model.device_label,
                "microphone": self._settings.microphone_name or "default",
                "active_rules": sum(1 for r in self._settings.replacements if r.enabled),
                "hotkeys_enabled": self._settings.hotkeys_enabled,
                "ai_cleanup": {
                    "enabled": self._settings.postprocess.enabled,
                    "endpoint": self._settings.postprocess.base_url,
                    "local": self._settings.postprocess.is_loopback,
                },
            }

        self._bridge.ipc_command_received.emit(command, args)
        return {
            "accepted": True,
            "command": command,
            "previous_state": self._session.state.value,
        }

    def _execute_ipc_on_main_thread(self, command: str, args: dict[str, Any]) -> None:
        del args
        if command == "toggle":
            self.toggle_dictation()
        elif command == "start":
            self.start_dictation()
        elif command == "stop":
            self._session.stop()
        elif command == "cancel":
            self._session.cancel()
        elif command == "overlay":
            self.toggle_overlay_visibility()
        elif command == "show":
            self.show_overlay()
        elif command == "settings":
            self.open_settings()

    # -----------------------------------------------------------------------
    # Actions & UI Sync
    # -----------------------------------------------------------------------

    def toggle_dictation(self) -> None:
        if self._session.is_listening:
            self._session.stop()
            return
        self.start_dictation()

    def start_dictation(self) -> None:
        report = check_permissions()
        if report.microphone != PermissionStatus.GRANTED:
            def _request_then_start() -> None:
                updated = request_microphone_permission()
                self._bridge.permission_result.emit(updated, True)

            threading.Thread(target=_request_then_start, name="transcriber-mic-start", daemon=True).start()
            return

        if not self._overlay_manually_hidden:
            self._overlay.show()
            self._tray.set_overlay_visible(True)
        self._session.start()

    def show_overlay(self) -> None:
        self._overlay_manually_hidden = False
        self._overlay.show()
        self._tray.set_overlay_visible(True)

    def hide_overlay(self) -> None:
        self._overlay_manually_hidden = True
        self._overlay.hide()
        self._tray.set_overlay_visible(False)

    def toggle_overlay_visibility(self) -> None:
        if self._overlay.isVisible():
            self.hide_overlay()
        else:
            self.show_overlay()

    def open_settings(self, tab_index: int = 0) -> None:
        if self._settings_dialog is not None and self._settings_dialog.isVisible():
            self._settings_dialog.select_tab(tab_index)
            self._settings_dialog.raise_()
            self._settings_dialog.activateWindow()
            return

        from .ui.settings_dialog import SettingsDialog

        endpoint = f"http://{self._ipc.host}:{self._ipc.port}/v1/command"
        dialog = SettingsDialog(
            self._settings,
            ipc_endpoint=endpoint,
            hotkey_status=self._hotkeys.status,
        )
        dialog.select_tab(tab_index)
        dialog.settings_saved.connect(self._on_settings_saved)
        dialog.restart_requested.connect(self.restart)
        self._settings_dialog = dialog
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _on_settings_saved(self, new_settings: AppSettings) -> None:
        reload_needed = (
            new_settings.device != self._settings.device
            or new_settings.model_id != self._settings.model_id
        )
        self._settings = new_settings
        save_settings(self._settings)
        self._session.update_settings(self._settings)
        self._overlay.setWindowOpacity(self._settings.overlay_opacity)
        self._overlay.set_text_timeout(self._settings.overlay_text_timeout_s)
        self._apply_overlay_hotkeys()

        if self._settings.hide_overlay_when_idle and self._session.state == SessionState.IDLE:
            self._overlay.hide()
            self._tray.set_overlay_visible(False)
        elif not self._overlay_manually_hidden:
            self._overlay.show()
            self._tray.set_overlay_visible(True)

        if reload_needed:
            def _reload() -> None:
                try:
                    self._bridge.state_changed.emit(
                        SessionState.LOADING_MODEL,
                        f"Reloading {model_label(self._settings.model_id)}...",
                    )
                    self._model.reload(
                        self._settings.model_id,
                        self._settings.device,
                        progress_callback=lambda msg: self._bridge.state_changed.emit(
                            SessionState.LOADING_MODEL, msg
                        ),
                    )
                    self._bridge.state_changed.emit(
                        SessionState.IDLE,
                        f"Ready ({self._model.device_label})",
                    )
                except Exception as exc:
                    self._bridge.error_occurred.emit(f"Model reload failed: {exc}")

            threading.Thread(target=_reload, name="transcriber-model-reload", daemon=True).start()

    def _on_overlay_moved(self, x: int, y: int) -> None:
        self._settings.overlay_x = x
        self._settings.overlay_y = y
        save_settings(self._settings)

    def _on_state_changed(self, state: SessionState, detail: str) -> None:
        self._overlay.set_state(state, detail)
        self._tray.set_state(state, detail)
        if state in (SessionState.LISTENING, SessionState.TRANSCRIBING):
            if not self._overlay.isVisible() and not self._overlay_manually_hidden:
                self._overlay.show()
                self._tray.set_overlay_visible(True)
        elif state == SessionState.IDLE and self._settings.hide_overlay_when_idle:
            QTimer.singleShot(1800, self._maybe_hide_idle_overlay)

    def _maybe_hide_idle_overlay(self) -> None:
        if self._session.state == SessionState.IDLE and self._settings.hide_overlay_when_idle:
            self._overlay.hide()
            self._tray.set_overlay_visible(False)

    def _on_preview_updated(self, preview: TranscriptPreview) -> None:
        self._overlay.update_preview(preview)

    def _on_error(self, message: str) -> None:
        self._overlay.set_state(SessionState.ERROR, message)
        self._tray.set_state(SessionState.ERROR, message)

    def restart(self) -> None:
        """Start a fresh copy after an update, then close this one."""
        if not spawn_restart():
            QMessageBox.warning(
                self._overlay,
                "Restart",
                "The app could not start a new copy. Close it, then open it again to use the update.",
            )
            return
        self.shutdown()

    def shutdown(self) -> None:
        self._hotkeys.clear()
        self._session.cancel()
        self._ipc.stop()
        self._tray.hide()
        self._overlay.close()
        app = QApplication.instance()
        if app is not None:
            app.quit()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="transcriber",
        description=(
            "Cross-platform dictation app powered by Cohere Transcribe 2 "
            "(Nano by default, full 2B model selectable)."
        ),
    )
    parser.add_argument(
        "--no-preload",
        action="store_true",
        help="Defer loading the speech model until the first dictation toggle.",
    )
    parser.add_argument(
        "--model",
        metavar="ID",
        default=None,
        help=(
            "Speech model for this launch: nano, full, or any Cohere Transcribe 2 "
            "Hugging Face id. Settings are left alone."
        ),
    )
    parser.add_argument(
        "--settings",
        action="store_true",
        help="Open the Settings window immediately on startup.",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Enable verbose debug logging.",
    )
    parser.add_argument(
        "--restarted",
        action="store_true",
        help=argparse.SUPPRESS,
    )
    ns = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if ns.debug else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    qt_app = QApplication(sys.argv[:1])
    qt_app.setApplicationName("Cohere Transcriber")
    qt_app.setQuitOnLastWindowClosed(False)

    instance_lock = InstanceLock()
    # Only a restart waits for the lock. A second click by the user should wake
    # the running copy at once instead of sitting still for five seconds.
    grace_ms = RESTART_GRACE_MS if ns.restarted else 0
    if not instance_lock.acquire(timeout_ms=grace_ms):
        # This launch lost the race, so it wakes the running copy and stops.
        # The wait above covers a restart, where the new copy starts before the
        # old one has finished shutting down.
        if not notify_running_instance(open_settings=ns.settings):
            print(
                "Cohere Transcriber is already running. Its overlay may be hidden. "
                "Look for its icon in the menu bar or the system tray.",
                file=sys.stderr,
            )
        return 0
    qt_app.aboutToQuit.connect(instance_lock.release)

    controller = TranscriberApplication(
        preload_model=not ns.no_preload,
        open_settings_on_start=ns.settings,
        model_override=ns.model,
    )

    signal.signal(signal.SIGINT, lambda *_: controller.shutdown())
    sig_timer = QTimer()
    sig_timer.setInterval(200)
    sig_timer.timeout.connect(lambda: None)
    sig_timer.start()

    controller.start()
    return qt_app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
