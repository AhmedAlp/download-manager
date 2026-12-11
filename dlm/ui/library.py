"""Media library: all downloaded videos and songs, a built-in player, and "continue where you stopped"."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QRect, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QFont, QPainter
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QMenu, QPushButton, QSplitter,
                               QStyle, QStyledItemDelegate, QVBoxLayout, QWidget)

from ..core.library import Library, MediaEntry, _key
from . import format as fmt
from .i18n import tr
from .player import Player, clock
from .theme import PALETTES, app_icon, icon

ROLE = Qt.UserRole + 7
SAVE_EVERY_MS = 5000


class _EntryDelegate(QStyledItemDelegate):
    def __init__(self, theme: str, parent=None):
        super().__init__(parent)
        self.c = PALETTES.get(theme, PALETTES["dark"])

    def sizeHint(self, option, index):
        return QSize(option.rect.width(), 58)

    def paint(self, p: QPainter, option, index):
        e: MediaEntry = index.data(ROLE)
        if e is None:
            return super().paint(p, option, index)
        c = self.c
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        r = option.rect.adjusted(4, 2, -4, -2)
        if option.state & QStyle.State_Selected:
            p.setBrush(QColor(c["sel"]))
        elif option.state & QStyle.State_MouseOver:
            p.setBrush(QColor(c["hover"]))
        else:
            p.setBrush(Qt.NoBrush)
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(r, 8, 8)
        rtl = option.direction == Qt.RightToLeft
        ic_rect = QRect(r.right() - 34, r.top() + 12, 24, 24) if rtl else QRect(r.left() + 10, r.top() + 12, 24, 24)
        icon("video" if e.kind == "video" else "music", c["accent"] if e.started else c["muted"], 24).paint(p, ic_rect)
        text_r = r.adjusted(10, 7, -44, 0) if rtl else r.adjusted(44, 7, -10, 0)
        f = QFont(option.font)
        f.setWeight(QFont.DemiBold if not e.finished else QFont.Normal)
        p.setFont(f)
        p.setPen(QColor(c["text"] if not e.finished else c["muted"]))
        align = (Qt.AlignRight if rtl else Qt.AlignLeft) | Qt.AlignTop
        p.drawText(text_r, align, p.fontMetrics().elidedText(e.title, Qt.ElideRight, text_r.width()))
        f.setWeight(QFont.Normal)
        f.setPointSizeF(max(7.0, option.font.pointSizeF() - 1.5))
        p.setFont(f)
        p.setPen(QColor(c["muted"]))
        bits = [fmt.size(e.size)]
        if e.finished:
            bits.append(tr("Watched") if e.kind == "video" else tr("Played"))
        elif e.started and e.duration:
            bits.append(tr("{left} left", left=clock(int((e.duration - e.position) * 1000))))
        elif e.duration:
            bits.append(clock(int(e.duration * 1000)))
        bits.append(fmt.when(e.added))
        p.drawText(text_r.adjusted(0, 20, 0, 0), align, "  ·  ".join(b for b in bits if b))
        if e.progress > 0:
            bar = QRect(text_r.left(), r.bottom() - 7, text_r.width(), 3)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(c["track"]))
            p.drawRoundedRect(bar, 1.5, 1.5)
            done = QRect(bar)
            done.setWidth(max(3, int(bar.width() * e.progress)))
            if rtl:
                done.moveRight(bar.right())
            p.setBrush(QColor(c["ok"] if e.finished else c["accent"]))
            p.drawRoundedRect(done, 1.5, 1.5)
        p.restore()


class LibraryWindow(QWidget):
    """Non-modal window; the main window keeps one and shows it again."""

    def __init__(self, manager, parent=None):
        super().__init__(parent, Qt.Window)
        self.m = manager
        self.lib = Library(manager.db_path.parent / "library.json")
        self.c = PALETTES[manager.settings.theme]
        self.setWindowTitle(tr("Barq media library"))
        self.setWindowIcon(app_icon())
        self.resize(1200, 720)
        self.current: MediaEntry | None = None
        self._entries: list[MediaEntry] = []

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        split = QSplitter(Qt.Horizontal)
        root.addWidget(split)

        # Left: list
        left = QWidget(objectName="Sidebar")
        lv = QVBoxLayout(left)
        lv.setContentsMargins(12, 14, 12, 12)
        lv.setSpacing(8)
        head = QHBoxLayout()
        title = QLabel(tr("Library"), objectName="AppTitle")
        head.addWidget(title)
        head.addStretch()
        self.add_folder_btn = QPushButton(objectName="Icon")
        self.add_folder_btn.setFixedSize(32, 32)
        self.add_folder_btn.setToolTip(tr("Also show videos and music from another folder…"))
        self.add_folder_btn.setIcon(icon("folder", self.c["text"], 18))
        self.add_folder_btn.clicked.connect(self._folders_menu)
        head.addWidget(self.add_folder_btn)
        refresh = QPushButton(objectName="Icon")
        refresh.setFixedSize(32, 32)
        refresh.setToolTip(tr("Refresh"))
        refresh.setIcon(icon("refresh", self.c["text"], 18))
        refresh.clicked.connect(self.reload)
        head.addWidget(refresh)
        lv.addLayout(head)
        self.search = QLineEdit(objectName="Search")
        self.search.setPlaceholderText(tr("Search videos and music"))
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._fill)
        lv.addWidget(self.search)
        frow = QHBoxLayout()
        self.kind = QComboBox()
        for label, key in ((tr("Everything"), ""), (tr("Videos"), "video"), (tr("Audio"), "audio"),
                           (tr("Continue watching"), "started"), (tr("Not watched yet"), "new")):
            self.kind.addItem(label, key)
        self.kind.currentIndexChanged.connect(self._fill)
        frow.addWidget(self.kind, 1)
        self.sort = QComboBox()
        for label, key in ((tr("Newest first"), "added"), (tr("Recently played"), "played"), (tr("Name"), "name")):
            self.sort.addItem(label, key)
        self.sort.currentIndexChanged.connect(self._fill)
        frow.addWidget(self.sort, 1)
        lv.addLayout(frow)
        self.list = QListWidget()
        self.list.setItemDelegate(_EntryDelegate(manager.settings.theme, self.list))
        self.list.setMouseTracking(True)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.list.setStyleSheet("QListWidget { background: transparent; border: none; outline: 0; }")
        self.list.itemActivated.connect(lambda li: self.play(li.data(ROLE)))
        self.list.itemDoubleClicked.connect(lambda li: self.play(li.data(ROLE)))
        self.list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._menu)
        lv.addWidget(self.list, 1)
        self.count = QLabel("", objectName="Muted")
        lv.addWidget(self.count)
        left.setMinimumWidth(330)
        split.addWidget(left)

        # Right: player
        right = QWidget(objectName="Content")
        rv = QVBoxLayout(right)
        rv.setContentsMargins(16, 14, 16, 12)
        rv.setSpacing(8)
        self.now = QLabel(tr("Pick something to play"), objectName="Big")
        self.now.setWordWrap(True)
        rv.addWidget(self.now)
        self.resume_bar = QWidget(objectName="Banner")
        self.resume_bar.setAttribute(Qt.WA_StyledBackground, True)
        rb = QHBoxLayout(self.resume_bar)
        rb.setContentsMargins(12, 6, 6, 6)
        self.resume_text = QLabel("")
        rb.addWidget(self.resume_text, 1)
        over = QPushButton(tr("Start over"))
        over.clicked.connect(self._start_over)
        rb.addWidget(over)
        self.resume_bar.setVisible(False)
        rv.addWidget(self.resume_bar)
        self.player = Player(manager.settings.theme, self)
        self.player.prev_btn.setVisible(True)
        self.player.next_btn.setVisible(True)
        self.player.prev_requested = lambda: self._step(-1)
        self.player.next_requested = lambda: self._step(1)
        self.player.ended.connect(self._ended)
        self.player.duration_changed.connect(lambda _d: self._remember())
        rv.addWidget(self.player, 1)
        tools = QHBoxLayout()
        self.autonext = QCheckBox(tr("Play the next one automatically"))
        self.autonext.setChecked(True)
        tools.addWidget(self.autonext)
        tools.addStretch()
        self.clip_btn = QPushButton(tr("Cut a clip / GIF…"))
        self.clip_btn.setIcon(icon("scissors", self.c["text"], 16))
        self.clip_btn.clicked.connect(self._clip)
        self.folder_btn = QPushButton(tr("Show in folder"))
        self.folder_btn.setIcon(icon("folder", self.c["text"], 16))
        self.folder_btn.clicked.connect(lambda: self.current and _reveal(self.current.path))
        for b in (self.clip_btn, self.folder_btn):
            b.setEnabled(False)
            tools.addWidget(b)
        rv.addLayout(tools)
        split.addWidget(right)
        split.setStretchFactor(1, 1)
        split.setSizes([380, 820])

        self._save_timer = QTimer(self, interval=SAVE_EVERY_MS, timeout=self._remember)
        self._save_timer.start()
        self._resume_hide = QTimer(self, singleShot=True, interval=8000,
                                   timeout=lambda: self.resume_bar.setVisible(False))
        self.reload()

    # --------------------------------------------------------------- listing
    def reload(self):
        s = self.m.settings
        dirs = [os.path.join(s.download_dir, "Video"), os.path.join(s.download_dir, "Music"),
                os.path.join(s.download_dir, "Followed")]
        self._entries = self.lib.entries(self.m, dirs)
        self._fill()

    def _fill(self, *_):
        text = self.search.text().strip().lower()
        kind = self.kind.currentData()
        rows = [e for e in self._entries if not text or text in e.title.lower()]
        if kind in ("video", "audio"):
            rows = [e for e in rows if e.kind == kind]
        elif kind == "started":
            rows = Library.continue_watching(rows, limit=500)
        elif kind == "new":
            rows = [e for e in rows if not e.last_played]
        order = self.sort.currentData()
        if order == "played" and kind != "started":
            rows.sort(key=lambda e: -e.last_played)
        elif order == "name":
            rows.sort(key=lambda e: e.title.lower())
        cur = self.current.path if self.current else None
        self.list.clear()
        for e in rows:
            li = QListWidgetItem(e.title)
            li.setData(ROLE, e)
            li.setToolTip(e.path)
            self.list.addItem(li)
            if e.path == cur:
                self.list.setCurrentItem(li)
        self.count.setText(tr("{n} files", n=len(rows)) if rows else
                           tr("No videos or music yet. Finished downloads show up here."))

    def _entry_for(self, path: str) -> MediaEntry | None:
        return next((e for e in self._entries if e.path == path), None)

    # --------------------------------------------------------------- playing
    def open_path(self, path: str):
        """Play a file (from the download list's "Play in Barq")."""
        e = self._entry_for(path)
        if e is None:
            self.reload()
            e = self._entry_for(path)
        if e is None and os.path.exists(path):
            from ..core.library import media_kind
            e = MediaEntry(path=path, title=Path(path).stem, kind=media_kind(path) or "video",
                           size=os.path.getsize(path), added=os.path.getmtime(path))
            self._entries.insert(0, e)
            self._fill()
        if e:
            self.play(e)

    def play(self, e: MediaEntry | None):
        if e is None:
            return
        self._remember()
        if not os.path.exists(e.path):
            self.player.show_message(tr("This file was moved or deleted."))
            return
        self.current = e
        start = self.lib.position(e.path)
        start = max(0.0, start - 2) if start > 5 else 0.0  # back up a little, so you know where you are
        self.now.setText(e.title)
        self.player.load(e.path, int(start * 1000))
        self.clip_btn.setEnabled(True)
        self.folder_btn.setEnabled(True)
        if start:
            self.resume_text.setText(tr("Continuing where you stopped ({time})", time=clock(int(start * 1000))))
            self.resume_bar.setVisible(True)
            self._resume_hide.start()
        else:
            self.resume_bar.setVisible(False)
        for i in range(self.list.count()):
            if self.list.item(i).data(ROLE) is e:
                self.list.setCurrentRow(i)
                break

    def _start_over(self):
        self.player.set_position(0)
        self.resume_bar.setVisible(False)

    def _remember(self):
        e = self.current
        if not e or not self.player.path:
            return
        pos, dur = self.player.position() / 1000, self.player.duration() / 1000
        if dur <= 0:
            return
        if abs(pos - e.position) < 1 and abs(dur - e.duration) < 1:
            return
        self.lib.remember(e.path, pos, dur)
        p = self.lib.positions.get(_key(e.path), {})
        e.position, e.duration = p.get("pos", pos), dur
        e.finished, e.last_played = bool(p.get("finished")), p.get("at", e.last_played)
        self.list.viewport().update()

    def _ended(self):
        e = self.current
        if e and self.player.duration():
            d = self.player.duration() / 1000
            self.lib.remember(e.path, d, d)
            e.position, e.duration, e.finished = 0.0, d, True
            self.list.viewport().update()
        if self.autonext.isChecked():
            QTimer.singleShot(600, lambda: self._step(1))

    def _step(self, delta: int):
        n = self.list.count()
        if not n:
            return
        row = self.list.currentRow()
        row = (row + delta) if row >= 0 else 0
        if 0 <= row < n:
            self.play(self.list.item(row).data(ROLE))

    # ----------------------------------------------------------------- extras
    def _clip(self):
        e = self.current
        if not e:
            return
        from .clip import ClipDialog
        pos = self.player.position()
        self.player.player.pause()
        item_id = next((i.id for i in self.m.items.values() if i.dest == e.path), None)
        ClipDialog(self.m, e.path, item_id, self, start_ms=pos).exec()

    def _menu(self, pos):
        li = self.list.itemAt(pos)
        if not li:
            return
        e: MediaEntry = li.data(ROLE)
        m = QMenu(self)
        m.addAction(icon("play", self.c["text"], 16), tr("Play"), lambda: self.play(e))
        if e.position or e.finished:
            m.addAction(tr("Play from the start"), lambda: (self.play(e), self.player.set_position(0)))
            m.addAction(tr("Mark as not watched"), lambda: self._forget(e))
        m.addAction(icon("scissors", self.c["text"], 16), tr("Cut a clip / GIF…"),
                    lambda: (self.play(e), self._clip()))
        m.addAction(icon("folder", self.c["text"], 16), tr("Show in folder"), lambda: _reveal(e.path))
        m.addAction(tr("Open with another player"),
                    lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(e.path)))
        m.exec(self.list.viewport().mapToGlobal(pos))

    def _forget(self, e: MediaEntry):
        self.lib.forget(e.path)
        e.position, e.finished, e.last_played = 0.0, False, 0.0
        self.list.viewport().update()

    def _folders_menu(self):
        m = QMenu(self)
        m.addAction(tr("Add a folder…"), self._add_folder)
        if self.lib.folders:
            m.addSeparator()
            for f in self.lib.folders:
                m.addAction(tr("Stop showing {folder}", folder=f), lambda f=f: (self.lib.remove_folder(f), self.reload()))
        m.exec(self.add_folder_btn.mapToGlobal(self.add_folder_btn.rect().bottomLeft()))

    def _add_folder(self):
        d = QFileDialog.getExistingDirectory(self, tr("Choose folder"), self.m.settings.download_dir)
        if d:
            self.lib.add_folder(d)
            self.reload()

    def closeEvent(self, e):
        self._remember()
        self.player.player.pause()
        super().closeEvent(e)

    def shutdown(self):
        self._remember()
        self.player.release()


def _reveal(path: str):
    p = Path(path)
    if sys.platform == "win32" and p.exists():
        subprocess.Popen(["explorer", "/select,", str(p)])
    else:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(p.parent)))
