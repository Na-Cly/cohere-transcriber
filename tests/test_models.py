"""Tests for the speech-model registry."""

from __future__ import annotations

import pytest

from transcriber import DEFAULT_MODEL_ID
from transcriber.models import (
    DEFAULT_MODEL_KEY,
    MODEL_BY_KEY,
    MODEL_BY_REPO_ID,
    MODEL_KEYS,
    MODEL_SPECS,
    describe_model,
    get_model_spec,
    is_known_model,
    model_label,
    repo_id_for,
)


def test_default_model_is_the_nano_checkpoint():
    assert DEFAULT_MODEL_KEY == "nano"
    assert DEFAULT_MODEL_ID == MODEL_BY_KEY["nano"].repo_id


def test_both_cohere_checkpoints_are_offered():
    assert MODEL_KEYS == ("nano", "full")
    nano = MODEL_BY_KEY["nano"]
    full = MODEL_BY_KEY["full"]
    assert nano.repo_id == "CohereLabs/cohere-transcribe-2.0-nano"
    assert full.repo_id == "CohereLabs/cohere-transcribe-2.0"
    # The full model is the bigger one on every axis that matters.
    assert full.download_gb > nano.download_gb
    assert full.memory_gb > nano.memory_gb
    assert nano.params == "450M"
    assert full.params == "2B"
    assert all(spec.label.startswith("Cohere Transcribe 2") for spec in MODEL_SPECS)


def test_lookup_accepts_key_and_repo_id():
    assert get_model_spec("nano") is MODEL_BY_KEY["nano"]
    assert get_model_spec("FULL") is MODEL_BY_KEY["full"]
    assert get_model_spec(MODEL_BY_KEY["full"].repo_id) is MODEL_BY_KEY["full"]
    assert get_model_spec(" org/custom ") is None
    assert get_model_spec("") is None
    assert get_model_spec(None) is None


def test_labels_and_descriptions():
    assert model_label(MODEL_BY_KEY["nano"].repo_id) == "Cohere Transcribe 2 Nano"
    assert model_label("full") == "Cohere Transcribe 2"
    assert model_label("org/custom") == "custom model (org/custom)"
    assert model_label("") == "custom model (none)"

    described = describe_model("full")
    assert "2B" in described
    assert "4.3 GB" in described
    assert "org/custom" in describe_model("org/custom")


def test_repo_id_for_keeps_unknown_ids_untouched():
    assert repo_id_for("nano") == MODEL_BY_KEY["nano"].repo_id
    assert repo_id_for("  org/custom  ") == "org/custom"
    assert is_known_model("full") is True
    assert is_known_model("org/custom") is False


@pytest.mark.parametrize("spec", MODEL_SPECS)
def test_specs_are_consistent(spec):
    assert spec.key and spec.repo_id and spec.label
    assert spec.download_gb > 0 and spec.memory_gb > 0
    assert spec.languages >= 14
    assert spec.best_for and spec.note
