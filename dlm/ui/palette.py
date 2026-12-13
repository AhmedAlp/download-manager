"""Ctrl+K: one search box to jump to any download or run any action."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from PySide6.QtCore import QEvent, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import (QDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QStyle,
                               QStyledItemDelegate, QVBoxLayout, QWidget)

from .i18n import tr
from .theme import PALETTES, icon


@dataclass
class Entry:
    title: str
    run: Callable[[], None]
    icon: str = "file"
    sub: str = ""
    hint: str = ""        # shortcut or kind, shown on the right
    kind: str = "action"  # "action" or "download"
    color: str = ""       # icon color (downloads use their type color)
    words: str = field(default="", repr=False)  # extra text to match on

    def haystack(self) -> str:
        return f"{self.title} {self.sub} {self.words}".lower()


def score(entry: Entry, query: str) -> float:
    """0 = no match. Every word of the query must appear; matches at the start of the title count most."""
    q = query.lower().split()
    if not q:
        return 1.0
    hay = entry.haystack()
    title = entry.title.lower()
    total = 0.0
    for w in q:
        if w in title:
            total += 3.0 if title.startswith(w) else 2.0 if f" {w}" in f" {title}" else 1.5
        elif w in hay:
            total += 1.0
        elif _subsequence(w, title):
            total += 0.4
        else:
            return 0.0
    return total


def _subsequence(w: str, text: str) -> bool:
    """Letters in order, starting at the beginning of a word ("hdt" finds "Holiday Trip")."""
    if len(w) < 2:
        return False
    for start in range(len(text)):
        if text[start] == w[0] and (start == 0 or not text[start - 1].isalnum()):
            it = iter(text[start + 1:])
            if all(ch in it for ch in w[1:]):
                return True
    return False


def rank(entries: list[Entry], query: str, limit: int = 60) -> list[Entry]:
    scored = [(score(e, query), i, e) for i, e in enumerate(entries)]
    scored = [x for x in scored if x[0] > 0]
    if query.strip():
        scored.sort(key=lambda x: (-x[0], x[1]))
    return [e for _s, _i, e in scored[:limit]]


class _Row(QStyledItemDelegate):
    H = 46

    def __init__(self, parent, theme):
        super().__init__(parent)
        self.c = PALETTES[theme]

    def sizeHint(self, opt, index):
        e: Entry = index.data(Qt.UserRole)
        return QSize(opt.rect.width(), 28 if e is None else self.H)

    def paint(self, p: QPainter, opt, index):
        c = self.c
        e: Entry = index.data(Qt.UserRole)
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(opt.rect).adjusted(6, 1, -6, -1)
        rtl = opt.direction == Qt.RightToLeft
        al = Qt.AlignAbsolute | Qt.AlignVCenter
        if e is None:  # section title
            f = QFont(opt.font)
            f.setPointSizeF(max(7.0, f.pointSizeF() - 1.5))
            f.setWeight(QFont.Bold)
            p.setFont(f)
            p.setPen(QColor(c["muted"]))
            p.drawText(r.adjusted(10, 4, -10, 0), al | (Qt.AlignRight if rtl else Qt.AlignLeft), index.data())
            p.restore()
            return
        if opt.state & QStyle.State_Selected:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(c["sel"]))
            p.drawRoundedRect(r, 8, 8)
        tile = QRectF(r.right() - 40 if rtl else r.left() + 8, r.center().y() - 15, 30, 30)
        col = QColor(e.color or c["accent"])
        bg = QColor(col)
        bg.setAlpha(40)
        p.setPen(Qt.NoPen)
        p.setBrush(bg)
        p.drawRoundedRect(tile, 8, 8)
        p.drawPixmap(int(tile.center().x() - 8), int(tile.center().y() - 8), icon(e.icon, col.name(), 16).pixmap(16, 16))
        f = QFont(opt.font)
        small = QFont(opt.font)
        small.setPointSizeF(max(7.0, small.pointSizeF() - 1))
        hint_w = QFontMetrics(small).horizontalAdvance(e.hint) + 16 if e.hint else 0
        text = r.adjusted(10 + hint_w, 0, -48, 0) if rtl else r.adjusted(48, 0, -(10 + hint_w), 0)
        side = Qt.AlignRight if rtl else Qt.AlignLeft
        f.setWeight(QFont.DemiBold)
        p.setFont(f)
        p.setPen(QColor(c["text"]))
        fm = QFontMetrics(f)
        if e.sub:
            p.drawText(text.adjusted(0, 4, 0, -text.height() / 2), Qt.AlignAbsolute | Qt.AlignBottom | side,
                       fm.elidedText(e.title, Qt.ElideMiddle, int(text.width())))
            p.setFont(small)
            p.setPen(QColor(c["muted"]))
            p.drawText(text.adjusted(0, text.height() / 2 + 1, 0, -4), Qt.AlignAbsolute | Qt.AlignTop | side,
                       QFontMetrics(small).elidedText(e.sub, Qt.ElideRight, int(text.width())))
        else:
            p.drawText(text, al | side, fm.elidedText(e.title, Qt.ElideRight, int(text.width())))
        if e.hint:
            p.setFont(small)
            p.setPen(QColor(c["muted"]))
            hr = r.adjusted(10, 0, 0, 0) if rtl else r.adjusted(0, 0, -10, 0)
            p.drawText(hr, al | (Qt.AlignLeft if rtl else Qt.AlignRight), e.hint)
        p.restore()


class CommandPalette(QDialog):
    """Frameless search popup over the main window. Enter runs the highlighted entry, Esc closes."""

    def __init__(self, entries: list[Entry], parent: QWidget, theme: str = "dark"):
        super().__init__(parent, Qt.FramelessWindowHint | Qt.Popup)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.entries = entries
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        box = QWidget(objectName="Palette")
        outer.addWidget(box)
        v = QVBoxLayout(box)
        v.setContentsMargins(0, 0, 0, 8)
        v.setSpacing(4)
        self.input = QLineEdit(objectName="PaletteInput")
        self.input.setPlaceholderText(tr("Search downloads and actions…"))
        self.input.addAction(icon("search", PALETTES[theme]["muted"], 18), QLineEdit.LeadingPosition)
        self.input.textChanged.connect(self._fill)
        self.input.installEventFilter(self)
        v.addWidget(self.input)
        self.list = QListWidget(objectName="PaletteList")
        self.list.setItemDelegate(_Row(self.list, theme))
        self.list.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.list.setUniformItemSizes(False)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.itemActivated.connect(self._run)
        self.list.itemClicked.connect(self._run)
        v.addWidget(self.list, 1)
        foot = QLabel(tr("↑ ↓ to move  ·  Enter to open  ·  Esc to close"), objectName="Muted")
        foot.setContentsMargins(14, 2, 14, 0)
        v.addWidget(foot)
        w = min(620, max(420, parent.width() - 200))
        self.resize(w, min(460, parent.height() - 120))
        top = parent.mapToGlobal(parent.rect().topLeft())
        self.move(top.x() + (parent.width() - w) // 2, top.y() + 70)
        self._fill("")
        self.input.setFocus()

    def _fill(self, query: str):
        self.list.clear()
        found = rank(self.entries, query)
        if not query.strip():  # no text yet: a few recent downloads, then every action
            found = [e for e in found if e.kind == "download"][:6] + [e for e in found if e.kind == "action"]
        elif found:  # one section per kind, the one with the best match first
            first = found[0].kind
            found = [e for e in found if e.kind == first] + [e for e in found if e.kind != first]
        last_kind = None
        for e in found:
            if e.kind != last_kind:
                head = QListWidgetItem(tr("DOWNLOADS") if e.kind == "download" else tr("ACTIONS"))
                head.setFlags(Qt.NoItemFlags)
                head.setData(Qt.UserRole, None)
                self.list.addItem(head)
                last_kind = e.kind
            li = QListWidgetItem(e.title)
            li.setData(Qt.UserRole, e)
            self.list.addItem(li)
        if not found:
            li = QListWidgetItem(tr("Nothing found"))
            li.setFlags(Qt.NoItemFlags)
            li.setData(Qt.UserRole, None)
            self.list.addItem(li)
        self._move(0, first=True)

    def _move(self, step: int, first: bool = False):
        n = self.list.count()
        if not n:
            return
        row = -1 if first else self.list.currentRow()
        step = step or 1
        for _ in range(n):
            row = (row + step) % n
            if self.list.item(row).data(Qt.UserRole) is not None:
                self.list.setCurrentRow(row)
                return

    def eventFilter(self, obj, ev):
        if obj is self.input and ev.type() == QEvent.KeyPress:
            k = ev.key()
            if k in (Qt.Key_Down, Qt.Key_Tab):
                self._move(1)
                return True
            if k in (Qt.Key_Up, Qt.Key_Backtab):
                self._move(-1)
                return True
            if k in (Qt.Key_Return, Qt.Key_Enter):
                self._run(self.list.currentItem())
                return True
            if k == Qt.Key_Escape:
                self.reject()
                return True
        return super().eventFilter(obj, ev)

    def _run(self, li):
        e = li.data(Qt.UserRole) if li else None
        if e is None:
            return
        self.accept()
        e.run()
