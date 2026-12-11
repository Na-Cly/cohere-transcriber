"""Non-focus-stealing floating dictation & text-replacement overlay."""

from __future__ import annotations

import math
from collections import deque

from PySide6.QtCore import QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QMouseEvent, QPainter, QPaintEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..hotkeys import format_shortcut_display
from ..session import SessionState, TranscriptPreview


class AudioWaveformWidget(QWidget):
    """Compact audio bar meter driven by microphone RMS levels."""

    def __init__(self, bars: int = 16, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._bars = bars
        self._history: deque[float] = deque([0.05] * bars, maxlen=bars)
        self._active = False
        self._accent = QColor("#22C55E")
        self.setFixedSize(96, 22)

    def set_active(self, active: bool, accent_hex: str = "#22C55E") -> None:
        self._active = active
        self._accent = QColor(accent_hex)
        if not active:
            self._history = deque([0.06] * self._bars, maxlen=self._bars)
        self.update()

    def push_level(self, rms: float) -> None:
        scaled = min(1.0, max(0.08, math.sqrt(max(0.0, rms) * 14.0)))
        self._history.append(scaled)
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        w = self.width()
        h = self.height()
        gap = 3
        bar_w = max(2.0, (w - gap * (self._bars - 1)) / self._bars)
        color = self._accent if self._active else QColor("#3D4659")

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        for idx, amp in enumerate(self._history):
            bar_h = max(3.0, amp * (h - 2))
            x = idx * (bar_w + gap)
            y = (h - bar_h) / 2.0
            painter.drawRoundedRect(x, y, bar_w, bar_h, 1.5, 1.5)


class DictationOverlay(QWidget):
    """Floating always-on-top HUD showing recording status, audio waveform, and
    transcribed text + applied overrides without stealing keyboard focus."""

    toggle_requested = Signal()
    cancel_requested = Signal()
    settings_requested = Signal()
    hide_requested = Signal()
    position_changed = Signal(int, int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._drag_offset: QPoint | None = None
        self._state = SessionState.IDLE
        self._elapsed_seconds = 0
        self._toggle_shortcut_hint = ""
        self._cancel_shortcut_hint = ""
        self._overlay_shortcut_hint = ""

        flags = (
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        self.setMinimumWidth(400)
        self.setMaximumWidth(560)

        self._elapsed_timer = QTimer(self)
        self._elapsed_timer.setInterval(1000)
        self._elapsed_timer.timeout.connect(self._on_tick)

        # Clears the finished transcript after a delay. 0 means "keep it".
        self._text_timeout_ms = 0
        self._text_timer = QTimer(self)
        self._text_timer.setSingleShot(True)
        self._text_timer.timeout.connect(self.clear_transcript_text)

        self._build_ui()
        self.set_state(SessionState.IDLE, "Ready")

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 6, 6, 6)

        self._card = QFrame(self)
        self._card.setObjectName("OverlayCard")
        self._card.setStyleSheet(
            """
            QFrame#OverlayCard {
                background-color: rgba(17, 20, 28, 240);
                border: 1px solid rgba(92, 108, 140, 120);
                border-radius: 14px;
            }
            QLabel {
                color: #EEF2F8;
                background: transparent;
            }
            QPushButton {
                background-color: rgba(45, 54, 74, 180);
                color: #DCE3F0;
                border: 1px solid rgba(95, 112, 148, 110);
                border-radius: 7px;
                padding: 3px 9px;
                font-size: 11px;
                font-weight: 600;
            }
            QPushButton:hover {
                background-color: rgba(65, 78, 105, 220);
            }
            """
        )
        card_layout = QVBoxLayout(self._card)
        card_layout.setContentsMargins(14, 10, 14, 10)
        card_layout.setSpacing(6)

        header = QHBoxLayout()
        header.setSpacing(8)

        self._dot = QLabel("●")
        self._dot.setFixedWidth(14)
        self._dot.setStyleSheet("color: #64748B; font-size: 13px;")
        header.addWidget(self._dot)

        self._status_label = QLabel("Ready")
        self._status_label.setStyleSheet("font-size: 12px; font-weight: 600; color: #E2E8F0;")
        header.addWidget(self._status_label, stretch=1)

        self._waveform = AudioWaveformWidget(bars=16, parent=self._card)
        header.addWidget(self._waveform)

        self._toggle_btn = QPushButton("Start")
        self._toggle_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._toggle_btn.setToolTip("Start / stop dictation")
        self._toggle_btn.clicked.connect(self.toggle_requested.emit)
        header.addWidget(self._toggle_btn)

        self._cancel_btn = QPushButton("✕")
        self._cancel_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._cancel_btn.setToolTip("Cancel current dictation without typing")
        self._cancel_btn.setFixedWidth(26)
        self._cancel_btn.clicked.connect(self.cancel_requested.emit)
        self._cancel_btn.setVisible(False)
        header.addWidget(self._cancel_btn)

        self._settings_btn = QPushButton("⚙")
        self._settings_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._settings_btn.setToolTip("Open Settings")
        self._settings_btn.setFixedWidth(28)
        self._settings_btn.clicked.connect(self.settings_requested.emit)
        header.addWidget(self._settings_btn)

        self._hide_btn = QPushButton("–")
        self._hide_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._hide_btn.setToolTip("Hide overlay to menu bar / tray")
        self._hide_btn.setFixedWidth(26)
        self._hide_btn.clicked.connect(self.hide_requested.emit)
        header.addWidget(self._hide_btn)

        card_layout.addLayout(header)

        # Transcript preview
        self._preview_label = QLabel("")
        self._preview_label.setWordWrap(True)
        self._preview_label.setTextFormat(Qt.TextFormat.RichText)
        self._preview_label.setStyleSheet("font-size: 14px; padding-top: 2px;")
        self._preview_label.setVisible(False)
        card_layout.addWidget(self._preview_label)

        # Override badge showing manual replacements applied
        self._override_label = QLabel("")
        self._override_label.setWordWrap(True)
        self._override_label.setStyleSheet(
            "font-size: 11px; color: #93C5FD; background-color: rgba(37, 99, 235, 38); "
            "border: 1px solid rgba(59, 130, 246, 80); border-radius: 6px; padding: 3px 7px;"
        )
        self._override_label.setVisible(False)
        card_layout.addWidget(self._override_label)

        # Badge showing the optional AI cleanup pass ran on this transcript
        self._ai_label = QLabel("AI cleanup applied")
        self._ai_label.setWordWrap(True)
        self._ai_label.setStyleSheet(
            "font-size: 11px; color: #A7F3D0; background-color: rgba(16, 185, 129, 38); "
            "border: 1px solid rgba(16, 185, 129, 80); border-radius: 6px; padding: 3px 7px;"
        )
        self._ai_label.setVisible(False)
        card_layout.addWidget(self._ai_label)

        outer.addWidget(self._card)

    def position_on_screen(self, saved_x: int | None, saved_y: int | None) -> None:
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        geo = screen.availableGeometry()
        self.adjustSize()
        if saved_x is not None and saved_y is not None:
            x = max(geo.left(), min(saved_x, geo.right() - self.width()))
            y = max(geo.top(), min(saved_y, geo.bottom() - self.height()))
            self.move(x, y)
            return
        x = geo.left() + (geo.width() - self.width()) // 2
        y = geo.bottom() - self.height() - 56
        self.move(x, y)

    def set_shortcuts(
        self,
        *,
        enabled: bool,
        toggle: str,
        cancel: str,
        overlay: str = "",
    ) -> None:
        if enabled:
            self._toggle_shortcut_hint = format_shortcut_display(toggle)
            self._cancel_shortcut_hint = format_shortcut_display(cancel)
            self._overlay_shortcut_hint = format_shortcut_display(overlay)
        else:
            self._toggle_shortcut_hint = ""
            self._cancel_shortcut_hint = ""
            self._overlay_shortcut_hint = ""

        toggle_tip = f"Start / stop dictation ({self._toggle_shortcut_hint})" if self._toggle_shortcut_hint else "Start / stop dictation"
        cancel_tip = f"Cancel dictation without typing ({self._cancel_shortcut_hint})" if self._cancel_shortcut_hint else "Cancel dictation without typing"
        hide_tip = f"Hide overlay to status icon ({self._overlay_shortcut_hint})" if self._overlay_shortcut_hint else "Hide overlay to status icon"
        self._toggle_btn.setToolTip(toggle_tip)
        self._cancel_btn.setToolTip(cancel_tip)
        self._hide_btn.setToolTip(hide_tip)
        self._refresh_toggle_button_label()

    def _refresh_toggle_button_label(self) -> None:
        hint = f" ({self._toggle_shortcut_hint})" if self._toggle_shortcut_hint else ""
        if self._state == SessionState.LISTENING:
            self._toggle_btn.setText(f"Stop{hint}")
        elif self._state == SessionState.LOADING_MODEL:
            self._toggle_btn.setText("Loading...")
        elif self._state == SessionState.TRANSCRIBING:
            self._toggle_btn.setText("Working...")
        else:
            self._toggle_btn.setText(f"Start{hint}")

    def set_state(self, state: SessionState, detail: str = "") -> None:
        self._state = state
        if state == SessionState.LISTENING:
            self._elapsed_seconds = 0
            self._elapsed_timer.start()
            self._dot.setStyleSheet("color: #22C55E; font-size: 13px;")
            self._status_label.setText("Listening • 0:00")
            self._waveform.set_active(True, "#22C55E")
            self._cancel_btn.setVisible(True)
            self._preview_label.setText(
                '<span style="color:#7C8AA5;">Speak now — stop to transcribe & type</span>'
            )
            self._preview_label.setVisible(True)
            self._override_label.setVisible(False)
        elif state == SessionState.LOADING_MODEL:
            self._elapsed_timer.stop()
            self._dot.setStyleSheet("color: #F59E0B; font-size: 13px;")
            self._status_label.setText(detail or "Loading model...")
            self._waveform.set_active(False)
            self._cancel_btn.setVisible(False)
        elif state == SessionState.TRANSCRIBING:
            self._elapsed_timer.stop()
            self._dot.setStyleSheet("color: #38BDF8; font-size: 13px;")
            self._status_label.setText(detail or "Transcribing...")
            self._waveform.set_active(False)
            self._cancel_btn.setVisible(False)
        elif state == SessionState.ERROR:
            self._elapsed_timer.stop()
            self._dot.setStyleSheet("color: #EF4444; font-size: 13px;")
            self._status_label.setText("Error")
            self._waveform.set_active(False)
            self._cancel_btn.setVisible(False)
            if detail:
                escaped = _escape_html(detail)
                self._preview_label.setText(f'<span style="color:#FCA5A5;">{escaped}</span>')
                self._preview_label.setVisible(True)
        else:
            self._elapsed_timer.stop()
            self._dot.setStyleSheet("color: #64748B; font-size: 13px;")
            self._status_label.setText(detail or "Ready")
            self._waveform.set_active(False)
            self._cancel_btn.setVisible(False)
        self._refresh_toggle_button_label()
        self.adjustSize()

    def push_audio_level(self, rms: float) -> None:
        self._waveform.push_level(rms)

    def update_preview(self, preview: TranscriptPreview) -> None:
        if preview.text:
            escaped = _escape_html(preview.text)
            self._preview_label.setText(f'<span style="color:#F8FAFC; font-weight:500;">{escaped}</span>')
            self._preview_label.setVisible(True)

        if preview.applied_overrides:
            summary_items = []
            for ov in preview.applied_overrides[:3]:
                rep = ov.replacement.replace("\n", "↵")
                summary_items.append(f'"{ov.matched_text}" → "{rep}"')
            extra = (
                f" (+{len(preview.applied_overrides) - 3} more)"
                if len(preview.applied_overrides) > 3
                else ""
            )
            self._override_label.setText(f"Overrides applied: {', '.join(summary_items)}{extra}")
            self._override_label.setVisible(True)
        else:
            self._override_label.setVisible(False)
        self._ai_label.setVisible(bool(getattr(preview, "ai_cleaned", False)))
        self.adjustSize()

        if preview.text and self._text_timeout_ms > 0:
            self._text_timer.start(self._text_timeout_ms)

    def set_text_timeout(self, seconds: float) -> None:
        """Clear the transcript after this many seconds. 0 keeps it until the next one."""
        self._text_timeout_ms = max(0, int(round(float(seconds) * 1000)))
        if self._text_timeout_ms == 0:
            self._text_timer.stop()
            return
        # A transcript already on screen gets the full new delay, not a cut one.
        if not self._preview_label.isHidden():
            self._text_timer.start(self._text_timeout_ms)

    def clear_transcript_text(self) -> None:
        """Drop the transcript and its badges, and return the status to Ready."""
        self._text_timer.stop()
        self._preview_label.clear()
        self._preview_label.setVisible(False)
        self._override_label.clear()
        self._override_label.setVisible(False)
        self._ai_label.setVisible(False)
        if self._state is SessionState.IDLE:
            # "Done" only describes the transcript that was just removed.
            self.set_state(SessionState.IDLE, "Ready")
        else:
            self.adjustSize()

    def _on_tick(self) -> None:
        self._elapsed_seconds += 1
        mins, secs = divmod(self._elapsed_seconds, 60)
        if self._state == SessionState.LISTENING:
            self._status_label.setText(f"Listening • {mins}:{secs:02d}")

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._drag_offset is not None:
            self._drag_offset = None
            pos = self.pos()
            self.position_changed.emit(pos.x(), pos.y())
            event.accept()


def _escape_html(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace("\n", "<br/>")
    )
