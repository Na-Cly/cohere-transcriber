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


class _FakePostProcessor:
    """Stand-in for PostProcessor: records the call, replays a scripted result."""

    def __init__(self, *, text: str | None = None, error: str | None = None, enabled: bool = True) -> None:
        self.enabled = enabled
        self._text = text
        self._error = error
        self.calls: list[tuple[str, list[tuple[str, str]]]] = []
        self.configured = None

    def configure(self, config) -> None:
        self.configured = config

    def process(self, text, *, glossary=()):  # noqa: ANN001, ANN201
        from transcriber.postprocess import PostProcessResult

        self.calls.append((text, list(glossary)))
        if self._error is not None:
            return PostProcessResult.unchanged(text, error=self._error)
        return PostProcessResult(text=self._text or text, original_text=text, changed=True, elapsed_s=0.2)


def _run_session(*, postprocessor, model_text: str, rules=None):  # noqa: ANN001, ANN202
    settings = AppSettings(
        append_trailing_space=False,
        replacements=rules or [ReplacementRule(source="Charik", replacement="Czarek")],
    )
    model = _FakeModel([model_text])
    injector = _FakeInjector()
    previews = []
    session = DictationSession(
        settings,
        model,
        TextReplacementEngine(settings.replacements),
        injector,
        postprocessor=postprocessor,
        on_preview=previews.append,
    )
    session._finalize_recording(np.ones(16000, dtype=np.float32) * 0.05)
    return injector, previews


def test_session_runs_ai_cleanup_before_replacements():
    fake = _FakePostProcessor(text="i told Charik, no wait, Czarek, about it.")
    injector, previews = _run_session(
        postprocessor=fake,
        model_text="i told charik no wait czarek about it",
    )

    # The AI pass sees the raw ASR text and receives the rules as a glossary.
    assert fake.calls[0][0] == "i told charik no wait czarek about it"
    assert fake.calls[0][1] == [("Charik", "Czarek")]
    assert injector.injected == ["i told Czarek, no wait, Czarek, about it."]
    assert previews[0].ai_cleaned is True
    assert previews[0].raw_text == "i told charik no wait czarek about it"


def test_session_types_raw_text_when_ai_cleanup_fails():
    fake = _FakePostProcessor(error="Endpoint returned HTTP 500: boom")
    injector, previews = _run_session(postprocessor=fake, model_text="keep me")

    assert injector.injected == ["keep me"]
    assert len(previews) == 1
    preview = previews[0]
    assert preview.text == "keep me"
    assert preview.ai_cleaned is False
    assert preview.raw_text == "keep me"


def test_session_skips_ai_when_disabled():
    fake = _FakePostProcessor(text="never used", enabled=False)
    injector, previews = _run_session(postprocessor=fake, model_text="plain")
    assert fake.calls == []
    assert injector.injected == ["plain"]
    assert previews[0].ai_cleaned is False


def test_session_forwards_settings_to_postprocessor():
    fake = _FakePostProcessor()
    settings = AppSettings()
    session = DictationSession(
        settings,
        _FakeModel([]),
        TextReplacementEngine([]),
        _FakeInjector(),
        postprocessor=fake,
    )
    updated = AppSettings()
    updated.postprocess.base_url = "http://127.0.0.1:9999/v1"
    session.update_settings(updated)
    assert fake.configured is updated.postprocess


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
