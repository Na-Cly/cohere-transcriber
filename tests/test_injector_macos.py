"""Tests for the macOS typing path, using a fake Quartz module.

This runs on any operating system. It checks the two things that matter and that no Mac is
needed to verify: the chunks respect the 20 UTF-16 unit limit, and no sleeps remain.
"""

from __future__ import annotations

import sys
import time

from transcriber.injector import TextInjector


class FakeQuartz:
    """Records the events the injector posts."""

    kCGHIDEventTap = 0
    kCGEventFlagMaskCommand = 1 << 20

    def __init__(self) -> None:
        self.events: list[dict[str, object]] = []

    def CGEventCreateKeyboardEvent(self, _source, keycode, down):
        return {"vk": keycode, "down": down}

    def CGEventSetFlags(self, event, flags) -> None:
        event["flags"] = flags

    def CGEventKeyboardSetUnicodeString(self, event, length, chunk) -> None:
        event["units"] = length
        event["chunk"] = chunk

    def CGEventPost(self, _tap, event) -> None:
        self.events.append(event)


def _install_fake(monkeypatch) -> FakeQuartz:
    fake = FakeQuartz()
    monkeypatch.setitem(sys.modules, "Quartz", fake)
    return fake


def test_macos_typing_respects_the_twenty_unit_limit(monkeypatch):
    fake = _install_fake(monkeypatch)
    injector = TextInjector()
    text = "a" * 45

    assert injector._macos_quartz_type(text) is True

    typed = [e for e in fake.events if "chunk" in e]
    assert len(typed) == 6  # 20 + 20 + 5, each as a down and an up event
    for event in fake.events:
        if "units" in event:
            assert event["units"] <= 20
    joined = "".join(str(e["chunk"]) for e in typed if e["down"])
    assert joined == text


def test_macos_typing_has_no_sleeps(monkeypatch):
    """The old path paused 4 ms per chunk: 120 ms for 300 characters."""
    fake = _install_fake(monkeypatch)
    injector = TextInjector()

    started = time.perf_counter()
    assert injector._macos_quartz_type("x" * 300) is True
    elapsed_ms = (time.perf_counter() - started) * 1000.0

    assert len(fake.events) == 30  # 15 chunks, down and up
    assert elapsed_ms < 20.0, f"macOS typing still blocks for {elapsed_ms:.0f} ms"


def test_macos_newline_uses_the_return_key(monkeypatch):
    fake = _install_fake(monkeypatch)
    injector = TextInjector()

    assert injector._macos_quartz_type("a\nb") is True

    returns = [e for e in fake.events if e.get("vk") == 0x24]
    assert len(returns) == 2  # down and up
    assert returns[0]["down"] is True


def test_macos_emoji_is_measured_in_code_units(monkeypatch):
    """An emoji is two UTF-16 units, so ten of them fill one event."""
    fake = _install_fake(monkeypatch)
    injector = TextInjector()

    assert injector._macos_quartz_type("😀" * 10) is True

    typed = [e for e in fake.events if "units" in e]
    assert typed
    assert all(e["units"] <= 20 for e in typed)
