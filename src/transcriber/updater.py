"""Update the app in place from its git checkout.

The Settings dialog calls `check()` and `apply()`. Both run git against the
directory that holds this package, so they only work when the app was installed
from a clone (`pip install -e .`). A wheel install has no checkout, and
`check()` reports that instead of guessing.

Rules this module keeps:

- Git never prompts. `GIT_TERMINAL_PROMPT=0` makes a private or moved remote
  fail fast instead of hanging the worker thread.
- A dirty tree is refused before `git pull`. `--ff-only` alone would fail later
  with a message that does not say what to do.
- The code updates even when the dependency install fails. A pulled fix is worth
  keeping; the message names the one command that finishes the job.
- `restart_command()` is a pure function, so the delayed relaunch is testable
  without spawning anything.
"""

from __future__ import annotations

import logging
import os
import shlex
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from .launcher import launch_command

logger = logging.getLogger(__name__)

GIT_TIMEOUT_S = 60.0
PULL_TIMEOUT_S = 180.0
PIP_TIMEOUT_S = 900.0

# Reported by check() rather than raised: "no update" is a normal answer.
STATE_AVAILABLE = "available"
STATE_CURRENT = "current"
STATE_UNKNOWN = "unknown"
STATE_UNSUPPORTED = "unsupported"


class UpdateError(RuntimeError):
    """An update step failed. The message is safe to show to the user."""


@dataclass(frozen=True)
class UpdateStatus:
    state: str
    detail: str
    branch: str = ""
    local_sha: str = ""
    remote_sha: str = ""
    behind: int = 0
    ahead: int = 0
    dirty: bool = False


@dataclass(frozen=True)
class UpdateResult:
    updated: bool
    detail: str
    log: str = ""
    restart_needed: bool = False


# ---------------------------------------------------------------------------
# Locating the checkout
# ---------------------------------------------------------------------------


def source_root(start: Path | None = None) -> Path | None:
    """Return the clone that holds this package, or None for a wheel install."""
    here = (start or Path(__file__)).resolve()
    for parent in (here, *here.parents):
        if (parent / ".git").exists() and (parent / "pyproject.toml").is_file():
            return parent
    return None


def _git_env() -> dict[str, str]:
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env.setdefault("GIT_ASKPASS", "")
    env.setdefault("GCM_INTERACTIVE", "never")
    return env


