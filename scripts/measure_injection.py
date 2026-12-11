"""Measure how long text injection takes, so the numbers are not guesses.

Two modes:

    python scripts/measure_injection.py --live
        Opens a window, gives it focus, injects a test string, and reports how long the
        characters took to arrive. The first character and the last character are timed
        separately. This needs a desktop session.

    python scripts/measure_injection.py
        No window. Reports the time the injection call itself blocks this process, which is
        the part the old fixed sleeps inflated. It cannot see what a target app receives.

Options:

    --method auto|paste|keystrokes   force one injection path
    --chars N                        length of the test string, default 300
"""

from __future__ import annotations

import argparse
import sys
import time

from transcriber.injector import TextInjector, windows_input_events

SAMPLE = (
    "The quick brown fox jumps over the lazy dog. "
    "Ünïcödé survives the trip, and so does 日本語. "
    "Numbers 12345 and symbols (a+b=c) stay intact."
)


def build_text(length: int) -> str:
    text = ""
    while len(text) < length:
        text += SAMPLE + " "
    return text[:length]


def dry_run(method: str, text: str) -> int:
    injector = TextInjector(method=method)
    chosen = injector._choose_method(text)

    # Pure Python work: build the event list that the Windows path posts in one call.
    started = time.perf_counter()
    events = windows_input_events(text)
    build_ms = (time.perf_counter() - started) * 1000.0

    print()
    print("Cohere Transcriber - injection timing (call only)")
    print("-" * 62)
    print(f"chars        : {len(text)}")
    print(f"method       : {chosen}")
    print(f"os events    : {len(events) * 2} (press and release pairs)")
    print(f"build events : {build_ms:.3f} ms of Python")
    print()
    print("This mode measures the time this process spends inside inject(). It cannot")
    print("see the target app. Use --live for end to end numbers.")
    print()

    # The call is measured against whatever window has focus, which may be none.
    started = time.perf_counter()
    try:
        injector.inject(text)
    except Exception as error:
        elapsed = (time.perf_counter() - started) * 1000.0
        print(f"inject() raised {type(error).__name__} after {elapsed:.2f} ms")
        print(f"  {error}")
        print()
        print("This is expected without a desktop session. Run with --live on the target")
        print("machine to measure arrival, or install the missing system package named above.")
        return 1
    elapsed = (time.perf_counter() - started) * 1000.0

    stats = injector.last_stats
    print(f"inject() call: {elapsed:.2f} ms")
    print(f"chars/second : {len(text) / max(elapsed / 1000.0, 1e-6):,.0f}")
    return 0


def live_run(method: str, text: str) -> int:
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "xcb")

    from PySide6.QtCore import QTimer, Qt
    from PySide6.QtWidgets import QApplication, QLabel, QPlainTextEdit, QVBoxLayout, QWidget

    app = QApplication(sys.argv[:1])
    window = QWidget()
    window.setWindowTitle("Injection timing target")
    window.resize(720, 280)
    layout = QVBoxLayout(window)

    hint = QLabel("Do not touch the keyboard. The test types into the box below.")
    layout.addWidget(hint)

    edit = QPlainTextEdit()
    edit.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    layout.addWidget(edit, stretch=1)

    result = QLabel("measuring...")
    result.setStyleSheet("font-family: monospace;")
    layout.addWidget(result)

    injector = TextInjector(method=method)
    measured: dict[str, float] = {}

    def on_changed() -> None:
        now = time.perf_counter()
        measured.setdefault("first", now)
        measured["last"] = now

    edit.textChanged.connect(on_changed)

    def fire() -> None:
        measured.clear()
        measured["call_start"] = time.perf_counter()
        try:
            injector.inject(text)
        except Exception as error:
            result.setText(f"inject() raised {type(error).__name__}: {error}")
            return
        measured["call_end"] = time.perf_counter()

    def report() -> None:
        received = edit.toPlainText()
        intact = received == text
        if "first" not in measured or "call_end" not in measured:
            result.setText("No characters arrived. Check the permission for this terminal.")
            print(result.text())
            QTimer.singleShot(400, app.quit)
            return

        first_ms = (measured["first"] - measured["call_end"]) * 1000.0
        last_ms = (measured["last"] - measured["call_end"]) * 1000.0
        call_ms = (measured["call_end"] - measured["call_start"]) * 1000.0
        summary = (
            f"chars        : {len(text)}\n"
            f"method       : {injector.last_stats['method']}\n"
            f"inject() call: {call_ms:.2f} ms\n"
            f"first char   : {first_ms:+.2f} ms after the call returned\n"
            f"last char    : {last_ms:+.2f} ms after the call returned\n"
            f"text intact  : {'yes' if intact else 'NO'}\n"
            f"received     : {len(received)} chars"
        )
        result.setText(summary)
        print()
        print("Cohere Transcriber - injection timing (end to end)")
        print("-" * 62)
        print(summary)
        QTimer.singleShot(1200, app.quit)

    window.show()
    window.raise_()
    window.activateWindow()
    edit.setFocus()

    QTimer.singleShot(700, fire)
    QTimer.singleShot(2600, report)
    app.exec()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Measure text injection latency.")
    parser.add_argument("--live", action="store_true", help="open a window and measure arrival")
    parser.add_argument("--method", default="auto", choices=["auto", "paste", "keystrokes"])
    parser.add_argument("--chars", type=int, default=300, help="length of the test string")
    args = parser.parse_args()

    text = build_text(max(args.chars, 1))
    if args.live:
        return live_run(args.method, text)
    return dry_run(args.method, text)


if __name__ == "__main__":
    raise SystemExit(main())
