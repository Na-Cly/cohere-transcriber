"""Tests for the dictation session pipeline."""

from __future__ import annotations

import numpy as np

from transcriber.config import AppSettings, ReplacementRule
from transcriber.replacements import TextReplacementEngine
from transcriber.session import DictationSession, SessionState


class _FakeModel:
    def __init__(self, responses: list[str]) -> None:
        self._responses = list(responses)
        self.is_loaded = True
        self.device_label = "fake-cpu"

    def load(self, progress_callback=None) -> None:
        self.is_loaded = True

    def transcribe(self, audio: np.ndarray, *, language: str = "en", transcript_mode: str = "clean") -> str:
        if not self._responses:
            return ""
        return self._responses.pop(0)


class _FakeInjector:
    def __init__(self) -> None:
        self.injected: list[str] = []

    def inject(self, text: str) -> None:
        self.injected.append(text)


def test_session_finalize_applies_overrides_and_injects():
    settings = AppSettings(
        append_trailing_space=True,
        replacements=[
            ReplacementRule(source="cohere transcribe", replacement="Cohere Transcribe"),
            ReplacementRule(source="new line", replacement="\n"),
        ],
    )
    model = _FakeModel(["hello cohere transcribe new line testing"])
    replacements = TextReplacementEngine(settings.replacements)
    injector = _FakeInjector()
    previews = []
    states = []

    session = DictationSession(
        settings,
        model,
        replacements,
        injector,
        on_state_change=lambda st, detail: states.append((st, detail)),
        on_preview=previews.append,
    )

    dummy_audio = np.ones(16000, dtype=np.float32) * 0.05
    session._finalize_recording(dummy_audio)

    assert injector.injected == ["hello Cohere Transcribe\ntesting "]
    assert len(previews) == 1
    assert previews[0].text == "hello Cohere Transcribe\ntesting"
    assert len(previews[0].applied_overrides) == 2
    assert states[-1][0] == SessionState.IDLE
