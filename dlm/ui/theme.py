"""Colors, stylesheet and icons for the dark and light themes."""
from __future__ import annotations

from PySide6.QtCore import QByteArray, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

ACCENT = "#4f8cff"

PALETTES = {
    "dark": {
        "bg": "#14161b", "panel": "#1b1e25", "panel2": "#22262f", "border": "#2c313c",
        "text": "#e6e8ee", "muted": "#8b93a5", "hover": "#262b35", "sel": "#2a3550",
        "accent": ACCENT, "ok": "#3ecf8e", "warn": "#f5b544", "err": "#ff5d6c", "track": "#2a2f3a",
    },
    "light": {
        "bg": "#f4f6fa", "panel": "#ffffff", "panel2": "#f0f2f7", "border": "#dfe3eb",
        "text": "#1d2230", "muted": "#6b7385", "hover": "#eef1f7", "sel": "#dbe6ff",
        "accent": "#2f6fef", "ok": "#1fa971", "warn": "#d98e04", "err": "#e5484d", "track": "#e4e8f0",
    },
}


def stylesheet(theme: str) -> str:
    from .i18n import is_rtl
    qss = _stylesheet(theme)
    if is_rtl():  # Arabic letters must join: no letter spacing; sidebar sits on the right
        import re
        qss = qss.replace("letter-spacing: 1px;", "")
        qss = re.sub(r"(QWidget#Sidebar \{[^}]*?)border-right", r"\1border-left", qss)
    return qss


