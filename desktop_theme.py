# SPDX-License-Identifier: GPL-3.0-or-later
"""Colors, typography, and high-DPI icons for the desktop."""
import sys

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPalette, QPen, QPixmap
from PySide6.QtWidgets import QComboBox, QStyle, QStyleOptionComboBox


CANVAS = '#121513'
SURFACE = '#1b201c'
FIELD = '#161a17'
LINE = '#38413a'
TEXT = '#f0f3ed'
MUTED = '#aeb8ad'
ACCENT = '#d4ecaa'

STYLE = f'''
QWidget {{ color: {TEXT}; }}
QMainWindow, QDialog, QWidget#workspace {{ background: {CANVAS}; }}
QFrame#navigation {{ background: {CANVAS}; border-bottom: 1px solid #2b322c; }}
QFrame#switch {{ background: #1b211c; border: 1px solid #313b33; border-radius: 11px; }}
QFrame#composer {{ background: {SURFACE}; border: 1px solid {LINE}; border-radius: 15px; }}
QFrame#drop {{
    background: {FIELD}; border: 1px dashed #4f6051; border-radius: 11px;
}}
QFrame#divider {{ background: #303931; }}
QLabel#hero {{ font-size: 36px; font-weight: 700; }}
QLabel#brand, QLabel#section {{ font-size: 16px; font-weight: 700; }}
QLabel#dropTitle {{ font-size: 17px; font-weight: 600; }}
QLabel#muted, QLabel#status {{ color: {MUTED}; }}
QLabel#status[problem="true"] {{ color: #f0bf91; }}
QLabel#count {{ color: {MUTED}; font-size: 12px; }}

QPushButton {{
    background: #252e27; border: 1px solid #3e4b40; border-radius: 8px;
    padding: 7px 13px; min-height: 21px; font-weight: 600;
}}
QPushButton:hover {{ background: #303c32; border-color: #617763; }}
QPushButton:pressed {{ background: #232e25; }}
QPushButton:focus {{ border-color: #aed18b; }}
QPushButton:disabled {{ color: #929c91; background: #202722; border-color: #313b32; }}
QPushButton[role="quiet"] {{ background: transparent; border-color: transparent; color: {MUTED}; }}
QPushButton[role="quiet"]:hover {{ background: #242d26; color: {TEXT}; }}
QPushButton[role="quiet"]:focus {{ border-color: #aed18b; }}
QPushButton[role="quiet"]:disabled {{ background: transparent; color: #7f897f; }}
QPushButton[role="tab"] {{
    color: {MUTED}; background: transparent; border-color: transparent; padding: 5px 17px;
}}
QPushButton[role="tab"]:hover {{ background: #28332a; color: {TEXT}; }}
QPushButton[role="tab"]:checked {{ background: #35433a; color: #ecf3e8; }}
QPushButton[role="tab"]:focus {{ border-color: #9abc8c; }}
QPushButton[role="primary"] {{
    background: {ACCENT}; border-color: {ACCENT}; color: #202a18;
    padding: 9px 15px; font-weight: 700;
}}
QPushButton[role="primary"]:hover {{ background: #e3f6c5; border-color: #e3f6c5; }}
QPushButton[role="primary"]:pressed {{ background: #b9d292; border-color: #b9d292; }}
QPushButton[role="primary"]:focus {{ border-color: #ffffff; }}
QPushButton[role="primary"]:disabled {{ background: #303d31; border-color: #445443; color: #a0b29b; }}
QPushButton[role="mode"] {{
    background: #202822; color: {MUTED}; border-color: #344137; padding: 4px 13px;
}}
QPushButton[role="mode"]:hover {{ background: #28362a; color: {TEXT}; }}
QPushButton[role="mode"]:checked {{ background: #34483a; border-color: #526c53; color: #edf7e7; }}
QPushButton[role="mode"]:focus {{ border-color: #aed18b; }}
QPushButton[role="mode"]:disabled {{ color: #89998b; }}

QLineEdit, QComboBox, QPlainTextEdit {{
    color: {TEXT}; background: {FIELD}; border: 1px solid #414f44; border-radius: 8px;
    selection-background-color: #3c573e; selection-color: #fcfff7;
}}
QLineEdit {{ padding: 7px 11px; min-height: 21px; }}
QPlainTextEdit#url {{ font-size: 15px; padding: 8px 10px; placeholder-text-color: #a6b1a5; }}
QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus {{ border-color: #afd38f; }}
QLineEdit:disabled, QComboBox:disabled {{ color: #9ca79a; border-color: #334035; background: #1a211b; }}
QComboBox {{ padding: 6px 27px 6px 11px; min-height: 20px; }}
QComboBox:hover {{ border-color: #647a66; }}
QComboBox::drop-down {{ width: 25px; border: 0; subcontrol-origin: padding; }}
QComboBox::down-arrow {{ image: none; }}
QComboBox QAbstractItemView {{
    background: #232b24; color: {TEXT}; border: 1px solid #506453;
    selection-background-color: #3c573e; selection-color: #fcfff7; padding: 3px;
}}
QPlainTextEdit {{ padding: 11px; }}
QCheckBox {{ spacing: 8px; padding: 3px; }}
QCheckBox:disabled {{ color: #89998b; }}
QProgressBar {{ min-height: 4px; max-height: 4px; background: #2c362d; border: 0; border-radius: 2px; }}
QProgressBar::chunk {{ background: #a7c478; border-radius: 2px; }}
QTreeWidget {{
    background: {FIELD}; alternate-background-color: #191e1a;
    border: 1px solid #303c32; border-radius: 9px; outline: 0;
    selection-background-color: #314737; selection-color: {TEXT};
}}
QTreeWidget:focus {{ border-color: #6f9371; }}
QTreeWidget::item {{ padding: 8px; min-height: 17px; border-bottom: 1px solid #29342c; }}
QTreeWidget::item:hover:!selected {{ background: #242e25; }}
QHeaderView {{ background: #202921; }}
QHeaderView::section {{ color: {MUTED}; background: #202921; padding: 7px 8px; border: 0; }}
QToolTip {{ color: {TEXT}; background: #27342a; border: 1px solid #506453; padding: 5px; }}
'''


