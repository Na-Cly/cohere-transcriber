"""Cohere Transcribe 2 inference engine via Hugging Face Transformers.

Which checkpoint loads is decided by ``model_id`` (see ``models.py``): the 450M
Nano default, the full 2B model, or any compatible Hugging Face id typed in by
the user. The architectures are identical, so nothing below is size-specific.
"""

from __future__ import annotations

import logging
import threading
from typing import TYPE_CHECKING, Callable, Protocol

from . import DEFAULT_MODEL_ID
from .models import model_label, repo_id_for

if TYPE_CHECKING:
    import numpy as np

logger = logging.getLogger(__name__)

TARGET_SAMPLE_RATE = 16000


class TranscriptionBackend(Protocol):
    """Protocol for ASR engines (allows clean unit testing with lightweight fakes)."""

    @property
    def is_loaded(self) -> bool: ...

    @property
    def device_label(self) -> str: ...

    def load(self, progress_callback: Callable[[str], None] | None = None) -> None: ...

    def transcribe(
        self,
        audio: np.ndarray,
        *,
        language: str = "en",
        transcript_mode: str = "clean",
    ) -> str: ...


class CohereTranscribeEngine:
    """Thread-safe wrapper around a Cohere Transcribe 2 checkpoint."""

    def __init__(self, model_id: str = DEFAULT_MODEL_ID, device: str = "auto") -> None:
        self.model_id = model_id
        self.requested_device = device
        self._processor = None
        self._model = None
        self._device_label = "unloaded"
        self._lock = threading.Lock()
        self._load_lock = threading.Lock()

    @property
    def is_loaded(self) -> bool:
        return self._model is not None and self._processor is not None

    @property
    def device_label(self) -> str:
        return self._device_label

    @staticmethod
    def _resolve_device_and_dtype(requested: str):
        import torch

        if requested == "cuda" and torch.cuda.is_available():
            device = "cuda"
        elif requested == "mps" and getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
            device = "mps"
        elif requested == "cpu":
            device = "cpu"
        else:
            if torch.cuda.is_available():
                device = "cuda"
            elif getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
                device = "mps"
            else:
                device = "cpu"

        if device == "cuda":
            dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
        elif device == "mps":
            # Both Cohere Transcribe 2 checkpoints ship BF16 weights; keeping that dtype
            # avoids casting 450M (Nano) or 2B (full) params to FP16 on Apple Silicon.
            dtype = torch.bfloat16
        else:
            dtype = torch.float32
        return device, dtype

    @staticmethod
    def _from_pretrained_cache_first(loader_cls, model_id: str, **kwargs):
        """Try loading from the local Hugging Face cache first to avoid online HEAD latency."""
        try:
            return loader_cls.from_pretrained(model_id, local_files_only=True, **kwargs)
        except OSError:
            return loader_cls.from_pretrained(model_id, **kwargs)

    def load(self, progress_callback: Callable[[str], None] | None = None) -> None:
        with self._load_lock:
            if self.is_loaded:
                return

            label = model_label(self.model_id)
            repo_id = repo_id_for(self.model_id)

            if progress_callback:
                progress_callback(f"Loading {label}...")

            from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor
            from transformers.utils import logging as hf_logging

            hf_logging.disable_progress_bar()

            device, dtype = self._resolve_device_and_dtype(self.requested_device)

            if progress_callback:
                progress_callback("Loading processor...")
            processor = self._from_pretrained_cache_first(AutoProcessor, repo_id)

            if progress_callback:
                progress_callback(f"Loading model on {device}...")

            model_kwargs: dict[str, object] = {
                "dtype": dtype,
                "low_cpu_mem_usage": True,
            }
            if device != "cpu":
                model_kwargs["device_map"] = {"": device}

            try:
                model = self._from_pretrained_cache_first(
                    AutoModelForSpeechSeq2Seq,
                    repo_id,
                    **model_kwargs,
                )
            except Exception:
                # Fallback if accelerate/device_map or dtype kwarg isn't supported in an environment
                fallback_kwargs: dict[str, object] = {"low_cpu_mem_usage": True}
                try:
                    model = self._from_pretrained_cache_first(
                        AutoModelForSpeechSeq2Seq,
                        repo_id,
                        dtype=dtype,
                        **fallback_kwargs,
                    )
                except TypeError:
                    model = self._from_pretrained_cache_first(
                        AutoModelForSpeechSeq2Seq,
                        repo_id,
                        torch_dtype=dtype,
                        **fallback_kwargs,
                    )
                model = model.to(device)

            model.eval()

            self._processor = processor
            self._model = model
            self._device_label = f"{device} ({str(dtype).replace('torch.', '')})"
            logger.info("Loaded %s (%s) on %s", label, repo_id, self._device_label)

            # Compile Metal/CUDA kernels on a tiny silent buffer so the first spoken
            # word in Live Mode decodes immediately (~200 ms instead of ~2.5 s).
            if device in ("mps", "cuda"):
                if progress_callback:
                    progress_callback(f"Warming up {device.upper()}...")
                try:
                    import numpy as np

                    self.transcribe(np.zeros(int(TARGET_SAMPLE_RATE * 0.25), dtype=np.float32))
                except Exception as exc:
                    logger.debug("Warmup pass skipped: %s", exc)

            if progress_callback:
                progress_callback(f"Ready on {self._device_label}")

    def reload(self, model_id: str, device: str, progress_callback: Callable[[str], None] | None = None) -> None:
        with self._load_lock:
            if model_id == self.model_id and device == self.requested_device and self.is_loaded:
                return
            with self._lock:
                self._model = None
                self._processor = None
                self._device_label = "unloaded"
                self.model_id = model_id
                self.requested_device = device
        self.load(progress_callback=progress_callback)

    def transcribe(
        self,
        audio: np.ndarray,
        *,
        language: str = "en",
        transcript_mode: str = "clean",
    ) -> str:
        """Transcribe a 16 kHz mono float32 waveform into text."""
        if audio is None or len(audio) == 0:
            return ""

        if not self.is_loaded:
            self.load()

        import numpy as np
        import torch

        waveform = np.asarray(audio, dtype=np.float32)
        if waveform.ndim > 1:
            waveform = waveform.mean(axis=-1)
        waveform = np.clip(waveform, -1.0, 1.0)

        # Skip clips shorter than ~100ms
        if waveform.shape[0] < int(TARGET_SAMPLE_RATE * 0.1):
            return ""

        lang_arg: str | None = None if (not language or language == "auto") else language
        mode_arg = transcript_mode if transcript_mode in ("clean", "verbatim") else "clean"

        with self._lock:
            processor = self._processor
            model = self._model
            assert processor is not None and model is not None

            request_kwargs: dict[str, object] = {"language": lang_arg}
            try:
                inputs = processor.apply_transcription_request(
                    waveform,
                    transcript_mode=mode_arg,
                    **request_kwargs,
                )
            except TypeError:
                inputs = processor.apply_transcription_request(waveform, **request_kwargs)

            audio_chunk_index = inputs.get("audio_chunk_index") if hasattr(inputs, "get") else None
            inputs = inputs.to(model.device, dtype=model.dtype)

            with torch.inference_mode():
                outputs = model.generate(**inputs)

            decode_kwargs: dict[str, object] = {"skip_special_tokens": True}
            if audio_chunk_index is not None:
                decode_kwargs["audio_chunk_index"] = audio_chunk_index

            try:
                decoded = processor.decode(outputs, **decode_kwargs)
            except TypeError:
                decoded = processor.decode(outputs, skip_special_tokens=True)

            if isinstance(decoded, list):
                text = decoded[0] if decoded else ""
            else:
                text = str(decoded)

            return text.strip()
