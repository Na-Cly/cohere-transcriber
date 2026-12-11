"""Tests for the in-app updater. Real git runs against throwaway repositories."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from transcriber import updater
from transcriber.updater import (
    STATE_AVAILABLE,
    STATE_CURRENT,
    STATE_UNKNOWN,
    STATE_UNSUPPORTED,
    UpdateError,
    apply,
    check,
    restart_command,
    source_root,
)

PYPROJECT = """[project]
name = "cohere-transcriber"
version = "0.2.0"
"""


def _git(cwd: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout


def _commit(repo: Path, message: str) -> str:
    _git(repo, "-c", "user.email=t@example.com", "-c", "user.name=Test", "add", "-A")
    _git(repo, "-c", "user.email=t@example.com", "-c", "user.name=Test", "commit", "-m", message)
    return _git(repo, "rev-parse", "HEAD").strip()


@pytest.fixture
def repos(tmp_path: Path) -> tuple[Path, Path, Path]:
    """Return (origin bare, seed clone, checkout clone) with one pushed commit."""
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "--bare", "-b", "main", str(origin)], check=True, capture_output=True)

    seed = tmp_path / "seed"
    subprocess.run(["git", "clone", str(origin), str(seed)], check=True, capture_output=True)
    (seed / "pyproject.toml").write_text(PYPROJECT, encoding="utf-8")
    (seed / "app.py").write_text("VERSION = 1\n", encoding="utf-8")
    _commit(seed, "first")
    _git(seed, "push", "-u", "origin", "main")

    checkout = tmp_path / "checkout"
    subprocess.run(["git", "clone", str(origin), str(checkout)], check=True, capture_output=True)
    return origin, seed, checkout


def _publish(seed: Path, *, pyproject: bool = False) -> None:
    if pyproject:
        (seed / "pyproject.toml").write_text(PYPROJECT.replace("0.2.0", "0.3.0"), encoding="utf-8")
    else:
        (seed / "app.py").write_text("VERSION = 2\n", encoding="utf-8")
    _commit(seed, "second")
    _git(seed, "push", "origin", "main")


def test_source_root_finds_the_checkout(repos) -> None:
    _, _, checkout = repos
    assert source_root(checkout) == checkout.resolve()
    assert source_root(checkout / "src" / "app.py") == checkout.resolve()


def test_source_root_ignores_a_plain_directory(tmp_path: Path) -> None:
    assert source_root(tmp_path) is None


def test_check_reports_a_new_upstream_commit(repos) -> None:
    _, seed, checkout = repos
    _publish(seed)

    status = check(checkout)

    assert status.state == STATE_AVAILABLE
    assert status.behind == 1
    assert status.ahead == 0
    assert status.branch == "main"
    assert status.local_sha and status.remote_sha


def test_check_reports_up_to_date(repos) -> None:
    _, _, checkout = repos

    status = check(checkout)

    assert status.state == STATE_CURRENT
    assert status.behind == 0
    assert "Up to date" in status.detail


def test_check_reports_a_missing_remote(repos) -> None:
    _, _, checkout = repos
    _git(checkout, "remote", "remove", "origin")

    status = check(checkout)

    assert status.state == STATE_UNKNOWN
    assert "Fetching from origin" in status.detail


def test_check_reports_unsupported_without_a_checkout(monkeypatch) -> None:
    monkeypatch.setattr(updater, "source_root", lambda *args, **kwargs: None)

    status = check()

    assert status.state == STATE_UNSUPPORTED
    assert "git clone" in status.detail


def test_apply_raises_without_a_checkout(monkeypatch) -> None:
    monkeypatch.setattr(updater, "source_root", lambda *args, **kwargs: None)

    with pytest.raises(UpdateError) as error:
        apply()

    assert "git clone" in str(error.value)


def test_apply_pulls_the_new_commit(repos) -> None:
    _, seed, checkout = repos
    _publish(seed)

    result = apply(checkout)

    assert result.updated is True
    assert result.restart_needed is True
    assert "Updated" in result.detail
    assert (checkout / "app.py").read_text(encoding="utf-8") == "VERSION = 2\n"


def test_apply_refuses_a_dirty_tree(repos) -> None:
    _, seed, checkout = repos
    _publish(seed)
    (checkout / "app.py").write_text("VERSION = 99\n", encoding="utf-8")

    with pytest.raises(UpdateError) as error:
        apply(checkout)

    assert "uncommitted changes" in str(error.value)
    assert (checkout / "app.py").read_text(encoding="utf-8") == "VERSION = 99\n"


def test_apply_reports_already_current(repos) -> None:
    _, _, checkout = repos

    result = apply(checkout)

    assert result.updated is False
    assert result.restart_needed is False
    assert "Already up to date" in result.detail


def test_apply_skips_pip_when_metadata_did_not_move(repos, monkeypatch) -> None:
    _, seed, checkout = repos
    _publish(seed, pyproject=False)
    calls: list[Path] = []
    monkeypatch.setattr(updater, "_install_dependencies", lambda root: (calls.append(root), (True, ""))[1])

    apply(checkout)

    assert calls == []


def test_apply_installs_dependencies_when_pyproject_moves(repos, monkeypatch) -> None:
    _, seed, checkout = repos
    _publish(seed, pyproject=True)
    calls: list[Path] = []
    monkeypatch.setattr(updater, "_install_dependencies", lambda root: (calls.append(root), (True, "ok"))[1])

    result = apply(checkout)

    assert len(calls) == 1
    assert result.updated is True
    assert "ok" in result.log


def test_apply_keeps_the_pull_when_dependencies_fail(repos, monkeypatch) -> None:
    _, seed, checkout = repos
    _publish(seed, pyproject=True)
    monkeypatch.setattr(updater, "_install_dependencies", lambda root: (False, "no network"))

    result = apply(checkout)

    assert result.updated is True
    assert result.restart_needed is True
    assert "pip install -e ." in result.detail


@pytest.mark.skipif(os.name == "nt", reason="the POSIX relaunch wrapper is not used on Windows")
def test_restart_command_waits_then_launches(monkeypatch) -> None:
    monkeypatch.setattr(updater, "launch_command", lambda: ["/venv/bin/transcriber"])

    command = restart_command(2)

    assert command[0] == "/bin/sh"
    assert "sleep 2;" in command[2]
    assert "exec /venv/bin/transcriber --restarted" in command[2]