def configure(app):
    app.styleHints().setColorScheme(Qt.ColorScheme.Dark)
    app.setStyle('Fusion')
    family = {'darwin': 'PingFang SC', 'win32': 'Microsoft YaHei UI'}.get(sys.platform, 'Sans Serif')
    app.setFont(QFont(family, 10))
    palette = QPalette()
    role = QPalette.ColorRole
    for key, color in (
        (role.Window, CANVAS), (role.Base, FIELD), (role.AlternateBase, SURFACE),
        (role.WindowText, TEXT), (role.Text, TEXT), (role.ButtonText, TEXT),
        (role.Button, SURFACE), (role.Highlight, '#3c573e'), (role.HighlightedText, TEXT),
        (role.PlaceholderText, MUTED),
        (role.Mid, '#637565'), (role.Dark, '#37483b'),
    ):
        palette.setColor(key, QColor(color))
    app.setPalette(palette)
    app.setStyleSheet(STYLE)
    app.setWindowIcon(icon('brand'))


class FormatDropDown(QComboBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        arrow = self.style().subControlRect(
            QStyle.ComplexControl.CC_ComboBox, option, QStyle.SubControl.SC_ComboBoxArrow, self,
        )
        center = QPointF(arrow.center())
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(MUTED if self.isEnabled() else '#637565'), 1.5,
                            Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(center + QPointF(-3.5, -2), center + QPointF(0, 1.5))
        painter.drawLine(center + QPointF(0, 1.5), center + QPointF(3.5, -2))
        painter.end()


def icon(name, *, color=TEXT, size=18):
    result = QIcon()
    for ratio in (1, 1.5, 2, 3):
        pixmap = QPixmap(round(size * ratio), round(size * ratio))
        pixmap.setDevicePixelRatio(ratio)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.scale(size / 24, size / 24)
        _paint_icon(painter, name, color)
        painter.end()
        result.addPixmap(pixmap)
    return result


def _paint_icon(painter, name, color):
    if name == 'brand':
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor('#334537'))
        painter.drawRoundedRect(QRectF(0, 0, 24, 24), 6, 6)
        color = ACCENT
    painter.setBrush(Qt.BrushStyle.NoBrush)
    pen = QPen(QColor(color), 1.7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)

    def line(x1, y1, x2, y2):
        painter.drawLine(QPointF(x1, y1), QPointF(x2, y2))

    if name == 'brand':
        for x, height in ((6, 4), (10, 10), (14, 14), (18, 6)):
            line(x, 12 - height / 2, x, 12 + height / 2)
    elif name == 'download':
        line(12, 3, 12, 15)
        line(7.5, 11, 12, 15.5)
        line(16.5, 11, 12, 15.5)
        line(5, 20, 19, 20)
    elif name == 'sliders':
        for x, y in ((6, 8), (12, 15), (18, 11)):
            line(x, 4, x, y - 2)
            line(x, y + 2, x, 20)
            line(x - 2, y, x + 2, y)
    elif name == 'folder':
        path = QPainterPath(QPointF(3, 18))
        for point in ((3, 6), (10, 6), (12, 8), (21, 8), (21, 18), (3, 18)):
            path.lineTo(*point)
        painter.drawPath(path)
    elif name == 'plus':
        line(6, 12, 18, 12)
        line(12, 6, 12, 18)
