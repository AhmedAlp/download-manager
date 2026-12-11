"""Custom-painted widgets for the modern look: download cards, speed graphs, stat cards."""
from __future__ import annotations

from collections import deque

from PySide6.QtCore import QEvent, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (QBrush, QColor, QFont, QFontMetrics, QLinearGradient, QPainter, QPainterPath, QPen)
from PySide6.QtWidgets import QLabel, QStyle, QStyledItemDelegate, QVBoxLayout, QWidget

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


def _rounded(p: QPainter, r: QRectF, radius: float, brush, pen=Qt.NoPen):
    p.setPen(pen)
    p.setBrush(brush)
    p.drawRoundedRect(r, radius, radius)


class CardDelegate(QStyledItemDelegate):
    """Paints each download as a card: type tile, name, progress bar, status line, and inline buttons.

    Inline buttons are drawn on hover; clicks on them are reported through ``action`` (name, item).
    """

    action = Signal(str, object)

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

    def sizeHint(self, opt, index):
        return QSize(opt.rect.width(), ROW_H)

    # Geometry shared by paint() and editorEvent()
    @staticmethod
    def _card(rect: QRect) -> QRectF:
        return QRectF(rect).adjusted(2, 3, -4, -3)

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
        x = card.right() - 14
        for name, tip in reversed(names):
            r = QRectF(x - 32, card.center().y() - 16, 32, 32)
            out.insert(0, (name, tr(tip), self._m(card, r)))
            x -= 38
        return out

    def paint(self, p: QPainter, opt, index):
        it: Item = index.data(ItemRole)
        if it is None:
            return
        c = self.c
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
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
        pct = shown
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

    def editorEvent(self, event, model, opt, index):
        it = index.data(ItemRole)
        if it is None:
            return False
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

    def helpEvent(self, event, view, opt, index):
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
