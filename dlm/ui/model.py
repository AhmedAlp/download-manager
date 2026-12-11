"""Table model for the download list, plus the painted progress bar and segment map."""
from __future__ import annotations

from urllib.parse import unquote, urlparse

from PySide6.QtCore import (QAbstractTableModel, QModelIndex, QRectF, QSortFilterProxyModel, Qt)
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QStyle, QStyledItemDelegate, QWidget

from ..core.manager import DownloadManager, Item
from . import format as fmt
from .i18n import tr, tr_dynamic
from .theme import PALETTES, icon

COLUMNS = ["Name", "Size", "Progress", "Speed", "Time left", "Status", "Added"]
COL_NAME, COL_SIZE, COL_PROGRESS, COL_SPEED, COL_ETA, COL_STATUS, COL_ADDED = range(7)

STATUS_TEXT = {
    "queued": "Queued", "probing": "Connecting", "downloading": "Downloading", "paused": "Paused",
    "verifying": "Checking", "completed": "Completed", "failed": "Failed", "converting": "Converting",
}
CATEGORY_ICON = {"Video": "video", "Music": "music", "Documents": "doc", "Compressed": "archive",
                 "Programs": "app", "Images": "image", "Other": "file"}

ItemRole = Qt.UserRole + 1


def display_name(it: Item) -> str:
    if it.filename:
        return it.filename
    name = unquote(urlparse(it.url).path.rsplit("/", 1)[-1])
    return name or it.url


class DownloadModel(QAbstractTableModel):
    def __init__(self, manager: DownloadManager, theme: str = "dark"):
        super().__init__()
        self.m = manager
        self.ids: list[str] = list(manager.items)
        self.set_theme(theme)

    def set_theme(self, theme: str):
        self.c = PALETTES[theme]
        self._icons = {k: icon(v, self.c["muted"], 18) for k, v in CATEGORY_ICON.items()}

    # Structure ---------------------------------------------------------------
    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.ids)

    def columnCount(self, parent=QModelIndex()):
        return len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return COLUMNS[section]
        return None

    def item(self, row: int) -> Item | None:
        if 0 <= row < len(self.ids):
            return self.m.items.get(self.ids[row])
        return None

    def sync(self):
        """Pick up added/removed items, then repaint the live columns."""
        current = list(self.m.items)
        if current != self.ids:
            new = [i for i in current if i not in self.ids]
            gone = [i for i in self.ids if i not in self.m.items]
            for i in gone:
                row = self.ids.index(i)
                self.beginRemoveRows(QModelIndex(), row, row)
                self.ids.pop(row)
                self.endRemoveRows()
            if new:
                self.beginInsertRows(QModelIndex(), len(self.ids), len(self.ids) + len(new) - 1)
                self.ids.extend(new)
                self.endInsertRows()
        # Repaint only rows that changed. Signalling every row twice a second made the list
        # re-sort and re-lay itself out constantly: jumpy scrolling and a flickering scroll bar.
        sigs = getattr(self, "_sigs", {})
        fresh = {}
        for row, iid in enumerate(self.ids):
            it = self.m.items.get(iid)
            if it is None:
                continue
            sig = (it.status, it.downloaded, it.size, round(it.speed), it.eta, it.filename, it.note, it.error,
                   it.active_conns, it.queue, it.order, it.category)
            fresh[iid] = sig
            if sigs.get(iid) != sig:
                self.dataChanged.emit(self.index(row, 0), self.index(row, len(COLUMNS) - 1))
        self._sigs = fresh

    def refresh_all(self):
        """Repaint every row (after a language or theme change)."""
        self._sigs = {}
        if self.ids:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self.ids) - 1, len(COLUMNS) - 1))

    # Data --------------------------------------------------------------------
    def data(self, index, role=Qt.DisplayRole):
        it = self.item(index.row())
        if it is None:
            return None
        col = index.column()
        if role == ItemRole:
            return it
        if role == Qt.DisplayRole:
            if col == COL_NAME:
                return display_name(it)
            if col == COL_SIZE:
                return fmt.size(it.size) if it.size > 0 else ""
            if col == COL_SPEED:
                return fmt.speed(it.speed) if it.status == "downloading" else ""
            if col == COL_ETA:
                return fmt.duration(it.eta) if it.status == "downloading" else ""
            if col == COL_STATUS:
                return tr(STATUS_TEXT.get(it.status, it.status))
            if col == COL_ADDED:
                return fmt.when(it.added_at)
        if role == Qt.EditRole:  # used for sorting
            return {COL_NAME: (it.filename or it.url).lower(), COL_SIZE: it.size, COL_PROGRESS: it.percent,
                    COL_SPEED: it.speed, COL_ETA: it.eta or 0, COL_STATUS: it.status,
                    COL_ADDED: it.added_at}[col]
        if role == Qt.DecorationRole and col == COL_NAME:
            return self._icons.get(it.category, self._icons["Other"])
        if role == Qt.ForegroundRole and col == COL_STATUS:
            return QColor({"completed": self.c["ok"], "failed": self.c["err"], "paused": self.c["warn"],
                           "downloading": self.c["accent"]}.get(it.status, self.c["muted"]))
        if role == Qt.ForegroundRole and col in (COL_SIZE, COL_SPEED, COL_ETA, COL_ADDED):
            return QColor(self.c["muted"])
        if role == Qt.ToolTipRole:
            tip = f"{it.filename or ''}\n{it.url}"
            if it.error:
                tip += "\n\n" + tr("Error: {error}", error=tr_dynamic(it.error))
            if it.note:
                tip += f"\n{tr_dynamic(it.note)}"
            return tip
        if role == Qt.TextAlignmentRole and col in (COL_SIZE, COL_SPEED, COL_ETA):
            return int(Qt.AlignRight | Qt.AlignVCenter)
        return None


