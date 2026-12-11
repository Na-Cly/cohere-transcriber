"""Dictation session controller.

Flow:
  - Toggle ON  -> capture 16 kHz mono audio until Toggle OFF.
  - Toggle OFF -> encode & decode the full recording via the selected speech
                  model (Nano or the full Cohere Transcribe 2), optionally clean
                  the transcript up with a chat model (postprocess.py), apply
                  text replacement overrides, update the overlay preview, and
                  inject into the focused application.

Order matters: the AI pass runs *before* the overrides, so a replacement rule
still has the last word and the overlay's override badges stay truthful.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING, Callable

from .audio import AudioRecorder
from .config import AppSettings
from .injector import TextInjectorProtocol
from .model import TARGET_SAMPLE_RATE, TranscriptionBackend
from .models import model_label
from .postprocess import PostProcessor, rules_as_glossary
from .replacements import AppliedOverride, ReplacementResult, TextReplacementEngine

if TYPE_CHECKING:
    import numpy as np

logger = logging.getLogger(__name__)


class SessionState(str, Enum):
    IDLE = "idle"
    LOADING_MODEL = "loading_model"
    LISTENING = "listening"
    TRANSCRIBING = "transcribing"
    ERROR = "error"


@dataclass(frozen=True)
class TranscriptPreview:
    text: str
    raw_text: str
    applied_overrides: tuple[AppliedOverride, ...]
    ai_cleaned: bool = False


class DictationSession:
    """Coordinates audio capture, model inference, text replacements, and text injection."""

    def __init__(
        self,
        settings: AppSettings,
        model: TranscriptionBackend,
        replacements: TextReplacementEngine,
        injector: TextInjectorProtocol,
        *,
        postprocessor: PostProcessor | None = None,
        on_state_change: Callable[[SessionState, str], None] | None = None,
        on_level: Callable[[float], None] | None = None,
        on_preview: Callable[[TranscriptPreview], None] | None = None,
        on_final_text: Callable[[ReplacementResult], None] | None = None,
        on_error: Callable[[str], None] | None = None,
    ) -> None:
        self._settings = settings
        self._model = model
        self._replacements = replacements
        self._injector = injector
        self._postprocessor = postprocessor

        self._on_state_change = on_state_change
        self._on_level = on_level
        self._on_preview = on_preview
        self._on_final_text = on_final_text
        self._on_error = on_error

        self._state = SessionState.IDLE
        self._state_lock = threading.RLock()
        self._recorder: AudioRecorder | None = None

    @property
    def state(self) -> SessionState:
        with self._state_lock:
            return self._state

    @property
    def is_listening(self) -> bool:
        return self.state == SessionState.LISTENING

    def update_settings(self, settings: AppSettings) -> None:
        self._settings = settings
        self._replacements.update_rules(settings.replacements)
        if self._postprocessor is not None:
            self._postprocessor.configure(settings.postprocess)
        if hasattr(self._injector, "method"):
            setattr(self._injector, "method", settings.injection_method)

    def _set_state(self, state: SessionState, detail: str = "") -> None:
        with self._state_lock:
            self._state = state
        if self._on_state_change is not None:
            try:
                self._on_state_change(state, detail)
            except Exception:
                logger.exception("on_state_change callback failed")

    def _emit_error(self, message: str) -> None:
        logger.error("Dictation error: %s", message)
        self._set_state(SessionState.ERROR, message)
        if self._on_error is not None:
            try:
                self._on_error(message)
            except Exception:
                pass

    def toggle(self) -> SessionState:
        with self._state_lock:
            if self.is_listening:
                self.stop()
                return self._state
            if self._state in (SessionState.LOADING_MODEL, SessionState.TRANSCRIBING):
                return self._state
            self.start()
            return self._state

    def start(self) -> None:
        with self._state_lock:
            if self.is_listening or self._state in (SessionState.LOADING_MODEL, SessionState.TRANSCRIBING):
                return

            if not self._model.is_loaded:
                self._set_state(
                    SessionState.LOADING_MODEL,
                    f"Loading {model_label(self._settings.model_id)}...",
                )
                threading.Thread(
                    target=self._load_then_start,
                    name="transcriber-model-load",
                    daemon=True,
                ).start()
                return

            self._begin_recording()

    def _load_then_start(self) -> None:
        try:
            self._model.load(
                progress_callback=lambda msg: self._set_state(SessionState.LOADING_MODEL, msg)
            )
        except Exception as exc:
            self._emit_error(f"Failed to load model: {exc}")
            return

        with self._state_lock:
            if self._state != SessionState.LOADING_MODEL:
                return
            self._begin_recording()

    def _begin_recording(self) -> None:
        recorder = AudioRecorder(
            microphone_name=self._settings.microphone_name,
            sample_rate=TARGET_SAMPLE_RATE,
            on_level=self._on_level,
        )
        try:
            recorder.start()
        except Exception as exc:
            self._emit_error(str(exc))
            return

        self._recorder = recorder
        self._set_state(SessionState.LISTENING, "Recording")

    def stop(self) -> None:
        with self._state_lock:
            if self._state != SessionState.LISTENING:
                return
            import numpy as np

            recorder = self._recorder
            self._recorder = None
            audio = recorder.stop() if recorder is not None else np.zeros(0, dtype=np.float32)
            self._set_state(SessionState.TRANSCRIBING, "Transcribing...")
            threading.Thread(
                target=self._finalize_recording,
                args=(audio,),
                name="transcriber-finalize",
                daemon=True,
            ).start()

    def cancel(self) -> None:
        with self._state_lock:
            recorder = self._recorder
            self._recorder = None
            if recorder is not None:
                recorder.stop()
            self._set_state(SessionState.IDLE, "Cancelled")

    def _finalize_recording(self, audio: np.ndarray) -> None:
        try:
            if audio.size < int(TARGET_SAMPLE_RATE * 0.15):
                self._set_state(SessionState.IDLE, "No speech captured")
                return

            raw_text = self._model.transcribe(
                audio,
                language=self._settings.language,
                transcript_mode=self._settings.transcript_mode,
            )
            cleaned_text, ai_cleaned = self._maybe_postprocess(raw_text)
            result = self._replacements.apply(cleaned_text)
            logger.info("Transcribed %d chars (%d override(s))", len(result.text), len(result.applied))

            if self._on_preview is not None:
                self._on_preview(
                    TranscriptPreview(
                        text=result.text,
                        raw_text=raw_text,
                        applied_overrides=result.applied,
                        ai_cleaned=ai_cleaned,
                    )
                )
            if result.text:
                to_type = result.text
                if self._settings.append_trailing_space and not to_type.endswith(("\n", " ")):
                    to_type = to_type + " "
                self._injector.inject(to_type)
                if self._on_final_text is not None:
                    self._on_final_text(result)
            self._set_state(SessionState.IDLE, "Done")
        except Exception as exc:
            self._emit_error(f"Transcription failed: {exc}")

    def _maybe_postprocess(self, raw_text: str) -> tuple[str, bool]:
        """Run the optional AI cleanup. Returns (text, whether the pass ran)."""
        if self._postprocessor is None or not self._postprocessor.enabled or not raw_text.strip():
            return raw_text, False

        self._set_state(SessionState.TRANSCRIBING, "Polishing transcript...")
        outcome = self._postprocessor.process(
            raw_text,
            glossary=rules_as_glossary(self._settings.replacements),
        )
        if outcome.error:
            logger.warning("AI cleanup skipped, typing the raw transcript: %s", outcome.error)
            return raw_text, False
        if outcome.skipped:
            return raw_text, False
        return outcome.text, True
