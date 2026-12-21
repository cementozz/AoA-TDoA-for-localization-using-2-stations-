"""Dark theme for the desktop GUI (same colours as the phone page)."""

from __future__ import annotations

from pyqtgraph.Qt import QtGui, QtWidgets

BG = "#0f1419"
CARD = "#182029"
CARD2 = "#1f2933"
LINE = "#2b3742"
FG = "#e6edf3"
MUTED = "#8b9bab"
ACCENT = "#3fa7ff"
GOOD = "#2ecc71"
FAIR = "#f0ad2c"
BAD = "#ff5a5a"

PLOT_BG = "#131a21"
PLOT_FG = "#a9b6c2"
COL_A = (63, 167, 255)      # ANT 1 / Tuner A
COL_B = (240, 140, 42)      # ANT 2 / Tuner B

STYLESHEET = f"""
QWidget {{ background: {BG}; color: {FG}; font-family: "Segoe UI", sans-serif; font-size: 10pt; }}
QToolTip {{ background: {CARD2}; color: {FG}; border: 1px solid {LINE}; padding: 4px; }}
QScrollArea, QScrollArea > QWidget > QWidget {{ background: {BG}; border: none; }}
QGroupBox {{ background: {CARD}; border: 1px solid {LINE}; border-radius: 12px;
             margin-top: 18px; padding: 12px 10px 10px 10px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 12px; top: 2px; padding: 0 4px;
                    color: {MUTED}; font-size: 8.5pt; font-weight: 600; letter-spacing: 1px; }}
QGroupBox QWidget {{ background: transparent; }}
QLabel {{ background: transparent; }}
QLabel#muted {{ color: {MUTED}; }}
QFrame#card {{ background: {CARD}; border: 1px solid {LINE}; border-radius: 14px; }}
QFrame#card QWidget {{ background: transparent; }}
QPushButton {{ background: {CARD2}; border: 1px solid {LINE}; border-radius: 9px; padding: 7px 12px;
               font-weight: 600; }}
QPushButton:hover {{ border-color: {ACCENT}; }}
QPushButton:pressed {{ background: {LINE}; }}
QPushButton:disabled {{ color: #55636f; border-color: {CARD2}; }}
QPushButton#runBtn {{ font-size: 12pt; border: none; border-radius: 11px; padding: 10px; }}
QPushButton#runBtn[running="false"] {{ background: {GOOD}; color: #062b14; }}
QPushButton#runBtn[running="true"]  {{ background: {BAD}; color: white; }}
QPushButton#calBtn {{ background: {ACCENT}; color: #04223d; border: none; font-size: 11pt; padding: 9px; }}
QPushButton#calBtn:disabled {{ background: {CARD2}; color: #55636f; }}
QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit, QLineEdit {{
    background: {CARD2}; border: 1px solid {LINE}; border-radius: 7px; padding: 4px 6px;
    selection-background-color: {ACCENT}; }}
QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{ border-color: {ACCENT}; }}
QComboBox QAbstractItemView {{ background: {CARD2}; border: 1px solid {LINE}; selection-background-color: {LINE}; }}
QPlainTextEdit {{ font-family: Consolas, monospace; font-size: 8.5pt; color: {MUTED}; }}
QProgressBar {{ background: {CARD2}; border: none; border-radius: 5px; height: 10px; text-align: center;
                color: transparent; max-height: 10px; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 5px; }}
QCheckBox::indicator {{ width: 16px; height: 16px; }}
QSlider::groove:horizontal {{ height: 6px; background: {CARD2}; border-radius: 3px; }}
QSlider::handle:horizontal {{ background: {ACCENT}; width: 18px; margin: -6px 0; border-radius: 9px; }}
QSplitter::handle {{ background: {BG}; width: 6px; }}
QScrollBar:vertical {{ background: {BG}; width: 10px; }}
QScrollBar::handle:vertical {{ background: {LINE}; border-radius: 5px; min-height: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
"""


def apply(app: QtWidgets.QApplication):
    app.setStyle("Fusion")
    pal = QtGui.QPalette()
    c = QtGui.QColor
    pal.setColor(QtGui.QPalette.Window, c(BG))
    pal.setColor(QtGui.QPalette.WindowText, c(FG))
    pal.setColor(QtGui.QPalette.Base, c(CARD))
    pal.setColor(QtGui.QPalette.AlternateBase, c(CARD2))
    pal.setColor(QtGui.QPalette.Text, c(FG))
    pal.setColor(QtGui.QPalette.Button, c(CARD2))
    pal.setColor(QtGui.QPalette.ButtonText, c(FG))
    pal.setColor(QtGui.QPalette.Highlight, c(ACCENT))
    pal.setColor(QtGui.QPalette.HighlightedText, c("#04223d"))
    pal.setColor(QtGui.QPalette.ToolTipBase, c(CARD2))
    pal.setColor(QtGui.QPalette.ToolTipText, c(FG))
    pal.setColor(QtGui.QPalette.Disabled, QtGui.QPalette.Text, c("#55636f"))
    pal.setColor(QtGui.QPalette.Disabled, QtGui.QPalette.ButtonText, c("#55636f"))
    app.setPalette(pal)
    app.setStyleSheet(STYLESHEET)
