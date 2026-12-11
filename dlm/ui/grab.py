"""Page grabber: every image, video and audio file the browser found on a page, as a gallery.

Tick what you want (or filter by type and size) and Barq downloads them into one folder.
"""
from __future__ import annotations

import os
import threading
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import unquote, urlsplit

from PySide6.QtCore import QObject, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QIcon, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QListView,
                               QListWidget, QListWidgetItem, QPushButton, QStyledItemDelegate, QVBoxLayout)

from ..core.manager import DownloadManager
from .dialogs import folder_row
from .i18n import tr
from .theme import PALETTES, icon

THUMB = QSize(156, 112)
TYPES = (("all", "Everything"), ("image", "Images"), ("video", "Videos"), ("audio", "Audio"))


def name_of(url: str) -> str:
    return unquote(urlsplit(url).path.rsplit("/", 1)[-1]) or urlsplit(url).netloc


def kind_of(item: dict) -> str:
    t = item.get("type", "")
    return "video" if t in ("video", "stream") else t if t in ("image", "audio") else "image"


class _Tile(QStyledItemDelegate):
    """A gallery tile: preview, name, size, and a round tick in the corner when selected."""

    def __init__(self, c, parent=None):
        super().__init__(parent)
        self.c = c

    def sizeHint(self, opt, index):
        return QSize(THUMB.width() + 16, THUMB.height() + 50)

    def paint(self, p, opt, index):
        if self.parent().isRowHidden(index.row()):
            return  # icon view still asks to paint filtered-out tiles
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(opt.rect).adjusted(4, 4, -4, -4)
        st = index.data(Qt.CheckStateRole)
        on = st == Qt.Checked or st == Qt.Checked.value
        from PySide6.QtWidgets import QStyle
        hover = bool(opt.state & QStyle.State_MouseOver)
        p.setPen(QPen(QColor(self.c["accent"] if on else self.c["border"]), 2 if on else 1))
        p.setBrush(QColor(self.c["hover"] if hover else self.c["panel"]))
        p.drawRoundedRect(r, 12, 12)
        pm = index.data(Qt.DecorationRole)
        if isinstance(pm, QIcon):
            pm = pm.pixmap(THUMB)
        if pm:
            x = r.x() + (r.width() - THUMB.width()) / 2
            if not on:
                p.setOpacity(0.55)
            p.drawPixmap(int(x), int(r.y() + 4), pm)
            p.setOpacity(1)
        lines = (index.data(Qt.DisplayRole) or "").split("\n")
        f = QFont(opt.font)
        f.setPointSizeF(opt.font.pointSizeF() - 0.5)
        p.setFont(f)
        p.setPen(QColor(self.c["text"] if on else self.c["muted"]))
        fm = QFontMetrics(f)
        ty = r.y() + THUMB.height() + 8
        p.drawText(QRectF(r.x() + 6, ty, r.width() - 12, 16), Qt.AlignCenter,
                   fm.elidedText(lines[0], Qt.ElideMiddle, int(r.width() - 12)))
        if len(lines) > 1:
            p.setPen(QColor(self.c["muted"]))
            p.drawText(QRectF(r.x() + 6, ty + 16, r.width() - 12, 16), Qt.AlignCenter, lines[1])
        badge = QRectF(r.x() + 8, r.y() + 8, 22, 22)
        p.setPen(QPen(QColor("#ffffff"), 1.5))
        p.setBrush(QColor(self.c["accent"]) if on else QColor(0, 0, 0, 110))
        p.drawEllipse(badge)
        if on:
            p.setPen(QPen(QColor("#ffffff"), 2.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.drawPolyline([badge.center() + d for d in (QPointF(-5, 0), QPointF(-1.5, 3.5), QPointF(5, -3.5))])
        p.restore()


class _Thumbs(QObject):
    ready = Signal(str, QImage)


class GrabDialog(QDialog):
    def __init__(self, manager: DownloadManager, items: list[dict], title: str = "", referer: str = "",
                 parent=None):
        super().__init__(parent)
        from ..engine.naming import sanitize
        self.m = manager
        self.items = [i for i in items if isinstance(i, dict) and str(i.get("url", "")).startswith("http")]
        self.referer = referer
        self.c = PALETTES[manager.settings.theme]
        self.setWindowTitle(tr("Grab from page"))
        self.resize(980, 680)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(10)

        head = QHBoxLayout()
        t = QLabel(title or urlsplit(referer).netloc or tr("Grab from page"), objectName="Big")
        t.setWordWrap(False)
        head.addWidget(t, 1)
        self.count = QLabel("", objectName="Muted")
        head.addWidget(self.count)
        lay.addLayout(head)

        bar = QHBoxLayout()
        self.kind = QComboBox()
        for key, label in TYPES:
            self.kind.addItem(tr(label), key)
        self.kind.currentIndexChanged.connect(self._filter)
        bar.addWidget(self.kind)
        self.small = QCheckBox(tr("Hide small images (under 300 px)"))
        self.small.setChecked(True)
        self.small.toggled.connect(self._filter)
        bar.addWidget(self.small)
        self.search = QLineEdit()
        self.search.setPlaceholderText(tr("Filter by name"))
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        bar.addWidget(self.search, 1)
        all_b = QPushButton(tr("Select all"))
        all_b.clicked.connect(lambda: self._check_visible(True))
        none_b = QPushButton(tr("Select none"))
        none_b.clicked.connect(lambda: self._check_visible(False))
        bar.addWidget(all_b)
        bar.addWidget(none_b)
        lay.addLayout(bar)

        self.grid = QListWidget(objectName="Grab")
        self.grid.setViewMode(QListView.IconMode)
        self.grid.setIconSize(THUMB)
        self.grid.setGridSize(QSize(THUMB.width() + 16, THUMB.height() + 50))
        self.grid.setResizeMode(QListView.Adjust)
        self.grid.setMovement(QListView.Static)
        self.grid.setWordWrap(False)
        self.grid.setSpacing(4)
        self.grid.setVerticalScrollMode(QListView.ScrollPerPixel)
        self.grid.setSelectionMode(QListWidget.NoSelection)
        self.grid.setMouseTracking(True)
        self.grid.setItemDelegate(_Tile(self.c, self.grid))
        self.grid.setStyleSheet(f"QListWidget#Grab {{ background: {self.c['bg']}; border: 1px solid {self.c['border']};"
                                f" border-radius: 10px; padding: 6px; }}")
        self.grid.itemChanged.connect(lambda _: self._update_count())
        self.grid.itemClicked.connect(self._toggle)
        lay.addWidget(self.grid, 1)

        self.folder = QLineEdit(os.path.join(manager.settings.download_dir, sanitize(title or "Grabbed", "Grabbed")))
        frow = QHBoxLayout()
        frow.addWidget(QLabel(tr("Save to")))
        frow.addLayout(folder_row(self, self.folder), 1)
        lay.addLayout(frow)

        row = QHBoxLayout()
        row.addStretch()
        cancel = QPushButton(tr("Cancel"))
        cancel.clicked.connect(self.reject)
        self.go = QPushButton(objectName="Primary")
        self.go.clicked.connect(self._download)
        row.addWidget(cancel)
        row.addWidget(self.go)
        lay.addLayout(row)

        self._by_url: dict[str, QListWidgetItem] = {}
        placeholder = {k: self._tile(k) for k in ("image", "video", "audio")}
        for it in self.items:
            k = kind_of(it)
            li = QListWidgetItem(placeholder[k], self._label(it))
            li.setData(Qt.UserRole, it)
            li.setToolTip(it["url"])
            li.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
            li.setCheckState(Qt.Checked if k != "image" or self._big(it) else Qt.Unchecked)
            li.setSizeHint(self.grid.gridSize())
            self.grid.addItem(li)
            self._by_url[it["url"]] = li
        self._filter()
        self._load_thumbs()

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _big(it: dict) -> bool:
        w, h = it.get("w") or 0, it.get("h") or 0
        return not (w or h) or max(w, h) >= 300

    @staticmethod
    def _label(it: dict) -> str:
        name = it.get("name") or name_of(it["url"])
        if len(name) > 22:
            name = name[:10] + "…" + name[-10:]
        dims = f"{it['w']}×{it['h']}" if it.get("w") and it.get("h") else ""
        return f"{name}\n{dims}" if dims else name

    def _tile(self, kind: str) -> QIcon:
        pm = QPixmap(THUMB)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(self.c["panel2"]))
        p.drawRoundedRect(pm.rect(), 10, 10)
        ic = icon({"image": "image", "video": "video", "audio": "music"}[kind], self.c["muted"], 36).pixmap(36, 36)
        p.drawPixmap((THUMB.width() - 36) // 2, (THUMB.height() - 36) // 2, ic)
        p.end()
        return QIcon(pm)

    def _filter(self):
        kind = self.kind.currentData()
        text = self.search.text().lower()
        for i in range(self.grid.count()):
            li = self.grid.item(i)
            it = li.data(Qt.UserRole)
            k = kind_of(it)
            hide = (kind != "all" and k != kind) or (text and text not in it["url"].lower()) or \
                   (self.small.isChecked() and k == "image" and not self._big(it))
            li.setHidden(bool(hide))
        self.grid.doItemsLayout()
        self._update_count()

    def _picked(self) -> list[dict]:
        return [self.grid.item(i).data(Qt.UserRole) for i in range(self.grid.count())
                if not self.grid.item(i).isHidden() and self.grid.item(i).checkState() == Qt.Checked]

    def _update_count(self):
        shown = sum(1 for i in range(self.grid.count()) if not self.grid.item(i).isHidden())
        n = len(self._picked())
        self.count.setText(tr("{shown} shown · {n} selected", shown=shown, n=n))
        self.go.setText(tr("  Download {n}", n=n))
        self.go.setEnabled(n > 0)

    def _check_visible(self, on: bool):
        for i in range(self.grid.count()):
            li = self.grid.item(i)
            if not li.isHidden():
                li.setCheckState(Qt.Checked if on else Qt.Unchecked)

    def _toggle(self, li: QListWidgetItem):
        li.setCheckState(Qt.Unchecked if li.checkState() == Qt.Checked else Qt.Checked)

    # ------------------------------------------------------------------ thumbnails
    def _load_thumbs(self):
        """Fetch previews in the background (images themselves, video posters), a few at a time."""
        self._sig = _Thumbs()
        self._sig.ready.connect(self._set_thumb)
        self._stop = threading.Event()
        jobs = [(it["url"], it.get("thumb") or (it["url"] if kind_of(it) == "image" else ""))
                for it in self.items]
        jobs = [(u, t) for u, t in jobs if t]
        headers = {"Referer": self.referer, "User-Agent": "Mozilla/5.0"} if self.referer else {"User-Agent": "Mozilla/5.0"}

        def fetch(job):
            import httpx
            url, src = job
            if self._stop.is_set():
                return
            try:
                with httpx.Client(timeout=15, follow_redirects=True, headers=headers) as c:
                    r = c.get(src)
                if r.status_code < 400 and len(r.content) < 25 * 1024 * 1024:
                    img = QImage.fromData(r.content)
                    if not img.isNull():
                        self._sig.ready.emit(url, img.scaled(THUMB, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            except Exception:  # noqa: BLE001 - no preview is fine
                pass
        self._pool = ThreadPoolExecutor(max_workers=6)
        for job in jobs:
            self._pool.submit(fetch, job)

    def _set_thumb(self, url: str, img: QImage):
        li = self._by_url.get(url)
        if li is None:
            return
        it = li.data(Qt.UserRole)
        if kind_of(it) == "image" and not (it.get("w") and it.get("h")):
            it["w"], it["h"] = -1, -1  # size unknown on the page; the preview proves it's real
        pm = QPixmap(THUMB)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(self.c["panel2"]))
        p.drawRoundedRect(pm.rect(), 10, 10)
        p.drawImage((THUMB.width() - img.width()) // 2, (THUMB.height() - img.height()) // 2, img)
        if kind_of(it) == "video":
            p.drawPixmap(THUMB.width() - 30, THUMB.height() - 30, icon("play", "#ffffff", 22).pixmap(22, 22))
        p.end()
        li.setIcon(QIcon(pm))

    def done(self, r):
        if hasattr(self, "_stop"):
            self._stop.set()
            self._pool.shutdown(wait=False, cancel_futures=True)
        super().done(r)

    # ------------------------------------------------------------------ download
    def _download(self):
        folder = self.folder.text().strip() or None
        for it in self._picked():
            kind = "site" if it.get("type") == "stream" or it["url"].split("?")[0].endswith((".m3u8", ".mpd")) \
                else "direct"
            self.m.add(it["url"], referer=self.referer, dest_dir=folder, kind=kind, filename=it.get("name") or "")
        self.accept()
