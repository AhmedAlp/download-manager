"""Custom-painted widgets for the modern look: download cards, speed graphs, stat cards."""
from __future__ import annotations

from collections import deque

from PySide6.QtCore import QEvent, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (QBrush, QColor, QFont, QFontMetrics, QLinearGradient, QPainter, QPainterPath, QPen)
from PySide6.QtWidgets import QLabel, QStyle, QStyledItemDelegate, QStyleOptionViewItem, QVBoxLayout, QWidget

from ..core.manager import Item
from . import format as fmt
from .i18n import tr, tr_dynamic
from .model import CATEGORY_ICON, ItemRole, STATUS_TEXT, display_name
from .theme import PALETTES, icon

# Each file type gets its own tile color.
TILE_COLORS = {
    "Video": "#ff6b6b", "Music": "#c56cf0", "Documents": "#4f8cff", "Compressed": "#f5b544",
    "Programs": "#3ecf8e", "Images": "#ff9f43", "Other": "#8b93a5",
}

ROW_H = 74
COMPACT_H = 46
GROUP_H = 34


def day_group(ts: float) -> str:
    """Today / Yesterday / Earlier for a time stamp."""
    from datetime import date, timedelta
    d = date.fromtimestamp(ts or 0)
    today = date.today()
    if d >= today:
        return "Today"
    if d == today - timedelta(days=1):
        return "Yesterday"
    return "Earlier"


def _rounded(p: QPainter, r: QRectF, radius: float, brush, pen=Qt.NoPen):
    p.setPen(pen)
    p.setBrush(brush)
    p.drawRoundedRect(r, radius, radius)