class FilterProxy(QSortFilterProxyModel):
    def __init__(self):
        super().__init__()
        self.category = "All"
        self.queue = None  # None = every queue
        self.by_order = False  # sort by queue order (what starts first)
        self.status = None  # None | "active" | "completed" | "unfinished" | "failed"
        self.text = ""
        self.setSortRole(Qt.EditRole)

    def set_filter(self, category=None, status=None, text=None, queue="keep"):
        if queue != "keep":
            self.queue = queue
        if category is not None:
            self.category = category
        self.status = status if status != "keep" else self.status
        if text is not None:
            self.text = text.lower()
        self.invalidateFilter()

    def filterAcceptsRow(self, row, parent):
        it = self.sourceModel().item(row)
        if it is None:
            return False
        if self.category != "All" and it.category != self.category:
            return False
        if self.queue and (it.queue or "main") != self.queue:
            return False
        s = it.status
        if self.status == "active" and s not in ("downloading", "queued", "probing", "verifying"):
            return False
        if self.status == "completed" and s != "completed":
            return False
        if self.status == "unfinished" and s == "completed":
            return False
        if self.status == "failed" and s != "failed":
            return False
        if self.text and self.text not in (it.filename or "").lower() and self.text not in it.url.lower():
            return False
        return True


    def lessThan(self, left, right):
        if self.by_order:
            a, b = self.sourceModel().item(left.row()), self.sourceModel().item(right.row())
            if a and b:
                return (a.order or a.added_at) < (b.order or b.added_at)
        return super().lessThan(left, right)


class ProgressDelegate(QStyledItemDelegate):
    def __init__(self, parent, theme="dark"):
        super().__init__(parent)
        self.c = PALETTES[theme]

    def set_theme(self, theme):
        self.c = PALETTES[theme]

    def paint(self, p: QPainter, opt, index):
        it: Item = index.data(ItemRole)
        if opt.state & QStyle.State_Selected:
            p.fillRect(opt.rect, QColor(self.c["sel"]))
        elif opt.state & QStyle.State_MouseOver:
            p.fillRect(opt.rect, QColor(self.c["hover"]))
        p.setPen(QColor(self.c["border"]))
        p.drawLine(opt.rect.bottomLeft(), opt.rect.bottomRight())
        if it is None:
            return
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        r = opt.rect.adjusted(8, 0, -8, 0)
        bar = QRectF(r.x(), r.center().y() - 3, r.width() - 46, 6)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(self.c["track"]))
        p.drawRoundedRect(bar, 3, 3)
        pct = 100.0 if it.status == "completed" else it.percent
        color = {"completed": self.c["ok"], "failed": self.c["err"], "paused": self.c["warn"]}.get(
            it.status, self.c["accent"])
        if pct > 0:
            p.setBrush(QColor(color))
            p.drawRoundedRect(QRectF(bar.x(), bar.y(), max(6.0, bar.width() * pct / 100), bar.height()), 3, 3)
        p.setPen(QColor(self.c["muted"]))
        f = QFont(opt.font)
        f.setPointSizeF(8.5)
        p.setFont(f)
        txt = f"{pct:.0f}%" if it.size > 0 or it.status == "completed" else ""
        p.drawText(QRectF(bar.right() + 6, r.y(), 40, r.height()), Qt.AlignVCenter | Qt.AlignLeft, txt)
        p.restore()


class SegmentMap(QWidget):
    """Shows each connection's piece of the file, IDM-style."""

    def __init__(self, theme="dark"):
        super().__init__()
        self.c = PALETTES[theme]
        self.item: Item | None = None
        self.setMinimumHeight(18)
        self.setMaximumHeight(18)

    def set_theme(self, theme):
        self.c = PALETTES[theme]
        self.update()

    def set_item(self, it: Item | None):
        self.item = it
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if self.layoutDirection() == Qt.RightToLeft:  # Arabic: the file fills from the right
            p.translate(self.width(), 0)
            p.scale(-1, 1)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(QColor(self.c["border"])))
        p.setBrush(QColor(self.c["track"]))
        p.drawRoundedRect(r, 4, 4)
        it = self.item
        if not it:
            return
        p.setPen(Qt.NoPen)
        done_color = QColor(self.c["ok"] if it.status == "completed" else self.c["accent"])
        if it.status == "completed" or not it.segments or it.size <= 0:
            frac = 1.0 if it.status == "completed" else (it.percent / 100)
            p.setBrush(done_color)
            p.drawRoundedRect(QRectF(r.x(), r.y(), r.width() * frac, r.height()), 4, 4)
            return
        total = it.size
        p.setBrush(done_color)
        for start, end, done in it.segments:
            if done <= 0:
                continue
            x = r.x() + r.width() * start / total
            w = max(1.0, r.width() * done / total)
            p.drawRect(QRectF(x, r.y() + 1, w, r.height() - 2))
        p.setPen(QPen(QColor(self.c["bg"]), 1))
        for start, _end, _done in it.segments[1:]:
            x = r.x() + r.width() * start / total
            p.drawLine(int(x), int(r.y() + 2), int(x), int(r.bottom() - 2))
