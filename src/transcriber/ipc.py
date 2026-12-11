"""Authenticated loopback IPC server for OS-level shortcut triggers.

By exposing a tiny localhost JSON-over-HTTP endpoint authenticated via a
per-session bearer token (stored in a 0600 runtime file), ANY operating system
shortcut manager (macOS Shortcuts/Raycast/skhd, Windows PowerToys/AutoHotkey,
Linux GNOME/KDE/Hyprland/i3/Sway) can toggle dictation without binding global
hotkeys inside the application.
"""

from __future__ import annotations

import hmac
import json
import logging
import os
import secrets
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

from .config import _atomic_write_json, get_ipc_state_path

logger = logging.getLogger(__name__)

ALLOWED_COMMANDS = frozenset({"toggle", "start", "stop", "cancel", "overlay", "show", "status", "settings", "ping"})
MAX_BODY_BYTES = 4096


class LocalIPCServer:
    """Loopback-only authenticated control server."""

    def __init__(
        self,
        handler: Callable[[str, dict[str, Any]], dict[str, Any]],
        port: int = 0,
        state_path: Path | None = None,
    ) -> None:
        self._command_handler = handler
        self._requested_port = port
        self._state_path = state_path or get_ipc_state_path()
        self._token = secrets.token_urlsafe(32)
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def host(self) -> str:
        return "127.0.0.1"

    @property
    def port(self) -> int:
        if self._server is None:
            return 0
        return int(self._server.server_address[1])

    @property
    def state_path(self) -> Path:
        return self._state_path

    def start(self) -> None:
        if self._server is not None:
            return

        token = self._token
        command_handler = self._command_handler

        class _RequestHandler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                logger.debug("IPC: " + format, *args)

            def _send_json(self, status: HTTPStatus, payload: dict[str, Any]) -> None:
                body = json.dumps(payload).encode("utf-8")
                self.send_response(int(status))
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self) -> None:  # noqa: N802
                if self.path != "/v1/command":
                    self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "not_found"})
                    return

                auth = self.headers.get("Authorization", "")
                expected = f"Bearer {token}"
                if not hmac.compare_digest(auth, expected):
                    self._send_json(HTTPStatus.UNAUTHORIZED, {"ok": False, "error": "unauthorized"})
                    return

                content_type = self.headers.get("Content-Type", "").split(";")[0].strip().lower()
                if content_type != "application/json":
                    self._send_json(
                        HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
                        {"ok": False, "error": "unsupported_content_type"},
                    )
                    return

                try:
                    content_length = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "invalid_content_length"})
                    return

                if content_length <= 0 or content_length > MAX_BODY_BYTES:
                    self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"ok": False, "error": "invalid_body_size"})
                    return

                try:
                    raw = self.rfile.read(content_length)
                    payload = json.loads(raw.decode("utf-8"))
                except Exception:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "invalid_json"})
                    return

                if not isinstance(payload, dict):
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "invalid_payload"})
                    return

                command = payload.get("command")
                if not isinstance(command, str) or command not in ALLOWED_COMMANDS:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "unknown_command"})
                    return

                args = payload.get("args")
                if args is None:
                    args = {}
                if not isinstance(args, dict):
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "invalid_args"})
                    return

                try:
                    result = command_handler(command, args)
                    response = {"ok": True, **(result if isinstance(result, dict) else {})}
                    self._send_json(HTTPStatus.OK, response)
                except Exception:
                    logger.exception("Error handling IPC command '%s'", command)
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": "internal_error"})

        self._server = ThreadingHTTPServer((self.host, self._requested_port), _RequestHandler)
        self._server.daemon_threads = True
        self._write_state_file()

        self._thread = threading.Thread(target=self._server.serve_forever, name="transcriber-ipc", daemon=True)
        self._thread.start()
        logger.info("Local IPC control server listening on %s:%s", self.host, self.port)

    def _write_state_file(self) -> None:
        state = {
            "host": self.host,
            "port": self.port,
            "pid": os.getpid(),
            "token": self._token,
        }
        _atomic_write_json(self._state_path, state, mode=0o600)

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        try:
            if self._state_path.exists():
                self._state_path.unlink()
        except OSError:
            pass


def send_ipc_command(
    command: str,
    args: dict[str, Any] | None = None,
    state_path: Path | None = None,
    timeout: float = 3.0,
) -> dict[str, Any]:
    """Send a control command to the running transcriber application."""
    import urllib.error
    import urllib.request

    if command not in ALLOWED_COMMANDS:
        raise ValueError(f"Unsupported command: {command}")

    path = state_path or get_ipc_state_path()
    if not path.exists():
        raise ConnectionError(
            "Cohere Transcriber does not appear to be running (IPC state file not found). "
            "Start the app with 'transcriber' first."
        )

    try:
        state = json.loads(path.read_text(encoding="utf-8"))
        host = str(state["host"])
        port = int(state["port"])
        token = str(state["token"])
    except Exception as exc:
        raise ConnectionError("Invalid IPC state file. Restart the transcriber app.") from exc

    # Enforce strict loopback-only target
    if host not in ("127.0.0.1", "localhost"):
        raise ValueError("Refusing to connect to non-loopback IPC host.")

    body = json.dumps({"command": command, "args": args or {}}).encode("utf-8")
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
        try:
            err_body = json.loads(exc.read().decode("utf-8"))
            err_msg = err_body.get("error", str(exc))
        except Exception:
            err_msg = str(exc)
        raise RuntimeError(f"IPC command failed ({exc.code}): {err_msg}") from exc
    except urllib.error.URLError as exc:
        raise ConnectionError(
            "Could not connect to Cohere Transcriber. Is the app running?"
        ) from exc