def _stylesheet(theme: str) -> str:
    c = PALETTES.get(theme, PALETTES["dark"])
    return f"""
    * {{ font-family: "Segoe UI Variable", "Segoe UI", "Inter", sans-serif; font-size: 10pt; color: {c['text']}; }}
    QMainWindow, QDialog {{ background: {c['bg']}; }}
    QWidget#Sidebar {{ background: {c['panel']}; border-right: 1px solid {c['border']}; }}
    QWidget#Content {{ background: {c['bg']}; }}
    QLabel#AppTitle {{ font-size: 15pt; font-weight: 700; padding: 0 4px; }}
    QLabel#SectionTitle {{ color: {c['muted']}; font-size: 8pt; font-weight: 600; letter-spacing: 1px;
        padding: 12px 8px 4px 8px; }}
    QLabel#Muted {{ color: {c['muted']}; }}
    QLabel#Big {{ font-size: 13pt; font-weight: 600; }}
    QListWidget#Nav {{ background: transparent; border: none; outline: 0; }}
    QListWidget#Nav::item {{ padding: 7px 10px; border-radius: 8px; margin: 1px 4px; }}
    QListWidget#Nav::item:hover {{ background: {c['hover']}; }}
    QListWidget#Nav::item:selected {{ background: {c['sel']}; color: {c['text']}; }}
    QListWidget#NavSmall {{ background: transparent; border: none; outline: 0; }}
    QListWidget#NavSmall::item {{ padding: 3px 10px; border-radius: 7px; margin: 0px 4px; }}
    QListWidget#NavSmall::item:hover {{ background: {c['hover']}; }}
    QListWidget#NavSmall::item:selected {{ background: {c['sel']}; color: {c['text']}; }}
    QToolBar {{ background: {c['bg']}; border: none; spacing: 4px; padding: 8px 10px; }}
    QToolBar::separator {{ background: {c['border']}; width: 1px; margin: 6px 6px; }}
    QStatusBar QToolButton {{ padding: 2px 8px; color: {c['muted']}; }}
    QToolButton::menu-indicator {{ image: none; width: 0; }}
    QToolButton {{ background: transparent; border: 1px solid transparent; border-radius: 8px;
        padding: 6px 10px; }}
    QToolButton:hover {{ background: {c['hover']}; border-color: {c['border']}; }}
    QToolButton:pressed {{ background: {c['sel']}; }}
    QToolButton:disabled {{ color: {c['muted']}; }}
    QPushButton {{ background: {c['panel2']}; border: 1px solid {c['border']}; border-radius: 8px;
        padding: 7px 16px; }}
    QPushButton:hover {{ background: {c['hover']}; }}
    QPushButton#Primary, QToolButton#Primary {{ background: {c['accent']}; border-color: {c['accent']};
        color: white; font-weight: 600; }}
    QPushButton#Primary:hover, QToolButton#Primary:hover {{ background: {QColor(c['accent']).lighter(112).name()}; }}
    QPushButton#AddRound {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #4f8cff, stop:1 #7c4dff);
        border: none; border-radius: 18px; padding: 0; }}
    QPushButton#AddRound:hover {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #6a9dff, stop:1 #9068ff); }}
    QPushButton#Chip {{ background: {c['panel']}; border: 1px solid {c['border']}; border-radius: 10px;
        padding: 6px 14px; min-width: 64px; font-weight: 600; }}
    QPushButton#Chip:hover {{ border-color: {c['accent']}; }}
    QPushButton#Chip:checked {{ background: {c['sel']}; border: 2px solid {c['accent']}; color: {c['text']}; }}
    QPushButton#Link {{ background: transparent; border: none; color: {c['accent']}; padding: 2px 0; }}
    QPushButton#Link:hover {{ text-decoration: underline; }}
    QPushButton:disabled {{ color: {c['muted']}; }}
    QLineEdit, QSpinBox, QComboBox, QTimeEdit, QDateTimeEdit, QPlainTextEdit {{ background: {c['panel']};
        border: 1px solid {c['border']}; border-radius: 8px; padding: 6px 8px; selection-background-color: {c['accent']}; }}
    QLineEdit:focus, QSpinBox:focus, QComboBox:focus, QTimeEdit:focus, QDateTimeEdit:focus, QPlainTextEdit:focus {{ border-color: {c['accent']}; }}
    QSpinBox:disabled, QDateTimeEdit:disabled, QTimeEdit:disabled {{ color: {c['muted']}; background: transparent; }}
    QLineEdit#Search {{ padding-left: 10px; min-width: 170px; max-width: 280px; }}
    QComboBox::drop-down {{ border: none; width: 22px; }}
    QComboBox QAbstractItemView {{ background: {c['panel']}; border: 1px solid {c['border']};
        selection-background-color: {c['sel']}; outline: 0; }}
    QTableView {{ background: {c['panel']}; alternate-background-color: {c['panel']}; border: 1px solid {c['border']};
        border-radius: 10px; gridline-color: transparent; selection-background-color: {c['sel']};
        selection-color: {c['text']}; outline: 0; }}
    QTableView::item {{ padding: 0 8px; border-bottom: 1px solid {c['border']}; }}
    QTableView::item:hover {{ background: {c['hover']}; }}
    QTableView::item:selected {{ background: {c['sel']}; }}
    QHeaderView::section {{ background: {c['panel']}; color: {c['muted']}; border: none;
        border-bottom: 1px solid {c['border']}; padding: 8px; font-weight: 600; font-size: 9pt; }}
    QWidget#Warn {{ background: {QColor(c['warn']).darker(400).name() if theme == 'dark' else '#fff6e0'};
        border: 1px solid {c['warn']}; border-radius: 10px; }}
    QWidget#Banner {{ background: {c['sel']}; border: 1px solid {c['accent']}; border-radius: 12px; }}
    QWidget#StatCard {{ background: {c['panel']}; border: 1px solid {c['border']}; border-radius: 12px; }}
    QLabel#StatCaption {{ color: {c['muted']}; font-size: 8pt; font-weight: 600; letter-spacing: 1px; }}
    QLabel#StatValue {{ font-size: 16pt; font-weight: 700; }}
    QLabel#ListTitle {{ font-size: 12pt; font-weight: 700; padding: 4px 2px; }}
    QListView#Cards {{ background: transparent; border: none; outline: 0; }}
    QLabel#DetailsName {{ font-size: 11.5pt; font-weight: 700; }}
    QLabel#DetailsProps {{ font-size: 9pt; }}
    QToolButton#DetailsBtn {{ background: {c['panel2']}; border: 1px solid {c['border']}; border-radius: 8px;
        padding: 6px; }}
    QToolButton#DetailsBtn:hover {{ border-color: {c['accent']}; }}
    QWidget#Palette {{ background: {c['panel']}; border: 1px solid {c['border']}; border-radius: 14px; }}
    QLineEdit#PaletteInput {{ background: transparent; border: none; border-bottom: 1px solid {c['border']};
        border-radius: 0; padding: 12px 14px; font-size: 12pt; }}
    QListWidget#PaletteList {{ background: transparent; border: none; outline: 0; }}
    QWidget#ListPanel {{ background: {c['panel']}; border: 1px solid {c['border']}; border-radius: 12px; }}
    QWidget#BulkBar {{ background: {c['sel']}; border: 1px solid {c['accent']}; border-radius: 10px; }}
    QLabel#BulkCount {{ font-weight: 700; color: {c['text']}; padding: 0 4px; }}
    QToolButton#BulkBtn {{ background: transparent; border: 1px solid transparent; border-radius: 7px;
        padding: 4px 8px; }}
    QToolButton#BulkBtn:hover {{ background: {c['panel']}; border-color: {c['border']}; }}
    QToolButton#BulkBtn::menu-indicator {{ image: none; width: 0; }}
    QToolButton#BulkBtn:disabled {{ color: {c['muted']}; }}
    QListView#Cards::item {{ background: transparent; border: none; }}
    QWidget#Details {{ background: {c['panel']}; border: 1px solid {c['border']}; border-radius: 10px; }}
    QStatusBar {{ background: {c['panel']}; border-top: 1px solid {c['border']}; color: {c['muted']}; }}
    QStatusBar QLabel {{ color: {c['muted']}; padding: 0 8px; }}
    QMenu {{ background: {c['panel']}; border: 1px solid {c['border']}; border-radius: 8px; padding: 4px; }}
    QMenu::item {{ padding: 6px 22px 6px 12px; border-radius: 6px; }}
    QMenu::item:selected {{ background: {c['sel']}; }}
    QMenu::separator {{ height: 1px; background: {c['border']}; margin: 4px 6px; }}
    QTabWidget::pane {{ border: 1px solid {c['border']}; border-radius: 10px; background: {c['panel']}; top: -1px; }}
    QTabBar::tab {{ background: transparent; padding: 8px 14px; border: none; color: {c['muted']}; }}
    QTabBar::tab:selected {{ color: {c['text']}; border-bottom: 2px solid {c['accent']}; }}
    QCheckBox {{ spacing: 8px; }}
    QCheckBox::indicator {{ width: 16px; height: 16px; border-radius: 4px; border: 1px solid {c['border']};
        background: {c['panel']}; }}
    QCheckBox::indicator:checked {{ background: {c['accent']}; border-color: {c['accent']}; }}
    QScrollBar:vertical {{ background: transparent; width: 12px; margin: 2px 2px 2px 3px; border: none; }}
    QScrollBar::handle:vertical {{ background: {c['border']}; border-radius: 3px; min-height: 36px; margin: 0 1px; }}
    QScrollBar::handle:vertical:hover, QScrollBar::handle:vertical:pressed {{ background: {c['muted']}; margin: 0; border-radius: 3px; }}
    QScrollBar:horizontal {{ background: transparent; height: 12px; margin: 3px 2px 2px 2px; border: none; }}
    QScrollBar::handle:horizontal {{ background: {c['border']}; border-radius: 3px; min-width: 36px; margin: 1px 0; }}
    QScrollBar::handle:horizontal:hover, QScrollBar::handle:horizontal:pressed {{ background: {c['muted']}; margin: 0; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; border: none; background: none; }}
    QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}
    QSplitter::handle {{ background: transparent; }}
    QToolTip {{ background: {c['panel2']}; color: {c['text']}; border: 1px solid {c['border']}; padding: 4px; }}
    """


