"""Colours and sizes of the interface, kept in one place (docs/design/ui-redesign)."""

BACKGROUND = "#0c1318"
PANEL = "#121b22"
BUTTON = "#1c2831"
BORDER = "#34444f"
TEXT = "#eef5f3"
MUTED = "#a9bac5"
ACCENT = "#71d8c0"
ACCENT_TEXT = "#0c1a1c"
UNFILLED = "#ff9a52"
FIELD = "#0c1318"
VIDEO = "#000000"
FOCUS = "#ffb27a"
DANGER = "#ff8585"

BUTTON_HEIGHT = 44
RADIUS = 8

STYLE = f"""
QMainWindow, QDialog {{ background: {BACKGROUND}; color: {TEXT}; }}
QWidget {{ font-family: 'Segoe UI', 'Noto Sans', sans-serif; font-size: 14px; color: {TEXT}; }}
QLabel#muted, QLabel#file {{ color: {MUTED}; }}
QLabel#title {{ font-size: 17px; font-weight: 700; }}
QLabel#messageTitle {{ font-size: 22px; font-weight: 600; }}
QLabel#messageDetail {{ color: {MUTED}; font-size: 14px; }}
QLabel#unfilled {{ color: {UNFILLED}; }}
QFrame#screen {{ background: {VIDEO}; border: none; border-radius: 0; }}
QFrame#video {{ background: {VIDEO}; border: none; }}
QFrame#panel, QWidget#panel {{ background: {PANEL}; }}
QPushButton, QToolButton {{ background: {BUTTON}; border: 1px solid {BORDER}; border-radius: {RADIUS}px;
    padding: 0 14px; min-height: {BUTTON_HEIGHT - 2}px; color: {TEXT}; }}
QPushButton:hover, QToolButton:hover {{ background: #26353f; }}
QPushButton:focus, QToolButton:focus {{ border: 2px solid {FOCUS}; }}
QPushButton:disabled, QToolButton:disabled {{ color: #5f6f7a; background: #152027; border-color: #24313a; }}
QPushButton:checked, QToolButton:checked {{ background: {ACCENT}; color: {ACCENT_TEXT}; border-color: {ACCENT}; }}
QPushButton#primary {{ background: {ACCENT}; color: {ACCENT_TEXT}; border: 1px solid {ACCENT}; font-weight: 600; }}
QPushButton#primary:hover {{ background: #8fe3cf; }}
QPushButton#primary:disabled {{ background: #2a4a45; color: #6f8a85; border-color: #2a4a45; }}
QPushButton#play, QToolButton#play {{ background: {TEXT}; color: {ACCENT_TEXT}; border-color: {TEXT}; font-weight: 600; }}
QPushButton#play:disabled, QToolButton#play:disabled {{ background: {BUTTON}; color: #5f6f7a; }}
QToolButton#primary {{ background: {ACCENT}; color: {ACCENT_TEXT}; border-color: {ACCENT}; font-weight: 600; }}
QToolButton#primary:disabled {{ background: #2a4a46; color: #6f8f88; border-color: #2a4a46; }}
QToolButton[transport="true"] {{ padding: 0; }}

QPushButton::menu-indicator, QToolButton::menu-indicator {{ image: none; width: 0; }}
QSlider::groove:horizontal {{ height: 6px; background: #3a4a55; border-radius: 3px; }}
QSlider::sub-page:horizontal {{ background: {ACCENT}; border-radius: 3px; }}
QSlider::handle:horizontal {{ background: {ACCENT}; border: none; width: 16px; margin: -5px 0; border-radius: 8px; }}
QComboBox, QKeySequenceEdit, QDoubleSpinBox, QSpinBox {{ background: {BUTTON}; color: {TEXT}; border: 1px solid {BORDER};
    padding: 6px 8px; border-radius: {RADIUS}px; min-height: 28px; }}
QComboBox QAbstractItemView {{ background: {BUTTON}; color: {TEXT}; }}
QLineEdit, QPlainTextEdit, QTextEdit, QTableWidget {{ background: {FIELD}; color: {TEXT}; border: 1px solid {BORDER};
    border-radius: {RADIUS}px; padding: 6px 10px; selection-background-color: #2f6a5e; }}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus {{ border: 1px solid {ACCENT}; }}
QCheckBox::indicator, QRadioButton::indicator {{ width: 18px; height: 18px; }}
QCheckBox::indicator {{ border: 1px solid {BORDER}; border-radius: 3px; background: {TEXT}; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; }}
QRadioButton::indicator {{ border: 2px solid {BORDER}; border-radius: 10px; background: {TEXT}; }}
QRadioButton::indicator:checked {{ background: {ACCENT}; border: 3px solid {TEXT}; }}
QWidget#shortcutContents, QWidget#shortcutViewport {{ background: {BACKGROUND}; }}
QScrollArea {{ background: transparent; border: none; }}
QScrollArea#shortcutScroll {{ background: {BACKGROUND}; border: 1px solid {BORDER}; }}
QHeaderView::section {{ background: {BUTTON}; color: {TEXT}; padding: 6px; border: none; }}
QProgressBar {{ background: {BUTTON}; border: 1px solid {BORDER}; border-radius: 3px; max-height: 10px; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 2px; }}
QMenuBar {{ background: {BACKGROUND}; color: {TEXT}; }}
QMenuBar::item {{ padding: 6px 14px; }}
QMenuBar::item:selected {{ background: {BUTTON}; }}
QMenu {{ background: {BUTTON}; color: {TEXT}; padding: 6px; border: 1px solid {BORDER}; }}
QMenu::item {{ padding: 6px 18px; }}
QMenu::item:selected {{ background: #2b3b46; }}
QMenu::item:disabled {{ color: #5f6f7a; }}
QListWidget {{ background: {PANEL}; border: 1px solid {BORDER}; }}
QListWidget::item {{ padding: 6px; }}
QListWidget::item:selected {{ background: #23404a; }}
QTreeWidget {{ background: {PANEL}; border: 1px solid {BORDER}; }}
QTreeWidget::item {{ padding: 4px; }}
QTreeWidget::item:selected {{ background: #23404a; }}
QStatusBar {{ background: {BACKGROUND}; color: {MUTED}; }}
QToolTip {{ background: {BUTTON}; color: {TEXT}; border: 1px solid {BORDER}; }}
QWidget[tourTarget="true"], QPushButton#primary[tourTarget="true"] {{ border: 2px solid {ACCENT}; border-radius: 5px; }}
"""
