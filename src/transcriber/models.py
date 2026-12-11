"""Selectable speech models.

The weights always come from a Hugging Face id stored in ``settings.model_id``,
so every checkpoint in this list is the same code path. The app defaults to the
450M Nano checkpoint because it runs on a laptop; the full 2B checkpoint is one
dropdown away on a machine with the RAM and disk for it.

That choice lives in ``settings.json`` in the per-user config directory, which
is per machine, so a desktop can run the full model while a laptop keeps Nano.

Sizes below are the real ``model.safetensors`` blobs on the Hub (bf16), checked
2026-12-11: Nano 0.91 GB, full 4.29 GB. The RAM and speed figures are measured on
an M-series Mac at bfloat16 with the app's own loader, on the same 9.1 s clip:
Nano 2.4 GB resident, 0.18 s warm decode; full 4.8 GB, 0.34 s.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ModelSpec:
    """One selectable checkpoint."""

    key: str
    repo_id: str
    label: str
    params: str
    download_gb: float
    memory_gb: float
    languages: int
    best_for: str
    note: str


MODEL_SPECS: tuple[ModelSpec, ...] = (
    ModelSpec(
        key="nano",
        repo_id="CohereLabs/cohere-transcribe-2.0-nano",
        label="Cohere Transcribe 2 Nano",
        params="450M",
        download_gb=0.9,
        memory_gb=2.5,
        languages=14,
        best_for="Laptops, low-RAM machines, fastest dictation",
        note="Roughly 0.2 s to transcribe a 9 s dictation on Apple Silicon. The default.",
    ),
    ModelSpec(
        key="full",
        repo_id="CohereLabs/cohere-transcribe-2.0",
        label="Cohere Transcribe 2",
        params="2B",
        download_gb=4.3,
        memory_gb=5.0,
        languages=14,
        best_for="Desktops with headroom; better sentence structure and punctuation",
        note="4.3 GB download and about 5 GB of RAM while loaded; roughly 0.35 s per 9 s dictation on Apple Silicon.",
    ),
)

MODEL_KEYS: tuple[str, ...] = tuple(spec.key for spec in MODEL_SPECS)
DEFAULT_MODEL_KEY = "nano"

MODEL_BY_KEY: dict[str, ModelSpec] = {spec.key: spec for spec in MODEL_SPECS}
MODEL_BY_REPO_ID: dict[str, ModelSpec] = {spec.repo_id: spec for spec in MODEL_SPECS}


def get_model_spec(model_id_or_key: str | None) -> ModelSpec | None:
    """Look a checkpoint up by settings key or by Hugging Face id."""
    if not model_id_or_key:
        return None
    cleaned = model_id_or_key.strip()
    return MODEL_BY_KEY.get(cleaned.lower()) or MODEL_BY_REPO_ID.get(cleaned)


def is_known_model(model_id: str | None) -> bool:
    return get_model_spec(model_id) is not None


def model_label(model_id: str | None) -> str:
    """Human name for a checkpoint, for status lines and progress messages."""
    spec = get_model_spec(model_id)
    if spec is not None:
        return spec.label
    return f"custom model ({(model_id or '').strip() or 'none'})"


def describe_model(model_id: str | None) -> str:
    """One-line summary for dialogs: name, size, and what it is for."""
    spec = get_model_spec(model_id)
    if spec is None:
        return f"Custom Hugging Face model id: {(model_id or '').strip() or 'none'}"
    return (
        f"{spec.label} — {spec.params} parameters, {spec.download_gb:g} GB download, "
        f"~{spec.memory_gb:g} GB RAM. {spec.best_for}."
    )


def repo_id_for(model_id: str) -> str:
    """The Hugging Face id to load: the known spec's, else whatever was typed."""
    spec = get_model_spec(model_id)
    return spec.repo_id if spec is not None else (model_id or "").strip()
