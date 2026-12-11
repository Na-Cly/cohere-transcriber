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
        shortcut_overlay="Alt+Shift+H",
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
    assert loaded.shortcut_overlay == "Alt+Shift+H"
    assert len(loaded.replacements) == 2
    assert loaded.replacements[0].replacement == "dev@example.com"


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