class CardDelegate(QStyledItemDelegate):
    """Paints each download as a card: type tile, name, progress bar, status line, and inline buttons.

    Inline buttons are drawn on hover; clicks on them are reported through ``action`` (name, item).
    """

    action = Signal(str, object)
    group_clicked = Signal(str)  # a day header was clicked: select that day

    def __init__(self, parent, theme="dark"):
        super().__init__(parent)
        self.set_theme(theme)
        self.hover_row = -1
        self.hover_btn = ""
        self._icon_cache: dict = {}
        self._shown: dict[str, float] = {}  # progress as drawn, glides toward the real value
        self.animating = False  # True while a bar is still gliding or a download is running

    def set_theme(self, theme):
        self.c = PALETTES[theme]
        self._icon_cache = {}

    def _icon(self, name, color, size):
        key = (name, color, size)
        if key not in self._icon_cache:
            self._icon_cache[key] = icon(name, color, size).pixmap(size, size)
        return self._icon_cache[key]

    compact = True  # one slim table-like row per download (False: the larger cards)

    grouping = False  # day headers (Today / Yesterday / Earlier) above the first row of each day
    group_counts: dict = {}

    def sizeHint(self, opt, index):
        h = COMPACT_H if self.compact else ROW_H
        view = self.parent()
        w = view.viewport().width() if hasattr(view, "viewport") else opt.rect.width()
        return QSize(w, h + (GROUP_H if self.group_start(index) else 0))

    # ------------------------------------------------------------ day groups
    def group_start(self, index) -> str:
        """The day group's name if this row is the first of its group, else ""."""
        if not self.grouping:
            return ""
        it = index.data(ItemRole)
        if it is None:
            return ""
        g = day_group(it.added_at)
        if index.row() == 0:
            return g
        prev = index.model().index(index.row() - 1, 0).data(ItemRole)
        return g if prev is None or day_group(prev.added_at) != g else ""

    def _split(self, opt, index):
        """(option for the row itself, header strip or None)."""
        g = self.group_start(index)
        if not g:
            return opt, None
        row = QStyleOptionViewItem(opt)
        row.rect = QRect(opt.rect).adjusted(0, GROUP_H, 0, 0)
        return row, (g, QRect(opt.rect.x(), opt.rect.y(), opt.rect.width(), GROUP_H))

    def paint(self, p: QPainter, opt, index):
        row, head = self._split(opt, index)
        if head:
            self._paint_group(p, *head)
        self._paint_row(p, row, index)

    def _paint_group(self, p: QPainter, name: str, r: QRect):
        c = self.c
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        rtl = self._rtl()
        f = QFont(p.font())
        f.setPointSizeF(max(7.0, f.pointSizeF() - 1))
        f.setWeight(QFont.Bold)
        p.setFont(f)
        label = tr(name).upper() if not rtl else tr(name)
        n = self.group_counts.get(name)
        text_r = QRectF(r).adjusted(14, 8, -14, 0)
        al = Qt.AlignAbsolute | Qt.AlignVCenter | (Qt.AlignRight if rtl else Qt.AlignLeft)
        p.setPen(QColor(c["text"]))
        p.drawText(text_r, al, label)
        w = QFontMetrics(f).horizontalAdvance(label)
        if n:
            f2 = QFont(f)
            f2.setWeight(QFont.Normal)
            p.setFont(f2)
            p.setPen(QColor(c["muted"]))
            cr = text_r.adjusted(0, 0, -(w + 8), 0) if rtl else text_r.adjusted(w + 8, 0, 0, 0)
            p.drawText(cr, al, str(n))
            w += 8 + QFontMetrics(f2).horizontalAdvance(str(n))
        # hairline after the title
        y = text_r.center().y()
        p.setPen(QPen(QColor(c["border"]), 1))
        if rtl:
            p.drawLine(QPointF(text_r.left(), y), QPointF(text_r.right() - w - 12, y))
        else:
            p.drawLine(QPointF(text_r.left() + w + 12, y), QPointF(text_r.right(), y))
        p.restore()

    def editorEvent(self, event, model, opt, index):
        row, head = self._split(opt, index)
        if head and event.type() in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease,
                                     QEvent.MouseButtonDblClick) and head[1].contains(event.position().toPoint()):
            if event.type() == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
                self.group_clicked.emit(head[0])
            return True  # the header strip is not part of the row
        return self._editor_row(event, model, row, index)

    def helpEvent(self, event, view, opt, index):
        row, _head = self._split(opt, index)
        return self._help_row(event, view, row, index)

    # Geometry shared by paint() and editorEvent()
    def _card(self, rect: QRect) -> QRectF:
        return QRectF(rect).adjusted(2, 1, -4, -1) if self.compact else QRectF(rect).adjusted(2, 3, -4, -3)

    @staticmethod
    def columns(width: float) -> list[tuple[str, float, float]]:
        """Compact-view columns as (key, x, width) from the row's left edge; narrow windows drop some."""
        right = [("added", 92), ("status", 108), ("eta", 82), ("speed", 92), ("size", 132)]
        drop = {"added": 1020, "eta": 900, "speed": 780}
        right = [(k, w) for k, w in right if width >= drop.get(k, 0)]
        cols = [("check", 10, 20), ("icon", 38, 30)]
        x = width - 12
        tail = []
        for k, w in right:
            x -= w
            tail.insert(0, (k, x, w))
        cols.append(("name", 80, x - 80 - 12))
        return cols + tail

    def check_rect(self, rect: QRect) -> QRectF:
        card = self._card(rect)
        return self._m(card, QRectF(card.x() + 10, card.center().y() - 9, 18, 18))

    def _shown_pct(self, it: Item) -> float:
        real = 100.0 if it.status == "completed" else it.percent
        shown = self._shown.get(it.id, real)
        if it.status != "downloading" or real < shown:
            shown = real  # jump when paused, finished, or restarted
        else:
            shown += (real - shown) * 0.18  # glide between the twice-a-second updates
            if real - shown < 0.05:
                shown = real
        self._shown[it.id] = shown
        if it.status == "downloading":
            self.animating = True
        return shown

    def _paint_compact(self, p: QPainter, opt, index, it: Item):
        c = self.c
        card = self._card(opt.rect)
        selected = bool(opt.state & QStyle.State_Selected)
        hovered = index.row() == self.hover_row
        rtl = self._rtl()
        if selected or hovered:
            _rounded(p, card, 8, QColor(c["sel"] if selected else c["hover"]))
        else:  # hairline between rows
            p.setPen(QPen(QColor(c["border"]), 1))
            p.drawLine(QPointF(card.left() + 8, card.bottom()), QPointF(card.right() - 8, card.bottom()))
        cols = {k: (x, w) for k, x, w in self.columns(card.width())}

        def cell(key):
            x, w = cols[key]
            return self._m(card, QRectF(card.x() + x, card.y(), w, card.height()))
        align = Qt.AlignAbsolute | (Qt.AlignRight if rtl else Qt.AlignLeft)

        # Checkbox: shows the selection; click it to add or remove a row
        cb = self.check_rect(opt.rect)
        if selected:
            _rounded(p, cb, 5, QColor(c["accent"]))
            p.setPen(QPen(QColor("#ffffff"), 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            ctr = cb.center()
            p.drawPolyline([ctr + QPointF(-4.5, 0.5), ctr + QPointF(-1.2, 3.8), ctr + QPointF(4.5, -3.2)])
        else:
            _rounded(p, cb.adjusted(0.5, 0.5, -0.5, -0.5), 5, Qt.NoBrush,
                     QPen(QColor(c["muted"] if hovered else c["border"]), 1.4))

        # File-type tile
        cat = it.category
        tc = QColor(TILE_COLORS.get(cat, TILE_COLORS["Other"]))
        tile_bg = QColor(tc)
        tile_bg.setAlpha(46)
        tx, _tw = cols["icon"]
        tile = self._m(card, QRectF(card.x() + tx, card.center().y() - 14, 28, 28))
        _rounded(p, tile, 8, tile_bg)
        p.drawPixmap(int(tile.center().x() - 8), int(tile.center().y() - 8),
                     self._icon(CATEGORY_ICON.get(cat, "file"), tc.name(), 16))

        st_color = QColor({"completed": c["ok"], "failed": c["err"], "paused": c["warn"],
                           "downloading": c["accent"]}.get(it.status, c["muted"]))
        buttons = self._buttons(opt.rect, it) if hovered else []

        # Name, with a thin progress line under it while not finished
        nx, nw = cols["name"]
        if buttons:  # don't run the name under the hover buttons
            first = min(r.left() for *_x, r in buttons) if not rtl else None
            if first is not None:
                nw = min(nw, first - card.x() - nx - 10) if first - card.x() - nx - 10 < nw else nw
        f = QFont(opt.font)
        f.setWeight(QFont.DemiBold)
        p.setFont(f)
        p.setPen(QColor(c["text"]))
        unfinished = it.status != "completed"
        name_r = QRectF(card.x() + nx, card.y() + (6 if unfinished else 0), nw, 18 if unfinished else card.height())
        p.drawText(self._m(card, name_r), align | Qt.AlignVCenter,
                   QFontMetrics(f).elidedText(display_name(it), Qt.ElideMiddle, int(nw)))
        if unfinished:
            bar = QRectF(card.x() + nx, card.y() + 29, cols["name"][1], 4)
            _rounded(p, self._m(card, bar), 2, QColor(c["track"]))
            pct = self._shown_pct(it)
            if pct > 0:
                fill = self._m(card, QRectF(bar.x(), bar.y(), max(4.0, bar.width() * pct / 100), bar.height()))
                if it.status == "downloading":
                    g = QLinearGradient(fill.topRight(), fill.topLeft()) if rtl else \
                        QLinearGradient(fill.topLeft(), fill.topRight())
                    g.setColorAt(0, QColor("#4f8cff"))
                    g.setColorAt(1, QColor("#7c4dff"))
                    _rounded(p, fill, 2, QBrush(g))
                else:
                    _rounded(p, fill, 2, st_color)

        # Data cells
        mf = QFont(opt.font)
        mf.setPointSizeF(opt.font.pointSizeF() - 0.5)
        p.setFont(mf)
        num_align = Qt.AlignAbsolute | (Qt.AlignLeft if rtl else Qt.AlignRight) | Qt.AlignVCenter

        def text(key, value, color=None):
            if key in cols and value:
                r = cell(key).adjusted(4, 0, -8, 0)
                p.setPen(QColor(color or c["muted"]))
                p.drawText(r, num_align, QFontMetrics(mf).elidedText(value, Qt.ElideRight, int(r.width())))
        if it.size > 0 and it.status != "completed":
            size = tr("{done} of {total}", done=fmt.size(it.downloaded), total=fmt.size(it.size))
        else:
            size = fmt.size(it.size) if it.size > 0 else (fmt.size(it.downloaded) if it.downloaded > 0 else "—")
        if not buttons or rtl:
            text("size", size, c["text"])
        if buttons:
            for name, _tip, r in buttons:
                hot = self.hover_btn == name
                _rounded(p, r, 7, QColor(c["panel2"] if not hot else c["accent"]),
                         QPen(QColor(c["border"]), 1) if not hot else Qt.NoPen)
                ic = "dots" if name == "more" else name
                p.drawPixmap(int(r.center().x() - 8), int(r.center().y() - 8),
                             self._icon(ic, "#ffffff" if hot else c["text"], 16))
            return
        if it.status == "downloading":
            text("speed", fmt.speed(it.speed), c["accent"])
            text("eta", fmt.duration(it.eta) if it.eta else "")
        text("added", fmt.when(it.completed_at if it.status == "completed" else it.added_at))
        if "status" in cols:
            sf = QFont(opt.font)
            sf.setPointSizeF(opt.font.pointSizeF() - 1)
            sf.setWeight(QFont.DemiBold)
            p.setFont(sf)
            label = (f"{it.percent:.0f}%" if it.status == "downloading" and it.size > 0
                     else tr(STATUS_TEXT.get(it.status, it.status)))
            if getattr(it, "scan", "") == "threat":
                label, st_color = tr("Threat"), QColor(c["err"])
            sx, sw = cols["status"]
            tw = min(QFontMetrics(sf).horizontalAdvance(label) + 18, sw - 8)
            pill = self._m(card, QRectF(card.x() + sx + sw - tw - 8, card.center().y() - 10, tw, 20))
            pb = QColor(st_color)
            pb.setAlpha(38)
            _rounded(p, pill, 10, pb)
            p.setPen(st_color)
            p.drawText(pill, Qt.AlignCenter, QFontMetrics(sf).elidedText(label, Qt.ElideRight, int(tw - 8)))

    @staticmethod
    def _rtl() -> bool:
        from PySide6.QtGui import QGuiApplication
        return QGuiApplication.layoutDirection() == Qt.RightToLeft

    @classmethod
    def _m(cls, card: QRectF, r: QRectF) -> QRectF:
        """Mirror a rectangle inside the card for right-to-left languages (Arabic)."""
        if not cls._rtl():
            return r
        return QRectF(card.left() + card.right() - r.right(), r.y(), r.width(), r.height())

    def _buttons(self, rect: QRect, it: Item) -> list[tuple[str, str, QRectF]]:
        card = self._card(rect)
        names = []
        if it.status in ("downloading", "queued", "probing", "verifying"):
            names.append(("pause", "Pause"))
        elif it.status in ("paused", "failed"):
            names.append(("play", "Resume"))
        elif it.status == "completed":
            names.append(("play", "Open"))
        names += [("folder", "Show in folder"), ("more", "More")]
        out = []
        size = 26 if self.compact else 32
        x = card.right() - (10 if self.compact else 14)
        for name, tip in reversed(names):
            r = QRectF(x - size, card.center().y() - size / 2, size, size)
            out.insert(0, (name, tr(tip), self._m(card, r)))
            x -= size + 6
        return out

    def _paint_row(self, p: QPainter, opt, index):
        it: Item = index.data(ItemRole)
        if it is None:
            return
        c = self.c
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        if self.compact:
            self._paint_compact(p, opt, index, it)
            p.restore()
            return
        card = self._card(opt.rect)
        selected = bool(opt.state & QStyle.State_Selected)
        hovered = index.row() == self.hover_row
        bg = QColor(c["sel"] if selected else c["hover"] if hovered else c["panel"])
        border = QColor(c["accent"] if selected else c["border"])
        _rounded(p, card, 12, bg, QPen(border, 1))

        # File-type tile
        cat = it.category
        tile = QRectF(card.x() + 14, card.center().y() - 22, 44, 44)
        tc = QColor(TILE_COLORS.get(cat, TILE_COLORS["Other"]))
        tile_bg = QColor(tc)
        tile_bg.setAlpha(46)
        tile = self._m(card, tile)
        _rounded(p, tile, 11, tile_bg)
        p.drawPixmap(int(tile.center().x() - 11), int(tile.center().y() - 11),
                     self._icon(CATEGORY_ICON.get(cat, "file"), tc.name(), 22))

        buttons = self._buttons(opt.rect, it) if (hovered or selected) else []
        rtl = self._rtl()
        left = Qt.AlignAbsolute | (Qt.AlignRight if rtl else Qt.AlignLeft)
        # Lay out left-to-right, then mirror with _m() for Arabic.
        right_edge = (self._m(card, buttons[0][2]).left() - 12) if buttons else card.right() - 16
        text_x = card.x() + 14 + 44 + 14

        # Name
        f = QFont(opt.font)
        f.setPointSizeF(opt.font.pointSizeF() + 0.5)
        f.setWeight(QFont.DemiBold)
        p.setFont(f)
        p.setPen(QColor(c["text"]))
        status_w = 0 if buttons else 120
        name_rect = QRectF(text_x, card.y() + 12, right_edge - text_x - status_w, 20)
        p.drawText(self._m(card, name_rect), left | Qt.AlignVCenter,
                   QFontMetrics(f).elidedText(display_name(it), Qt.ElideMiddle, int(name_rect.width())))

        # Status pill (top right, hidden while buttons show)
        st_color = QColor({"completed": c["ok"], "failed": c["err"], "paused": c["warn"],
                           "downloading": c["accent"]}.get(it.status, c["muted"]))
        if not buttons:
            sf = QFont(opt.font)
            sf.setPointSizeF(opt.font.pointSizeF() - 1)
            sf.setWeight(QFont.DemiBold)
            p.setFont(sf)
            label = tr(STATUS_TEXT.get(it.status, it.status))
            tw = QFontMetrics(sf).horizontalAdvance(label) + 18
            pill = self._m(card, QRectF(card.right() - 16 - tw, card.y() + 12, tw, 20))
            pb = QColor(st_color)
            pb.setAlpha(38)
            _rounded(p, pill, 10, pb)
            p.setPen(st_color)
            p.drawText(pill, Qt.AlignCenter, label)

        # Progress bar
        bar = QRectF(text_x, card.y() + 38, right_edge - text_x, 6)
        _rounded(p, self._m(card, bar), 3, QColor(c["track"]))
        pct = self._shown_pct(it)
        if pct > 0:
            fill = self._m(card, QRectF(bar.x(), bar.y(), max(6.0, bar.width() * pct / 100), bar.height()))
            if it.status == "downloading":
                g = QLinearGradient(fill.topRight(), fill.topLeft()) if rtl else \
                    QLinearGradient(fill.topLeft(), fill.topRight())
                g.setColorAt(0, QColor("#4f8cff"))
                g.setColorAt(1, QColor("#7c4dff"))
                _rounded(p, fill, 3, QBrush(g))
                # A soft light sweeping along the bar shows the download is alive.
                import time as _t
                phase = (_t.monotonic() % 1.6) / 1.6
                sx = fill.left() + (fill.width() + 80) * phase - 40
                if rtl:
                    sx = fill.right() - (sx - fill.left())
                sh = QLinearGradient(sx - 40, 0, sx + 40, 0)
                sh.setColorAt(0, QColor(255, 255, 255, 0))
                sh.setColorAt(0.5, QColor(255, 255, 255, 90))
                sh.setColorAt(1, QColor(255, 255, 255, 0))
                p.save()
                p.setClipRect(fill)
                _rounded(p, fill, 3, QBrush(sh))
                p.restore()
            else:
                _rounded(p, fill, 3, st_color)

        # Detail line
        mf = QFont(opt.font)
        mf.setPointSizeF(opt.font.pointSizeF() - 1)
        p.setFont(mf)
        p.setPen(QColor(c["muted"]))
        p.drawText(self._m(card, QRectF(text_x, card.y() + 48, right_edge - text_x, 18)), left | Qt.AlignVCenter,
                   QFontMetrics(mf).elidedText(self.detail_line(it), Qt.ElideRight, int(right_edge - text_x)))

        # Inline buttons
        for name, _tip, r in buttons:
            hot = self.hover_btn == name and hovered
            _rounded(p, r, 9, QColor(c["panel2"] if not hot else c["accent"]),
                     QPen(QColor(c["border"]), 1) if not hot else Qt.NoPen)
            ic = "dots" if name == "more" else name
            p.drawPixmap(int(r.center().x() - 9), int(r.center().y() - 9),
                         self._icon(ic, "#ffffff" if hot else c["text"], 18))
        p.restore()

    @staticmethod
    def detail_line(it: Item) -> str:
        if it.status == "downloading":
            of = tr("{done} of {total}", done=fmt.size(it.downloaded), total=fmt.size(it.size))
            conns = tr("{n} peers", n=it.active_conns) if it.kind == "torrent" else \
                tr("{n} connections", n=it.active_conns)
            parts = [of if it.size > 0 else fmt.size(it.downloaded),
                     f"{it.percent:.0f}%" if it.size > 0 else "",
                     fmt.speed(it.speed), tr("{time} left", time=fmt.duration(it.eta)) if it.eta else "",
                     conns if it.active_conns > 1 else "",
                     tr_dynamic(it.note) if it.kind == "torrent" and it.active_conns <= 1 else ""]
        elif it.status == "completed":
            parts = [fmt.size(it.size), fmt.when(it.completed_at),
                     tr_dynamic(it.note) if it.note.startswith(("Video fixed", "Converted from", "Threat found",
                                                                "Scanning for viruses")) else "",
                     ("✓ " + tr("No threats found")) if getattr(it, "scan", "") == "clean" else ""]
        elif it.status == "failed" and it.link_expired:
            parts = [tr("{done} of {total}", done=fmt.size(it.downloaded), total=fmt.size(it.size))
                     if it.size > 0 else "", tr("Link expired: press ▶ to continue with a new link")]
        elif it.status == "failed":
            parts = [tr_dynamic(it.error)[:140] or tr("Failed")]
        elif it.status == "paused":
            parts = [tr("{done} of {total}", done=fmt.size(it.downloaded), total=fmt.size(it.size))
                     if it.size > 0 else tr("Not started yet"), tr("Paused")]
        else:
            parts = [tr(STATUS_TEXT.get(it.status, it.status)), tr_dynamic(it.note)]
        return "   ·   ".join(x for x in parts if x)

    def _editor_row(self, event, model, opt, index):
        it = index.data(ItemRole)
        if it is None:
            return False
        if self.compact and event.type() in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick) \
                and event.button() == Qt.LeftButton and self.check_rect(opt.rect).adjusted(-6, -8, 6, 8).contains(
                    event.position()):
            if event.type() == QEvent.MouseButtonPress:
                from PySide6.QtCore import QItemSelectionModel
                view = self.parent()
                view.selectionModel().select(index, QItemSelectionModel.Toggle | QItemSelectionModel.Rows)
                view.selectionModel().setCurrentIndex(index, QItemSelectionModel.NoUpdate)
            return True  # the checkbox adds/removes this row without touching the others
        if event.type() == QEvent.MouseMove:
            btn = ""
            for name, _tip, r in self._buttons(opt.rect, it):
                if r.contains(event.position()):
                    btn = name
            if btn != self.hover_btn:
                self.hover_btn = btn
                self.parent().viewport().update()
        if event.type() == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
            for name, _tip, r in self._buttons(opt.rect, it):
                if r.contains(event.position()):
                    self.action.emit(name, it)
                    return True
        if event.type() in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick):
            for _name, _tip, r in self._buttons(opt.rect, it):
                if r.contains(event.position()):
                    return True  # don't select / open when pressing an inline button
        return False

    def _help_row(self, event, view, opt, index):
        it = index.data(ItemRole)
        if it is not None:
            for _name, tip, r in self._buttons(opt.rect, it):
                if r.contains(QPointF(event.pos())):
                    from PySide6.QtWidgets import QToolTip
                    QToolTip.showText(event.globalPos(), tip, view)
                    return True
        return super().helpEvent(event, view, opt, index)


