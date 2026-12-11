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


def _loading_label_for(monkeypatch, model_id: str) -> str:
    """Run only the part of start() that names the model, without loading or recording."""
    started: list[object] = []

    class _Thread:
        def __init__(self, target=None, **kwargs) -> None:  # noqa: ANN001
            started.append(target)

        def start(self) -> None:
            pass

    monkeypatch.setattr("transcriber.session.threading.Thread", _Thread)

    settings = AppSettings(model_id=model_id)
    model = _FakeModel([])
    model.is_loaded = False
    states = []
    session = DictationSession(
        settings,
        model,
        TextReplacementEngine([]),
        _FakeInjector(),
        on_state_change=lambda st, detail: states.append((st, detail)),
    )
    session.start()
    assert states and states[0][0] == SessionState.LOADING_MODEL
    return states[0][1]


def test_session_names_the_selected_model_while_loading(monkeypatch):
    assert _loading_label_for(monkeypatch, "nano") == "Loading Cohere Transcribe 2 Nano..."
    assert _loading_label_for(monkeypatch, "full") == "Loading Cohere Transcribe 2..."
    assert _loading_label_for(monkeypatch, "someone/custom") == "Loading custom model (someone/custom)..."
