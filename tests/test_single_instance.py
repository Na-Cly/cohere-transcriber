"""Tests for the single-instance gate."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from transcriber import single_instance
from transcriber.single_instance import InstanceLock, notify_running_instance


def test_a_second_lock_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "running.lock"
    first = InstanceLock(path)
    second = InstanceLock(path)

    assert first.acquire() is True
    assert second.acquire() is False
    first.release()


def test_the_lock_is_reusable_after_release(tmp_path: Path) -> None:
    path = tmp_path / "running.lock"
    first = InstanceLock(path)
    first.acquire()
    first.release()

    second = InstanceLock(path)

    assert second.acquire(timeout_ms=500) is True
    second.release()


def test_the_holder_pid_names_this_process(tmp_path: Path) -> None:
    lock = InstanceLock(tmp_path / "running.lock")
    lock.acquire()

    assert lock.holder_pid() == os.getpid()
    assert lock.is_held is True

    lock.release()
    assert lock.holder_pid() is None
    assert lock.is_held is False


def test_notify_reports_a_dead_instance(monkeypatch) -> None:
    def refuse(*args, **kwargs):
        raise ConnectionError("not running")

    monkeypatch.setattr(single_instance, "send_command", refuse)

    assert notify_running_instance(wait_s=0) is False


def test_notify_asks_for_the_overlay_by_default(monkeypatch) -> None:
    sent: list[str] = []
    monkeypatch.setattr(single_instance, "send_command", lambda command, *a, **k: sent.append(command))

    assert notify_running_instance() is True
    assert sent == ["show"]


def test_notify_opens_settings_when_asked(monkeypatch) -> None:
    sent: list[str] = []
    monkeypatch.setattr(single_instance, "send_command", lambda command, *a, **k: sent.append(command))

    assert notify_running_instance(open_settings=True) is True
    assert sent == ["settings"]


def test_the_ctl_program_can_send_the_show_command() -> None:
    from transcriber.ctl import build_parser

    assert build_parser().parse_args(["show"]).command == "show"