class SpeedGraph(QWidget):
    """Smooth area chart of download speed over the last minute."""

    def __init__(self, theme="dark", samples=120, show_axis=True):
        super().__init__()
        self.c = PALETTES[theme]
        self.data: deque = deque([0.0] * samples, maxlen=samples)
        self.show_axis = show_axis
        self.setMinimumHeight(40)

    def set_theme(self, theme):
        self.c = PALETTES[theme]
        self.update()

    def push(self, v: float):
        self.data.append(max(0.0, v))
        self.update()

    def set_data(self, values):
        self.data = deque(values, maxlen=self.data.maxlen)
        while len(self.data) < self.data.maxlen:
            self.data.appendleft(0.0)
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 4, -1, -2)
        peak = max(max(self.data), 1.0)
        n = len(self.data)
        pts = [QPointF(r.left() + r.width() * i / (n - 1), r.bottom() - r.height() * v / peak * 0.92)
               for i, v in enumerate(self.data)]
        path = QPainterPath(pts[0])
        for a, b in zip(pts, pts[1:]):  # smooth curve through the points
            mid = QPointF((a.x() + b.x()) / 2, (a.y() + b.y()) / 2)
            path.quadTo(a, mid)
        path.lineTo(pts[-1])
        area = QPainterPath(path)
        area.lineTo(r.right(), r.bottom())
        area.lineTo(r.left(), r.bottom())
        area.closeSubpath()
        g = QLinearGradient(0, r.top(), 0, r.bottom())
        top = QColor(self.c["accent"])
        top.setAlpha(110)
        bot = QColor(self.c["accent"])
        bot.setAlpha(0)
        g.setColorAt(0, top)
        g.setColorAt(1, bot)
        p.fillPath(area, g)
        p.setPen(QPen(QColor(self.c["accent"]), 2))
        p.drawPath(path)
        if self.show_axis and peak > 1:
            p.setPen(QColor(self.c["muted"]))
            f = p.font()
            f.setPointSizeF(7.5)
            p.setFont(f)
            p.drawText(QRectF(r.left() + 2, r.top(), 160, 14), Qt.AlignLeft, tr("peak {speed}", speed=fmt.speed(peak)))


