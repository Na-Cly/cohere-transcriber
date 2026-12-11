"""Ultra-fast pure-stdlib CLI controller (`transcriber-ctl`) for OS scripting.

Intentionally avoids importing PyTorch, Transformers, or PySide6 so invoking
commands executes in milliseconds.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


def _resolve_ipc_state_path() -> Path:
    """Locate ipc.json without requiring third-party imports if possible."""
    try:
        from platformdirs import user_config_dir, user_runtime_dir

        for candidate in (Path(user_runtime_dir("cohere-transcriber")), Path(user_config_dir("cohere-transcriber"))):
            path = candidate / "ipc.json"
            if path.exists():
                return path
        return Path(user_runtime_dir("cohere-transcriber")) / "ipc.json"
    except Exception:
        pass

    home = Path.home()
    if sys.platform == "darwin":
        return home / "Library" / "Caches" / "TemporaryItems" / "cohere-transcriber" / "ipc.json"
    if os.name == "nt":
        local_app_data = os.environ.get("LOCALAPPDATA", str(home / "AppData" / "Local"))
        return Path(local_app_data) / "cohere-transcriber" / "ipc.json"
    xdg_runtime = os.environ.get("XDG_RUNTIME_DIR")
    if xdg_runtime:
        return Path(xdg_runtime) / "cohere-transcriber" / "ipc.json"
    return home / ".config" / "cohere-transcriber" / "ipc.json"


def _send(command: str, args: dict[str, Any], state_path: Path, timeout: float = 3.0) -> dict[str, Any]:
    if not state_path.exists():
        raise ConnectionError(
            "Cohere Transcriber is not running. Launch it first with 'transcriber'."
        )
    state = json.loads(state_path.read_text(encoding="utf-8"))
    host = str(state["host"])
    port = int(state["port"])
    token = str(state["token"])
    if host not in ("127.0.0.1", "localhost"):
        raise ValueError("Refusing to connect to non-loopback IPC host.")

    body = json.dumps({"command": command, "args": args}).encode("utf-8")
    req = urllib.request.Request(
        url=f"http://{host}:{port}/v1/command",
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"IPC error ({exc.code}): {exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise ConnectionError(
            "Could not connect to Cohere Transcriber. Make sure the app is running."
        ) from exc


def send_command(command: str, args: dict[str, Any] | None = None, *, timeout: float = 3.0) -> dict[str, Any]:
    """Send one command to the running app, resolving the state file first."""
    return _send(command, args or {}, _resolve_ipc_state_path(), timeout=timeout)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="transcriber-ctl",
        description="Control a running Cohere Transcriber dictation app from OS scripts or shortcuts.",
    )
    parser.add_argument(
        "--state-file",
        type=Path,
        default=None,
        help="Optional override path to ipc.json",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("toggle", help="Toggle dictation recording ON or OFF")
    sub.add_parser("start", help="Start dictation recording")
    sub.add_parser("stop", help="Stop recording, transcribe, and type")
    sub.add_parser("cancel", help="Cancel active dictation without typing")
    sub.add_parser("overlay", help="Show or hide the floating dictation overlay")
    sub.add_parser("show", help="Bring the floating overlay back without hiding it")
    sub.add_parser("status", help="Print current app state as JSON")
    sub.add_parser("settings", help="Open the Settings window")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    ns = parser.parse_args(argv)
    state_path = ns.state_file or _resolve_ipc_state_path()

    try:
        result = _send(ns.command, {}, state_path)
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
