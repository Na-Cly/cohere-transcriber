"""Cross-platform dark QSS styling for the Settings window and dialogs."""

APP_STYLESHEET = """
QDialog, QWidget#SettingsRoot {
    background-color: #111318;
    color: #E6EAF2;
    font-size: 13px;
}

QTabWidget::pane {
    border: 1px solid #252A36;
    border-radius: 8px;
    background-color: #161922;
    padding: 8px;
}

QTabBar::tab {
    background-color: #161922;
    color: #9BA5B7;
    padding: 8px 16px;
    margin-right: 4px;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    border: 1px solid #252A36;
    border-bottom: none;
}

QTabBar::tab:selected {
    background-color: #202534;
    color: #FFFFFF;
    font-weight: 600;
}

QTabBar::tab:hover:!selected {
    color: #D5DCE8;
}

QGroupBox {
    border: 1px solid #262C3A;
    border-radius: 8px;
    margin-top: 10px;
    padding: 12px 10px 10px 10px;
    font-weight: 600;
    color: #CFD6E3;
}

QGroupBox::title {
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 6px;
}

QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit, QTextEdit {
    background-color: #0E1016;
    color: #EEF2F8;
    border: 1px solid #2D3445;
    border-radius: 6px;
    padding: 5px 8px;
    selection-background-color: #3B82F6;
}

QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QPlainTextEdit:focus {
    border-color: #5B8CFF;
}

QComboBox::drop-down {
    border: none;
    width: 24px;
}

/* The popup is a separate top-level window, so it does not inherit the combo's rules.
   Left unstyled it keeps the platform palette: a light panel with whitish item text. */
QComboBox QAbstractItemView {
    background-color: #161922;
    color: #EEF2F8;
    border: 1px solid #2A3040;
    outline: none;
    selection-background-color: #2E6BFF;
    selection-color: #FFFFFF;
}

/* Unstyled items and selection also fall back to the platform palette, which on a
   light-palette platform means black text on a gray highlight. */
QTableWidget::item {
    color: #EEF2F8;
    padding: 3px;
}

QTableWidget::item:selected {
    background-color: #223152;
    color: #FFFFFF;
}

QPushButton {
    background-color: #222838;
    color: #E6EAF2;
    border: 1px solid #323B50;
    border-radius: 6px;
    padding: 6px 12px;
    font-weight: 500;
}

QPushButton:hover {
    background-color: #2B3347;
    border-color: #46526E;
}

QPushButton:pressed {
    background-color: #1C2130;
}

QPushButton#PrimaryButton {
    background-color: #2E6BFF;
    border-color: #3D77FF;
    color: #FFFFFF;
    font-weight: 600;
}

QPushButton#PrimaryButton:hover {
    background-color: #3B76FF;
}

QPushButton#DangerButton {
    background-color: #3A1E24;
    border-color: #6B2A36;
    color: #FCA5A5;
}

QPushButton#DangerButton:hover {
    background-color: #4D242D;
}

QTableWidget {
    background-color: #0E1016;
    alternate-background-color: #131722;
    color: #EEF2F8;
    gridline-color: #232938;
    border: 1px solid #2A3040;
    border-radius: 6px;
}

QHeaderView::section {
    background-color: #1B202C;
    color: #B4BED0;
    padding: 6px;
    border: none;
    border-right: 1px solid #262C3A;
    border-bottom: 1px solid #262C3A;
    font-weight: 600;
}

QProgressBar {
    background-color: #0E1016;
    border: 1px solid #2A3040;
    border-radius: 5px;
    height: 12px;
    text-align: center;
}

QProgressBar::chunk {
    background-color: #22C55E;
    border-radius: 4px;
}

QLabel#MutedLabel {
    color: #8C96AA;
    font-size: 12px;
}

QLabel#CodeBlock {
    background-color: #0B0D12;
    border: 1px solid #262D3D;
    border-radius: 6px;
    padding: 8px 10px;
    font-family: Menlo, Monaco, Consolas, monospace;
    font-size: 12px;
    color: #93C5FD;
}
"""