def _git(root: Path, *args: str, timeout: float = GIT_TIMEOUT_S) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            ["git", *args],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=timeout,
            env=_git_env(),
        )
    except FileNotFoundError as exc:
        raise UpdateError(
            "Git is not installed, or it is not on PATH. Install git from https://git-scm.com "
            "and try again."
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise UpdateError(f"git {args[0]} took longer than {timeout:.0f} s and was stopped.") from exc


def _one_line(text: str, limit: int = 300) -> str:
    flat = " ".join((text or "").split())
    return flat[:limit]


def _failure(action: str, result: subprocess.CompletedProcess[str]) -> str:
    detail = _one_line(result.stderr) or _one_line(result.stdout)
    return f"{action} failed. {detail}" if detail else f"{action} failed."


# ---------------------------------------------------------------------------
# Checking
# ---------------------------------------------------------------------------


def check(root: Path | None = None) -> UpdateStatus:
    """Fetch from origin and report whether the checkout is behind it."""
    checkout = root or source_root()
    if checkout is None:
        return UpdateStatus(
            STATE_UNSUPPORTED,
            "This copy was installed from a package, not from a git clone, so it cannot update "
            "itself. Reinstall from the repository to turn this button on.",
        )

    branch = _git(checkout, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    if not branch or branch == "HEAD":
        return UpdateStatus(
            STATE_UNKNOWN,
            f"The checkout at {checkout} is not on a branch. Run: git switch main",
        )

    local_sha = _git(checkout, "rev-parse", "--short", "HEAD").stdout.strip()
    dirty = bool(_git(checkout, "status", "--porcelain").stdout.strip())

    fetch = _git(checkout, "fetch", "--quiet", "origin")
    if fetch.returncode != 0:
        return UpdateStatus(
            STATE_UNKNOWN,
            _failure("Fetching from origin", fetch),
            branch=branch,
            local_sha=local_sha,
            dirty=dirty,
        )

    upstream = f"origin/{branch}"
    remote = _git(checkout, "rev-parse", "--short", upstream)
    if remote.returncode != 0:
        return UpdateStatus(
            STATE_UNKNOWN,
            f"No branch named {upstream} on origin. The remote may have renamed it.",
            branch=branch,
            local_sha=local_sha,
            dirty=dirty,
        )
    remote_sha = remote.stdout.strip()

    behind = int(_git(checkout, "rev-list", "--count", f"HEAD..{upstream}").stdout.strip() or 0)
    ahead = int(_git(checkout, "rev-list", "--count", f"{upstream}..HEAD").stdout.strip() or 0)

    if behind and dirty:
        detail = (
            f"{behind} new commit(s) on origin/{branch}. The checkout has uncommitted changes, "
            "so the update will stop until you commit or stash them."
        )
    elif behind:
        detail = f"{behind} new commit(s) on origin/{branch}."
    elif ahead:
        detail = f"The checkout has {ahead} local commit(s) that origin/{branch} does not have."
    else:
        detail = f"Up to date with origin/{branch}."

    return UpdateStatus(
        STATE_AVAILABLE if behind else STATE_CURRENT,
        detail,
        branch=branch,
        local_sha=local_sha,
        remote_sha=remote_sha,
        behind=behind,
        ahead=ahead,
        dirty=dirty,
    )


# ---------------------------------------------------------------------------
# Applying
# ---------------------------------------------------------------------------


def _install_dependencies(root: Path) -> tuple[bool, str]:
    try:
        result = subprocess.run(
            [sys.executable, "-m", "pip", "install", "-e", "."],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=PIP_TIMEOUT_S,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, f"pip install -e . did not finish. {exc}"
    output = (result.stdout + result.stderr).strip()
    if result.returncode != 0:
        return False, _one_line(output) or "pip install -e . failed."
    return True, output


def apply(root: Path | None = None) -> UpdateResult:
    """Pull the checkout forward, then reinstall if the package metadata moved."""
    checkout = root or source_root()
    if checkout is None:
        raise UpdateError(
            "This copy was installed from a package, not from a git clone. Reinstall from the "
            "repository to enable in-app updates."
        )

    branch = _git(checkout, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    if not branch or branch == "HEAD":
        raise UpdateError(f"The checkout at {checkout} is not on a branch. Run: git switch main")

    if _git(checkout, "status", "--porcelain").stdout.strip():
        raise UpdateError(
            "The checkout has uncommitted changes, so git will not pull over them. Commit or "
            f"stash them in {checkout}, then try again."
        )

    before = _git(checkout, "rev-parse", "HEAD").stdout.strip()
    pull = _git(checkout, "pull", "--ff-only", timeout=PULL_TIMEOUT_S)
    if pull.returncode != 0:
        return UpdateResult(False, _failure("Git pull", pull), _one_line(pull.stdout + pull.stderr, 2000))

    after = _git(checkout, "rev-parse", "HEAD").stdout.strip()
    if before == after:
        return UpdateResult(False, "Already up to date. Nothing to install.", _one_line(pull.stdout, 2000))

    changed = [
        line.strip()
        for line in _git(checkout, "diff", "--name-only", before, after).stdout.splitlines()
        if line.strip()
    ]
    short_before, short_after = before[:7], after[:7]
    log = "\n".join(changed[:200])

    if "pyproject.toml" in changed:
        ok, output = _install_dependencies(checkout)
        log = f"{log}\n\n{output}".strip()
        if not ok:
            return UpdateResult(
                True,
                f"Code updated {short_before} -> {short_after}, but installing dependencies failed. "
                f"Restart the app, then run this in {checkout}: {sys.executable} -m pip install -e .",
                log,
                restart_needed=True,
            )

    return UpdateResult(
        True,
        f"Updated {short_before} -> {short_after} ({len(changed)} file(s) changed). Restart to use it.",
        log,
        restart_needed=True,
    )


# ---------------------------------------------------------------------------
# Relaunching
# ---------------------------------------------------------------------------


def restart_command(delay_s: float = 1.5) -> list[str]:
    """Command that waits for this process to exit, then starts a fresh copy.

    `--restarted` tells the new process to wait for the lock instead of exiting.
    That flag is the only difference between a restart and a user who launched
    the app a second time.
    """
    command = [*launch_command(), "--restarted"]
    if os.name == "nt":
        seconds = max(1, int(round(delay_s)))
        return ["cmd", "/c", f"timeout /t {seconds} /nobreak >nul & " + subprocess.list2cmdline(command)]
    return ["/bin/sh", "-c", f"sleep {delay_s:g}; exec " + shlex.join(command)]


def spawn_restart(delay_s: float = 1.5) -> bool:
    """Start a replacement process. Returns False when it could not start."""
    try:
        subprocess.Popen(
            restart_command(delay_s),
            cwd=str(source_root() or Path.cwd()),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            start_new_session=os.name != "nt",
        )
    except OSError as exc:
        logger.warning("Could not start the replacement process: %s", exc)
        return False
    return True