class StatCard(QWidget):
    """A small dashboard card: caption, big value, optional sub text and graph."""

    def __init__(self, caption: str, theme="dark", graph=False):
        super().__init__(objectName="StatCard")
        self.setAttribute(Qt.WA_StyledBackground, True)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(2)
        self.caption = QLabel(caption.upper(), objectName="StatCaption")
        self.value = QLabel("—", objectName="StatValue")
        self.sub = QLabel("", objectName="Muted")
        lay.addWidget(self.caption)
        lay.addWidget(self.value)
        self.graph = None
        if graph:
            self.graph = SpeedGraph(theme, samples=120, show_axis=False)
            self.graph.setFixedHeight(30)
            lay.addWidget(self.graph)
        else:
            lay.addWidget(self.sub)
            lay.addStretch()
        self.setFixedHeight(96)

    def set(self, value: str, sub: str = ""):
        self.value.setText(value)
        self.sub.setText(sub)


class ListHeader(QWidget):
    """Column titles over the compact list: click one to sort by it, the box to select all."""

    sort_requested = Signal(str)   # column key
    select_all = Signal(bool)

    LABELS = {"name": "Name", "size": "Size", "speed": "Speed", "eta": "Time left", "status": "Status",
              "added": "Added"}

    def __init__(self, view, theme="dark"):
        super().__init__()
        self.view = view
        self.c = PALETTES[theme]
        self.sort_key, self.ascending = "added", False
        self.check_state = 0  # 0 none, 1 some, 2 all
        self.setFixedHeight(30)
        self.setMouseTracking(True)
        self._hover = ""

    def set_theme(self, theme):
        self.c = PALETTES[theme]
        self.update()

    def set_sort(self, key: str, ascending: bool):
        self.sort_key, self.ascending = key, ascending
        self.update()

    def set_check_state(self, st: int):
        if st != self.check_state:
            self.check_state = st
            self.update()

    def _geom(self):
        vp = self.view.viewport()
        x0 = vp.mapTo(self.window(), vp.rect().topLeft()).x() - self.mapTo(self.window(), self.rect().topLeft()).x()
        card = QRectF(x0 + 2, 0, vp.width() - 6, self.height())
        return card, CardDelegate.columns(card.width())

    def _rect(self, card, x, w):
        return CardDelegate._m(card, QRectF(card.x() + x, 0, w, self.height()))

    def _hit(self, pos) -> str:
        card, cols = self._geom()
        for k, x, w in cols:
            if k != "icon" and self._rect(card, x, w).adjusted(-4, 0, 4, 0).contains(QPointF(pos)):
                return k
        return ""

    def mouseMoveEvent(self, e):
        h = self._hit(e.position())
        if h != self._hover:
            self._hover = h
            self.setCursor(Qt.PointingHandCursor if h else Qt.ArrowCursor)
            self.update()

    def leaveEvent(self, e):
        self._hover = ""
        self.update()

    def mousePressEvent(self, e):
        k = self._hit(e.position())
        if k == "check":
            self.select_all.emit(self.check_state != 2)
        elif k:
            self.sort_requested.emit(k)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c = self.c
        card, cols = self._geom()
        rtl = CardDelegate._rtl()
        f = QFont(self.font())
        f.setPointSizeF(self.font().pointSizeF() - 1)
        f.setWeight(QFont.DemiBold)
        p.setFont(f)
        p.setPen(QPen(QColor(c["border"]), 1))
        p.drawLine(QPointF(card.left() + 8, self.height() - 1), QPointF(card.right() - 8, self.height() - 1))
        for k, x, w in cols:
            r = self._rect(card, x, w)
            if k == "check":
                cb = QRectF(r.x(), self.height() / 2 - 9, 18, 18)
                if self.check_state:
                    _rounded(p, cb, 5, QColor(c["accent"]))
                    p.setPen(QPen(QColor("#ffffff"), 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                    ctr = cb.center()
                    if self.check_state == 2:
                        p.drawPolyline([ctr + QPointF(-4.5, 0.5), ctr + QPointF(-1.2, 3.8), ctr + QPointF(4.5, -3.2)])
                    else:
                        p.drawLine(ctr + QPointF(-4, 0), ctr + QPointF(4, 0))
                else:
                    _rounded(p, cb.adjusted(0.5, 0.5, -0.5, -0.5), 5, Qt.NoBrush,
                             QPen(QColor(c["muted"] if self._hover == "check" else c["border"]), 1.4))
                p.setFont(f)
                continue
            if k == "icon":
                continue
            label = tr(self.LABELS[k])
            active = k == self.sort_key
            if active:
                label += "  ▲" if self.ascending else "  ▼"
            p.setPen(QColor(c["text"] if active or self._hover == k else c["muted"]))
            if k == "name":
                al = Qt.AlignAbsolute | Qt.AlignVCenter | (Qt.AlignRight if rtl else Qt.AlignLeft)
            else:
                al = Qt.AlignAbsolute | Qt.AlignVCenter | (Qt.AlignLeft if rtl else Qt.AlignRight)
                r = r.adjusted(8, 0, 0, 0) if rtl else r.adjusted(0, 0, -8, 0)
            p.drawText(r, al, label)
