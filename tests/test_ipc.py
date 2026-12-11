"""Tests for authenticated loopback IPC server and `transcriber-ctl` CLI."""

from __future__ import annotations

import json
import os
import stat
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from transcriber import ctl
from transcriber.ipc import LocalIPCServer, send_ipc_command


def test_ipc_round_trip_and_cli(tmp_path: Path, capsys):
    state_path = tmp_path / "ipc.json"
    received: list[tuple[str, dict]] = []

    def handler(cmd: str, args: dict) -> dict:
        received.append((cmd, args))
        return {"handled": cmd, "args": args}

    server = LocalIPCServer(handler, port=0, state_path=state_path)
    server.start()
    try:
        assert server.port > 0
        assert state_path.exists()
        if os.name != "nt":
            mode = stat.S_IMODE(state_path.stat().st_mode)
            assert mode == 0o600

        res = send_ipc_command("toggle", state_path=state_path)
        assert res["ok"] is True
        assert res["handled"] == "toggle"

        exit_code = ctl.main(["--state-file", str(state_path), "overlay"])
        assert exit_code == 0
        out = json.loads(capsys.readouterr().out)
        assert out["ok"] is True
        assert out["handled"] == "overlay"
        assert len(received) == 2
    finally:
        server.stop()

    assert not state_path.exists()


def test_ipc_rejects_unauthenticated_and_unknown_commands(tmp_path: Path):
    state_path = tmp_path / "ipc.json"
    server = LocalIPCServer(lambda cmd, args: {"cmd": cmd}, port=0, state_path=state_path)
    server.start()
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
        url = f"http://{state['host']}:{state['port']}/v1/command"

        # Wrong token -> 401
        req_bad_auth = urllib.request.Request(
            url,
            data=json.dumps({"command": "toggle"}).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json", "Authorization": "Bearer wrong"},
        )
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            urllib.request.urlopen(req_bad_auth, timeout=2.0)
        assert exc_info.value.code == 401

        # Disallowed command -> 400
        req_bad_cmd = urllib.request.Request(
            url,
            data=json.dumps({"command": "exec_shell"}).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {state['token']}"},
        )
        with pytest.raises(urllib.error.HTTPError) as exc_info2:
            urllib.request.urlopen(req_bad_cmd, timeout=2.0)
        assert exc_info2.value.code == 400
    finally:
        server.stop()
