"""Tests for cross-platform microphone permission checks and safe prompt routing."""

from __future__ import annotations

from transcriber import permissions


def test_check_permissions_returns_valid_report(monkeypatch):
    monkeypatch.setattr(permissions, "_probe_sounddevice_stream", lambda: (True, "ok"))
    monkeypatch.setattr(permissions, "_macos_mic_status", lambda: permissions.PermissionStatus.GRANTED)
    monkeypatch.setattr(
        permissions,
        "_macos_accessibility_status",
        lambda prompt=False: permissions.PermissionStatus.GRANTED,
    )
    monkeypatch.setattr(permissions, "_windows_registry_mic_allowed", lambda: True)

    report = permissions.check_permissions()
    assert report.microphone == permissions.PermissionStatus.GRANTED
    assert report.platform in ("macOS", "Windows", "Linux")


def test_request_microphone_permission_handles_denied(monkeypatch):
    monkeypatch.setattr(permissions, "_probe_sounddevice_stream", lambda: (False, "permission denied"))
    monkeypatch.setattr(
        permissions,
        "_macos_request_mic_permission",
        lambda timeout=30.0: permissions.PermissionStatus.DENIED,
    )
    monkeypatch.setattr(
        permissions,
        "_macos_accessibility_status",
        lambda prompt=False: permissions.PermissionStatus.DENIED,
    )
    monkeypatch.setattr(
        permissions,
        "_windows_mic_status",
        lambda: (permissions.PermissionStatus.DENIED, "denied"),
    )

    report = permissions.request_microphone_permission()
    assert report.microphone == permissions.PermissionStatus.DENIED


def test_macos_request_uses_coreaudio_probe_when_usage_description_missing(monkeypatch):
    probed = []
    statuses = iter([permissions.PermissionStatus.NOT_DETERMINED, permissions.PermissionStatus.GRANTED])

    monkeypatch.setattr(permissions, "_macos_mic_status", lambda: next(statuses))
    monkeypatch.setattr(permissions, "_macos_has_mic_usage_description", lambda: False)
    monkeypatch.setattr(
        permissions,
        "_probe_sounddevice_stream",
        lambda: (probed.append(True) or True, "ok"),
    )

    result = permissions._macos_request_mic_permission()
    assert probed == [True]
    assert result == permissions.PermissionStatus.GRANTED


def test_windows_nonpackaged_deny_overrides_silent_stream(monkeypatch):
    monkeypatch.setattr(permissions, "_windows_registry_mic_allowed", lambda: False)
    monkeypatch.setattr(permissions, "_probe_sounddevice_stream", lambda: (True, "silent stream"))

    status, detail = permissions._windows_mic_status()
    assert status == permissions.PermissionStatus.DENIED
    assert "desktop apps" in detail.lower()
