"""Cross-platform system tray / menu bar status icon & context menu.

Provides an always-visible status indicator even when the floating overlay is
hidden or minimized, with a pulsing recording badge whenever the microphone is
actively listening.
"""

from __future__ import annotations

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from ..hotkeys import format_shortcut_display
from ..session import SessionState


def _render_tray_icon(state: SessionState, *, pulse_on: bool = True) -> QIcon:
    """Draw a high-visibility microphone status icon for macOS/Windows/Linux trays."""
    size = 64
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)

    is_listening = state == SessionState.LISTENING
    color_map = {
        SessionState.IDLE: "#CBD5E1",
        SessionState.LOADING_MODEL: "#F59E0B",
        SessionState.LISTENING: "#22C55E",
        SessionState.TRANSCRIBING: "#38BDF8",
        SessionState.ERROR: "#EF4444",
    }
    accent = QColor(color_map.get(state, "#CBD5E1"))

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    # Outer dark badge with colored status ring
    painter.setPen(Qt.PenStyle.NoPen)
    bg_color = QColor("#0D1512") if is_listening else QColor("#0B0E14")
    painter.setBrush(bg_color)
    painter.drawEllipse(4, 4, 56, 56)

    ring_color = QColor(accent)
    if is_listening and not pulse_on:
        ring_color.setAlpha(120)
    ring_pen = QPen(ring_color, 6 if is_listening else 4)
    painter.setPen(ring_pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawEllipse(7, 7, 50, 50)

    # Stylized microphone capsule
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(accent)
    painter.drawRoundedRect(24, 15, 16, 22, 8, 8)

    # Mic cradle & stand
    stand_pen = QPen(accent, 4.5)
    stand_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    painter.setPen(stand_pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawArc(18, 22, 28, 20, 180 * 16, 180 * 16)
    painter.drawLine(32, 42, 32, 49)
    painter.drawLine(24, 49, 40, 49)

    # High-contrast active status dot in top-right corner when listening/working
    if is_listening or state in (SessionState.TRANSCRIBING, SessionState.LOADING_MODEL, SessionState.ERROR):
        dot_color = QColor(accent)
        if is_listening and not pulse_on:
            dot_color = dot_color.lighter(135)
            dot_color.setAlpha(155)
        painter.setPen(QPen(QColor("#0B0E14"), 3))
        painter.setBrush(dot_color)
        dot_radius = 10 if (is_listening and pulse_on) else 8
        painter.drawEllipse(52 - dot_radius, 12 - dot_radius, dot_radius * 2, dot_radius * 2)

    painter.end()
    return QIcon(pixmap)


class TrayController(QObject):
    """Manages the cross-platform QSystemTrayIcon with pulsing listening indicator."""

    toggle_requested = Signal()
    toggle_overlay_requested = Signal()
    settings_requested = Signal()
    permissions_requested = Signal()
    quit_requested = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._state = SessionState.IDLE
        self._pulse_on = True
        self._overlay_visible = True
        self._toggle_hint = ""
        self._overlay_hint = ""

        self._pulse_timer = QTimer(self)
        self._pulse_timer.setInterval(550)
        self._pulse_timer.timeout.connect(self._on_pulse_tick)

        self._tray = QSystemTrayIcon(parent)
        self._tray.setIcon(_render_tray_icon(SessionState.IDLE))
        self._tray.setToolTip("Cohere Transcriber — Idle")

        self._menu = QMenu()

        self._status_header = QAction("Status: Ready", self._menu)
        self._status_header.setEnabled(False)
        self._menu.addAction(self._status_header)
        self._menu.addSeparator()

        self._toggle_action = QAction("Start Dictation", self._menu)
        self._toggle_action.triggered.connect(self.toggle_requested.emit)
        self._menu.addAction(self._toggle_action)

        self._menu.addSeparator()

        self._overlay_action = QAction("Hide Overlay", self._menu)
        self._overlay_action.triggered.connect(self.toggle_overlay_requested.emit)
        self._menu.addAction(self._overlay_action)

        self._settings_action = QAction("Settings && Text Overrides...", self._menu)
        self._settings_action.triggered.connect(self.settings_requested.emit)
        self._menu.addAction(self._settings_action)

        self._permissions_action = QAction("Check Permissions...", self._menu)
        self._permissions_action.triggered.connect(self.permissions_requested.emit)
        self._menu.addAction(self._permissions_action)

        self._menu.addSeparator()

        self._quit_action = QAction("Quit", self._menu)
        self._quit_action.triggered.connect(self.quit_requested.emit)
        self._menu.addAction(self._quit_action)

        self._tray.setContextMenu(self._menu)
        self._tray.activated.connect(self._on_activated)

    def show(self) -> None:
        if QSystemTrayIcon.isSystemTrayAvailable():
            self._tray.show()

    def hide(self) -> None:
        self._pulse_timer.stop()
        self._tray.hide()

    def set_shortcuts(self, *, enabled: bool, toggle: str, overlay: str) -> None:
        self._toggle_hint = format_shortcut_display(toggle) if enabled else ""
        self._overlay_hint = format_shortcut_display(overlay) if enabled else ""
        self._refresh_action_labels()

    def set_overlay_visible(self, visible: bool) -> None:
        self._overlay_visible = visible
        self._refresh_action_labels()

    def _refresh_action_labels(self) -> None:
        is_listening = self._state == SessionState.LISTENING
        t_suffix = f" ({self._toggle_hint})" if self._toggle_hint else ""
        self._toggle_action.setText(f"{'Stop' if is_listening else 'Start'} Dictation{t_suffix}")

        o_suffix = f" ({self._overlay_hint})" if self._overlay_hint else ""
        self._overlay_action.setText(f"{'Hide' if self._overlay_visible else 'Show'} Overlay{o_suffix}")

    def set_state(self, state: SessionState, detail: str = "") -> None:
        self._state = state
        is_listening = state == SessionState.LISTENING
        if is_listening:
            self._pulse_on = True
            if not self._pulse_timer.isActive():
                self._pulse_timer.start()
        else:
            self._pulse_timer.stop()
            self._pulse_on = True

        self._tray.setIcon(_render_tray_icon(state, pulse_on=self._pulse_on))
        status_text = detail or state.value.replace("_", " ").title()
        self._status_header.setText(f"Status: {status_text}")
        self._tray.setToolTip(f"Cohere Transcriber — {status_text}")
        self._refresh_action_labels()

    def _on_pulse_tick(self) -> None:
        self._pulse_on = not self._pulse_on
        self._tray.setIcon(_render_tray_icon(self._state, pulse_on=self._pulse_on))

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self.toggle_overlay_requested.emit()
