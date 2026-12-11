"""Tests for real-time text replacement overrides."""

from __future__ import annotations

from transcriber.config import ReplacementRule
from transcriber.replacements import TextReplacementEngine, validate_rule


def test_longest_match_and_non_recursive_replacement():
    rules = [
        ReplacementRule(source="cohere", replacement="Cohere"),
        ReplacementRule(source="cohere transcribe nano", replacement="Cohere Transcribe 2 Nano"),
        ReplacementRule(source="nano", replacement="NANO"),
    ]
    engine = TextReplacementEngine(rules)
    res = engine.apply("I love cohere transcribe nano and cohere models.")
    assert res.text == "I love Cohere Transcribe 2 Nano and Cohere models."
    assert res.changed
    assert len(res.applied) == 2


def test_whole_word_vs_substring():
    rules = [
        ReplacementRule(source="cat", replacement="feline", whole_word=True),
        ReplacementRule(source="foo", replacement="bar", whole_word=False),
    ]
    engine = TextReplacementEngine(rules)
    res = engine.apply("The cat is in a category with foobar.")
    assert res.text == "The feline is in a category with barbar."


def test_case_sensitive_and_disabled_rules():
    rules = [
        ReplacementRule(source="API", replacement="Application Programming Interface", case_sensitive=True),
        ReplacementRule(source="secret", replacement="REDACTED", enabled=False),
    ]
    engine = TextReplacementEngine(rules)
    res = engine.apply("api calls use API with a secret key")
    assert res.text == "api calls use Application Programming Interface with a secret key"


def test_newline_cleanup():
    rules = [ReplacementRule(source="new line", replacement="\n")]
    engine = TextReplacementEngine(rules)
    res = engine.apply("first line new line second line")
    assert res.text == "first line\nsecond line"


def test_regex_replacement_and_redos_validation():
    good = ReplacementRule(source=r"ticket (\d+)", replacement=r"JIRA-\1", is_regex=True)
    assert validate_rule(good) is None

    bad_syntax = ReplacementRule(source=r"[unclosed", replacement="x", is_regex=True)
    assert validate_rule(bad_syntax) is not None

    redos = ReplacementRule(source=r"(a+)+b", replacement="x", is_regex=True)
    assert validate_rule(redos) is not None

    engine = TextReplacementEngine([good, bad_syntax, redos])
    res = engine.apply("Please check ticket 421 today.")
    assert res.text == "Please check JIRA-421 today."


def test_non_word_boundary_symbols():
    rules = [ReplacementRule(source="c++", replacement="C++", whole_word=True)]
    engine = TextReplacementEngine(rules)
    assert engine.apply("writing c++ code").text == "writing C++ code"
