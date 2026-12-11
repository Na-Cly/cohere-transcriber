"""Cross-platform 16 kHz mono microphone capture, device enumeration, and VAD helpers."""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable

from .model import TARGET_SAMPLE_RATE

if TYPE_CHECKING:
    import numpy as np

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class MicrophoneDevice:
    """Represents an available audio input device."""

    index: int
    name: str
    channels: int
    default_samplerate: float
    is_default: bool = False


def list_microphones() -> list[MicrophoneDevice]:
    """Enumerate available input microphones via PortAudio (`sounddevice`)."""
    try:
        import sounddevice as sd
    except Exception as exc:
        logger.warning("sounddevice unavailable: %s", exc)
        return []

    try:
        devices = sd.query_devices()
        default_input = sd.default.device[0] if isinstance(sd.default.device, (tuple, list)) else sd.default.device
    except Exception as exc:
        logger.warning("Failed to query audio devices: %s", exc)
        return []

    result: list[MicrophoneDevice] = []
    for idx, dev in enumerate(devices):
        max_in = int(dev.get("max_input_channels", 0))
        if max_in <= 0:
            continue
        result.append(
            MicrophoneDevice(
                index=idx,
                name=str(dev.get("name", f"Input {idx}")),
                channels=max_in,
                default_samplerate=float(dev.get("default_samplerate", TARGET_SAMPLE_RATE)),
                is_default=(idx == default_input),
            )
        )
    return result


def resolve_device_index(microphone_name: str) -> int | None:
    """Resolve a configured microphone name to its current PortAudio device index.

    Returns None for the system default input device.
    """
    if not microphone_name:
        return None
    for dev in list_microphones():
        if dev.name == microphone_name:
            return dev.index
    return None


def compute_rms(samples: np.ndarray) -> float:
    import numpy as np

    if samples.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(np.square(samples, dtype=np.float64))))


def resample_linear(audio: np.ndarray, src_rate: int, dst_rate: int) -> np.ndarray:
    """Lightweight high-speed linear resampler for non-16kHz microphones."""
    import numpy as np

    if src_rate == dst_rate or audio.size == 0:
        return audio.astype(np.float32, copy=False)
    dst_len = max(1, int(round(audio.shape[0] * dst_rate / src_rate)))
    x_old = np.linspace(0.0, 1.0, num=audio.shape[0], endpoint=False)
    x_new = np.linspace(0.0, 1.0, num=dst_len, endpoint=False)
    return np.interp(x_new, x_old, audio).astype(np.float32)


class AudioRecorder:
    """Streams mono 16 kHz float32 audio from a selected microphone."""

    def __init__(
        self,
        *,
        microphone_name: str = "",
        sample_rate: int = TARGET_SAMPLE_RATE,
        block_duration_ms: int = 50,
        on_level: Callable[[float], None] | None = None,
        on_chunk: Callable[[np.ndarray, float], None] | None = None,
    ) -> None:
        self.microphone_name = microphone_name
        self.sample_rate = sample_rate
        self.block_duration_ms = block_duration_ms
        self._on_level = on_level
        self._on_chunk = on_chunk

        self._stream = None
        self._native_rate = sample_rate
        self._lock = threading.Lock()
        self._chunks: list[np.ndarray] = []
        self._total_samples = 0
        self._running = False

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def duration_seconds(self) -> float:
        with self._lock:
            return self._total_samples / float(self.sample_rate)

    def start(self) -> None:
        if self._running:
            return
        import numpy as np
        import sounddevice as sd

        device_idx = resolve_device_index(self.microphone_name)
        self.clear()

        def _callback(indata: np.ndarray, frames: int, time_info, status) -> None:  # noqa: ANN001
            if status:
                logger.debug("Audio input status: %s", status)
            mono = indata[:, 0].astype(np.float32, copy=True) if indata.ndim > 1 else indata.astype(np.float32, copy=True)
            if self._native_rate != self.sample_rate:
                mono = resample_linear(mono, self._native_rate, self.sample_rate)
            rms = compute_rms(mono)
            with self._lock:
                self._chunks.append(mono)
                self._total_samples += mono.shape[0]
            if self._on_level is not None:
                try:
                    self._on_level(rms)
                except Exception:
                    pass
            if self._on_chunk is not None:
                try:
                    self._on_chunk(mono, rms)
                except Exception:
                    pass

        # Try opening directly at 16 kHz; if the microphone hardware refuses 16 kHz,
        # fall back to the device's default samplerate and resample on the fly.
        rates_to_try = [self.sample_rate]
        try:
            dev_info = sd.query_devices(device_idx, "input")
            native = int(round(float(dev_info.get("default_samplerate", self.sample_rate))))
            if native != self.sample_rate and native > 0:
                rates_to_try.append(native)
        except Exception:
            pass

        last_err: Exception | None = None
        for rate in rates_to_try:
            blocksize = max(128, int(rate * self.block_duration_ms / 1000))
            try:
                self._native_rate = rate
                self._stream = sd.InputStream(
                    device=device_idx,
                    channels=1,
                    samplerate=rate,
                    dtype="float32",
                    blocksize=blocksize,
                    callback=_callback,
                )
                self._stream.start()
                self._running = True
                logger.info(
                    "Started audio capture (device=%s, native_rate=%s -> target=%s)",
                    device_idx if device_idx is not None else "default",
                    rate,
                    self.sample_rate,
                )
                return
            except Exception as exc:
                last_err = exc
                if self._stream is not None:
                    try:
                        self._stream.close()
                    except Exception:
                        pass
                    self._stream = None

        raise RuntimeError(f"Failed to open microphone input stream: {last_err}")

    def stop(self) -> np.ndarray:
        """Stop capture and return all recorded 16 kHz mono audio."""
        self._running = False
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception as exc:
                logger.debug("Error closing audio stream: %s", exc)
            self._stream = None
        return self.snapshot()

    def snapshot(self) -> np.ndarray:
        """Return a copy of all currently buffered audio without clearing it."""
        import numpy as np

        with self._lock:
            if not self._chunks:
                return np.zeros(0, dtype=np.float32)
            return np.concatenate(self._chunks, axis=0)

    def clear(self) -> None:
        with self._lock:
            self._chunks.clear()
            self._total_samples = 0
