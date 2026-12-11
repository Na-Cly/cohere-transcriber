"""Tests for AudioRecorder callback, resampling, and RMS computation."""

from __future__ import annotations

import sys
import types

import numpy as np

from transcriber.audio import AudioRecorder, compute_rms, resample_linear


def test_audio_recorder_callback_captures_chunks_and_levels(monkeypatch):
    captured_callback = {}

    class _FakeInputStream:
        def __init__(self, *, callback, **kwargs):
            captured_callback["fn"] = callback

        def start(self):
            pass

        def stop(self):
            pass

        def close(self):
            pass

    fake_sd = types.SimpleNamespace(
        InputStream=_FakeInputStream,
        query_devices=lambda *a, **kw: {"default_samplerate": 16000},
    )
    monkeypatch.setitem(sys.modules, "sounddevice", fake_sd)

    levels: list[float] = []
    chunks: list[np.ndarray] = []
    rec = AudioRecorder(on_level=levels.append, on_chunk=lambda c, rms: chunks.append(c))
    rec.start()

    indata = np.full((320, 1), 0.25, dtype=np.float32)
    captured_callback["fn"](indata, 320, None, None)

    audio = rec.stop()
    assert audio.shape == (320,)
    assert np.allclose(audio, 0.25)
    assert len(levels) == 1 and abs(levels[0] - 0.25) < 1e-4
    assert len(chunks) == 1


def test_compute_rms_and_resample():
    assert compute_rms(np.zeros(10, dtype=np.float32)) == 0.0
    resampled = resample_linear(np.ones(480, dtype=np.float32), 48000, 16000)
    assert resampled.shape == (160,)
    assert resampled.dtype == np.float32
