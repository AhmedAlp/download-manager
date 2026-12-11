"""A small card in the corner of the screen: "Link copied, download it?" and similar offers.

Windows notifications can be turned off or hidden by Focus Assist; this always shows, never takes
the keyboard focus, and goes away by itself.
"""
from __future__ import annotations

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtGui import QColor, QFontMetrics, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QToolButton, QVBoxLayout, QWidget

from .i18n import tr
from .theme import PALETTES, app_icon, icon


class Toast(QWidget):
    accepted = Signal()

    def __init__(self, theme: str = "dark", parent=None):
        super().__init__(parent, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.c = PALETTES[theme]
        self.setFixedWidth(380)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 14, 10, 14)
        lay.setSpacing(12)
        logo = QLabel()
        logo.setPixmap(app_icon().pixmap(36, 36))
        lay.addWidget(logo, 0, Qt.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(3)
        self.title = QLabel(objectName="ToastTitle")
        self.text = QLabel(objectName="ToastText")
        self.text.setWordWrap(False)
        col.addWidget(self.title)
        col.addWidget(self.text)
        row = QHBoxLayout()
        row.setContentsMargins(0, 6, 0, 0)
        self.ok = QPushButton(objectName="Primary")
        self.ok.setCursor(Qt.PointingHandCursor)
        self.ok.clicked.connect(self._accept)
        row.addWidget(self.ok)
        self.later = QPushButton(tr("Not now"))
        self.later.setCursor(Qt.PointingHandCursor)
        self.later.clicked.connect(self.hide)
        row.addWidget(self.later)
        row.addStretch()
        col.addLayout(row)
        lay.addLayout(col, 1)
        close = QToolButton(objectName="MiniBtn")
        close.setAutoRaise(True)
        close.setIcon(icon("x", self.c["muted"], 14))
        close.clicked.connect(self.hide)
        lay.addWidget(close, 0, Qt.AlignTop)
        self.setStyleSheet(f"""
            QLabel#ToastTitle {{ color: {self.c['text']}; font-weight: 600; font-size: 10.5pt; }}
            QLabel#ToastText {{ color: {self.c['muted']}; }}""")
        self._timer = QTimer(self, singleShot=True, timeout=self._maybe_hide)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(self.c["border"]), 1))
        p.setBrush(QColor(self.c["panel"]))
        p.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 14, 14)

    def offer(self, title: str, text: str, button: str, seconds: int = 12):
        self.title.setText(title)
        fm = QFontMetrics(self.text.font())
        self.text.setText(fm.elidedText(text, Qt.ElideMiddle, 280))
        self.text.setToolTip(text)
        self.ok.setText(button)
        self.adjustSize()
        screen = QGuiApplication.primaryScreen().availableGeometry()
        self.move(screen.right() - self.width() - 16, screen.bottom() - self.height() - 16)
        self.show()
        self.raise_()
        self._timer.start(seconds * 1000)

    def _maybe_hide(self):
        if self.underMouse():
            self._timer.start(3000)
        else:
            self.hide()

    def _accept(self):
        self.hide()
        self.accepted.emit()