# Lucide-style 24x24 stroke icons.
_ICONS = {
    "dots": '<circle cx="5" cy="12" r="1.6"/><circle cx="12" cy="12" r="1.6"/><circle cx="19" cy="12" r="1.6"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "x": '<path d="M6 6l12 12M18 6 6 18"/>',
    "search": '<circle cx="11" cy="11" r="7"/><path d="m21 21-4.3-4.3"/>',
    "cards": '<rect x="3" y="4" width="18" height="7" rx="2"/><rect x="3" y="13" width="18" height="7" rx="2"/>',
    "play": '<polygon points="7 4 19 12 7 20 7 4"/>',
    "magnet": '<path d="M6 15V9a6 6 0 0 1 12 0v6M6 15h4M14 15h4M6 15v3a2 2 0 0 0 2 2h0a2 2 0 0 0 2-2v-3M14 15v3a2 2 0 0 0 2 2h0a2 2 0 0 0 2-2v-3"/>',
    "eye": '<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
    "pause": '<rect x="6" y="4" width="4" height="16" rx="1"/><rect x="14" y="4" width="4" height="16" rx="1"/>',
    "play-all": '<polygon points="4 5 12 12 4 19"/><polygon points="12 5 20 12 12 19"/>',
    "stop": '<rect x="5" y="5" width="14" height="14" rx="2"/>',
    "trash": '<path d="M3 6h18M8 6V4h8v2M6 6l1 14h10l1-14"/>',
    "folder": '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
    "settings": '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/>',
    "clock": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    "list": '<path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/>',
    "download": '<path d="M12 3v12M7 10l5 5 5-5M5 21h14"/>',
    "check": '<path d="M20 6 9 17l-5-5"/>',
    "alert": '<circle cx="12" cy="12" r="9"/><path d="M12 8v4M12 16h.01"/>',
    "video": '<rect x="2" y="6" width="14" height="12" rx="2"/><path d="m16 10 6-3v10l-6-3z"/>',
    "music": '<path d="M9 18V5l12-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="18" cy="16" r="3"/>',
    "doc": '<path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z"/><path d="M14 3v6h6M8 13h8M8 17h6"/>',
    "archive": '<rect x="3" y="4" width="18" height="5" rx="1"/><path d="M5 9v10a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V9M10 13h4"/>',
    "app": '<rect x="3" y="3" width="18" height="18" rx="3"/><path d="M3 9h18"/>',
    "image": '<rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="9" cy="9" r="2"/><path d="m21 15-5-5L5 21"/>',
    "file": '<path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z"/><path d="M14 3v6h6"/>',
    "gauge": '<path d="M12 14l4-4"/><path d="M3.3 19a10 10 0 1 1 17.4 0"/>',
    "moon": '<path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/>',
    "sun": '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>',
    "link": '<path d="M10 13a5 5 0 0 0 7.5.5l3-3a5 5 0 0 0-7-7l-1.7 1.7"/><path d="M14 11a5 5 0 0 0-7.5-.5l-3 3a5 5 0 0 0 7 7l1.7-1.7"/>',
    "refresh": '<path d="M21 12a9 9 0 1 1-3-6.7L21 8"/><path d="M21 3v5h-5"/>',
    "wand": '<path d="m15 4 5 5L9 20H4v-5z"/><path d="M13 6l5 5"/>',
}


def icon(name: str, color: str = "#e6e8ee", size: int = 20) -> QIcon:
    body = _ICONS.get(name, _ICONS["file"])
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" '
           f'stroke-width="2" stroke-linecap="round" stroke-linejoin="round">{body}</svg>')
    r = QSvgRenderer(QByteArray(svg.encode()))
    ic = QIcon()
    for scale in (1, 2):
        pm = QPixmap(QSize(size * scale, size * scale))
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        r.render(p, QRectF(0, 0, size * scale, size * scale))
        p.end()
        pm.setDevicePixelRatio(scale)
        ic.addPixmap(pm)
    return ic


def app_icon() -> QIcon:
    """The app's icon (lightning bolt over a download line), rendered from the logo SVG."""
    from ..brand import ICON_SVG
    r = QSvgRenderer(QByteArray(ICON_SVG.encode()))
    ic = QIcon()
    for s in (16, 20, 24, 32, 40, 48, 64, 128, 256):
        pm = QPixmap(s, s)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        r.render(p, QRectF(0, 0, s, s))
        p.end()
        ic.addPixmap(pm)
    return ic
