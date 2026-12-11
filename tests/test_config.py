"""Tests for configuration persistence, validation, and rule import/export."""

from __future__ import annotations

from pathlib import Path

import pytest

from transcriber.config import (
    AppSettings,
    ReplacementRule,
    export_rules,
    import_rules,
    load_settings,
    save_settings,
)


def test_settings_round_trip(tmp_path: Path):
    cfg_path = tmp_path / "settings.json"
    original = AppSettings(
        language="ja",
        transcript_mode="verbatim",
        microphone_name="USB Studio Mic",
        shortcut_overlay="Ctrl+Alt+Shift+O",
        replacements=[
            ReplacementRule(source="my email", replacement="dev@example.com"),
            ReplacementRule(source="bullet", replacement="- ", whole_word=True),
        ],
    )
    save_settings(original, path=cfg_path)
    loaded = load_settings(path=cfg_path)

    assert loaded.language == "ja"
    assert loaded.transcript_mode == "verbatim"
    assert loaded.microphone_name == "USB Studio Mic"
    assert loaded.shortcut_overlay == "Ctrl+Alt+Shift+O"
    assert len(loaded.replacements) == 2
    assert loaded.replacements[0].replacement == "dev@example.com"


def test_default_shortcuts_use_three_keys():
    settings = AppSettings()
    assert settings.shortcut_toggle == "Ctrl+Alt+Space"
    assert settings.shortcut_cancel == "Ctrl+Alt+Escape"
    assert settings.shortcut_overlay == "Ctrl+Alt+H"


def test_legacy_shortcuts_are_upgraded(tmp_path: Path):
    cfg_path = tmp_path / "settings.json"
    cfg_path.write_text(
        '{"shortcut_toggle": "Alt+Space", "shortcut_cancel": "Alt+Escape", '
        '"shortcut_overlay": "Alt+Shift+H"}',
        encoding="utf-8",
    )
    loaded = load_settings(path=cfg_path)
    assert loaded.shortcut_toggle == "Ctrl+Alt+Space"
    assert loaded.shortcut_cancel == "Ctrl+Alt+Escape"
    assert loaded.shortcut_overlay == "Ctrl+Alt+H"


def test_custom_shortcut_is_not_rewritten(tmp_path: Path):
    cfg_path = tmp_path / "settings.json"
    cfg_path.write_text('{"shortcut_toggle": "Ctrl+Shift+F9"}', encoding="utf-8")
    loaded = load_settings(path=cfg_path)
    assert loaded.shortcut_toggle == "Ctrl+Shift+F9"


def test_settings_validation_clamps_out_of_range():
    s = AppSettings(
        language="xx_invalid",
        transcript_mode="invalid",
        overlay_opacity=99.0,
    )
    s.validate()
    assert s.language == "en"
    assert s.transcript_mode == "clean"
    assert s.overlay_opacity == 1.0


def test_import_export_rules_and_size_limit(tmp_path: Path):
    rules_path = tmp_path / "overrides.json"
    rules = [ReplacementRule(source="alpha", replacement="ALPHA")]
    export_rules(rules, rules_path)

    loaded = import_rules(rules_path)
    assert len(loaded) == 1
    assert loaded[0].source == "alpha"
    assert loaded[0].replacement == "ALPHA"

    huge = tmp_path / "huge.json"
    huge.write_bytes(b"a" * (2 * 1024 * 1024 + 10))
    with pytest.raises(ValueError, match="maximum allowed size"):
        import_rules(huge)


def test_overlay_text_timeout_survives_a_round_trip(tmp_path: Path):
    cfg_path = tmp_path / "settings.json"
    save_settings(AppSettings(overlay_text_timeout_s=4.5), path=cfg_path)

    assert load_settings(path=cfg_path).overlay_text_timeout_s == 4.5


def test_overlay_text_timeout_is_clamped():
    negative = AppSettings(overlay_text_timeout_s=-3)
    negative.validate()
    assert negative.overlay_text_timeout_s == 0.0

    huge = AppSettings(overlay_text_timeout_s=99999)
    huge.validate()
    assert huge.overlay_text_timeout_s == 600.0


def test_a_settings_file_without_the_timeout_key_gets_the_default(tmp_path: Path):
    cfg_path = tmp_path / "settings.json"
    cfg_path.write_text('{"language": "en"}', encoding="utf-8")

    assert load_settings(path=cfg_path).overlay_text_timeout_s == 8.0


def test_model_id_round_trips_between_machines(tmp_path: Path):
    """Each machine keeps its own choice: the studio's full model, the laptop's Nano."""
    studio = tmp_path / "studio" / "settings.json"
    laptop = tmp_path / "laptop" / "settings.json"

    full = AppSettings(model_id="CohereLabs/cohere-transcribe-2.0")
    save_settings(full, path=studio)
    save_settings(AppSettings(), path=laptop)

    assert load_settings(path=studio).model_id == "CohereLabs/cohere-transcribe-2.0"
    assert load_settings(path=laptop).model_id == "CohereLabs/cohere-transcribe-2.0-nano"


def test_empty_model_id_falls_back_to_the_default():
    settings = AppSettings(model_id="   ")
    settings.validate()
    assert settings.model_id == "CohereLabs/cohere-transcribe-2.0-nano"

    restored = AppSettings.from_dict({"model_id": ""})
    assert restored.model_id == "CohereLabs/cohere-transcribe-2.0-nano"


def test_unknown_model_id_is_kept_so_a_custom_checkpoint_loads():
    settings = AppSettings.from_dict({"model_id": "someone/cohere-transcribe-2.0-ft"})
    assert settings.model_id == "someone/cohere-transcribe-2.0-ft"
