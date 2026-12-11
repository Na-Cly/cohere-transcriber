"""Tests for text injection: event building, and the removal of the fixed paste sleeps."""

from __future__ import annotations

import time

import transcriber.injector as injector_module
from transcriber.injector import TextInjector, VK_RETURN, windows_input_events


def test_one_event_per_character():
    events = windows_input_events("ab")
    assert events == [(False, ord("a")), (False, ord("b"))]


def test_newline_becomes_the_enter_key():
    events = windows_input_events("a\nb")
    assert events[1] == (True, VK_RETURN)
    assert len(events) == 3


def test_surrogate_pair_becomes_two_code_units():
    # One emoji is one Python character but two UTF-16 code units.
    events = windows_input_events("😀")
    assert len(events) == 2
    assert all(is_key is False for is_key, _ in events)
    high, low = events[0][1], events[1][1]
    assert 0xD800 <= high <= 0xDBFF
    assert 0xDC00 <= low <= 0xDFFF


def test_empty_text_produces_no_events():
    assert windows_input_events("") == []


def test_paste_does_not_block_on_fixed_sleeps(monkeypatch):
    """The old path slept 150 ms per utterance. It must now return immediately."""
    calls: list[tuple[str, float]] = []

    monkeypatch.setattr(injector_module, "_get_clipboard_text", lambda: "previous text")
    monkeypatch.setattr(
        injector_module, "_set_clipboard_text", lambda value: calls.append((value, 0.0)) or True
    )
    monkeypatch.setattr(TextInjector, "_send_paste_shortcut", lambda self: None)
    monkeypatch.setattr(TextInjector, "_inject_via_keystrokes", lambda self, text: None)

    injector = TextInjector(method="paste")
    started = time.perf_counter()
    injector.inject("hello world")
    elapsed_ms = (time.perf_counter() - started) * 1000.0

    assert elapsed_ms < 60.0, f"paste blocked for {elapsed_ms:.0f} ms"
    assert calls[0][0] == "hello world"


def test_clipboard_restore_is_deferred_and_superseded(monkeypatch):
    """A second paste must cancel the first pending restore, so the clipboard is not clobbered."""
    scheduled: list[tuple[str, object]] = []

    def fake_later(previous, token_check, delay):
        scheduled.append((previous, token_check))

    monkeypatch.setattr(injector_module, "_get_clipboard_text", lambda: "old")
    monkeypatch.setattr(injector_module, "_set_clipboard_text", lambda value: True)
    monkeypatch.setattr(TextInjector, "_send_paste_shortcut", lambda self: None)
    monkeypatch.setattr(injector_module, "_restore_clipboard_later", fake_later)

    injector = TextInjector(method="paste")
    injector.inject("first")
    injector.inject("second")

    assert len(scheduled) == 2
    first_previous, first_check = scheduled[0]
    second_previous, second_check = scheduled[1]
    assert first_previous == "old"
    assert second_previous == "old"
    assert second_check() is True
    assert first_check() is False, "the first restore must be cancelled by the second paste"


def test_stats_record_the_chosen_method(monkeypatch):
    monkeypatch.setattr(TextInjector, "_inject_via_keystrokes", lambda self, text: None)
    injector = TextInjector(method="keystrokes")
    injector.inject("abc")
    assert injector.last_stats["method"] == "keystrokes"
    assert injector.last_stats["chars"] == 3
