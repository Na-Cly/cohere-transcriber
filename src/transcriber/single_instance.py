"""Keep one copy of the app running at a time.

Two copies fight over the microphone, the global hotkeys, and `ipc.json`, so a
second launch must not start. The gate is a `QLockFile` in the user runtime
directory: Qt already ships it, it records the owner's pid and host, and it
clears a lock left behind by a crash instead of blocking the next start.

The second launch forwards one IPC command to the running copy and exits. That
makes a second double-click do something visible instead of nothing.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path

from PySide6.QtCore import QLockFile

from .config import get_runtime_dir
from .ctl import send_command

logger = logging.getLogger(__name__)

LOCK_FILE_NAME = "running.lock"

# A restart spawns the new copy before the old one has released the lock, so the
# new process waits instead of losing the race. Two seconds would usually do;
# five covers a slow model unload.
RESTART_GRACE_MS = 5000


def lock_path() -> Path:
    return get_runtime_dir() / LOCK_FILE_NAME


class InstanceLock:
    """A held lock proves this process is the only copy."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or lock_path()
        self._lock = QLockFile(str(self.path))
        # Judge staleness by the recorded pid, never by age: a copy that is
        # loading a 900 MB model must not lose its lock to a timer.
        self._lock.setStaleLockTime(0)

    def acquire(self, timeout_ms: int = 0) -> bool:
        return self._lock.tryLock(timeout_ms)

    def release(self) -> None:
        if self._lock.isLocked():
            self._lock.unlock()

    @property
    def is_held(self) -> bool:
        return self._lock.isLocked()

    def holder_pid(self) -> int | None:
        """Return the pid that holds the lock, or None when nobody does."""
        # PySide returns (pid, hostname, appname); pid 0 means the lock is free.
        pid, _host, _app = self._lock.getLockInfo()
        return int(pid) or None


def notify_running_instance(open_settings: bool = False, wait_s: float = 3.0) -> bool:
    """Ask the running copy to show itself. False when nothing answers.

    The wait covers the gap between the lock being taken and the IPC server
    starting, which is a few seconds during a cold model load.
    """
    command = "settings" if open_settings else "show"
    deadline = time.monotonic() + wait_s
    last_error: Exception | None = None
    while True:
        try:
            send_command(command)
            return True
        except Exception as exc:  # noqa: BLE001 - a duplicate launch must never raise
            last_error = exc
        if time.monotonic() >= deadline:
            break
        time.sleep(0.25)
    logger.info("Could not reach the running copy: %s", last_error)
    return False
