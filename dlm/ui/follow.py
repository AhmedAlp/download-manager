"""Auto-follow screens: the list of followed channels/feeds, and the follow / edit form."""
from __future__ import annotations

import os
import time

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QFormLayout, QHBoxLayout,
                               QHeaderView, QLabel, QLineEdit, QMessageBox, QPushButton, QSpinBox,
                               QTableWidget, QTableWidgetItem, QVBoxLayout)

from ..core.follow import Follow, FollowError
from . import format as fmt
from .dialogs import folder_row
from .i18n import tr, tr_dynamic
from .theme import PALETTES, icon

def _tr(text: str) -> str:
    """Marks a text for translation (translated where it's shown)."""
    return text


INTERVALS = ((15, _tr("Every 15 minutes")), (30, _tr("Every 30 minutes")), (60, _tr("Every hour")), (180, _tr("Every 3 hours")),
             (360, _tr("Every 6 hours")), (720, _tr("Every 12 hours")), (1440, _tr("Once a day")))
QUALITIES = ((-1, _tr("Same as settings")), (0, _tr("Best available")), (2160, _tr("4K (2160p)")), (1080, _tr("1080p")),
             (720, _tr("720p")), (480, _tr("480p")))


class _Signals(QObject):
    changed = Signal(object)


def kind_label(f: Follow) -> str:
    return {"youtube": tr("YouTube"), "feed": tr("Podcast / RSS"), "site": tr("Channel page")}.get(f.kind, tr("New"))


def rules_text(f: Follow) -> str:
    bits = [tr("Audio only") if f.audio_only else tr("Video")]
    if f.keep_last:
        bits.append(tr("keeps newest {n}", n=f.keep_last))
    if f.max_age_days:
        bits.append(tr("last {n} days", n=f.max_age_days))
    bits.append(next((tr(t) for m, t in INTERVALS if m == f.interval), tr("Every {n} minutes", n=f.interval)))
    return "  ·  ".join(bits)


class FollowEditDialog(QDialog):
    def __init__(self, follower, follow: Follow | None = None, parent=None, url: str = ""):
        super().__init__(parent)
        self.fol, self.f = follower, follow
        new = follow is None
        self.setWindowTitle(tr("Follow a channel or feed") if new else tr("Edit follow"))
        self.setMinimumWidth(560)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(12)
        intro = QLabel(tr("Barq checks it while it's running and downloads new uploads by themselves. "
                          "Works with YouTube channels and playlists, podcasts, RSS feeds and channel pages "
                          "on most video sites."), objectName="Muted")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        form.setVerticalSpacing(10)
        f = follow or Follow(url=url)
        self.url = QLineEdit(f.url)
        self.url.setPlaceholderText(tr("e.g. https://www.youtube.com/@channel, a playlist or a podcast feed"))
        self.url.setReadOnly(not new)
        form.addRow(tr("Link"), self.url)
        self.name = QLineEdit(f.name)
        self.name.setPlaceholderText(tr("Automatic (the channel's name)"))
        form.addRow(tr("Name"), self.name)
        self.what = QComboBox()
        self.what.addItem(tr("Video"), False)
        self.what.addItem(tr("Audio only (MP3)"), True)
        self.what.setCurrentIndex(1 if f.audio_only else 0)
        self.quality = QComboBox()
        for h, label in QUALITIES:
            self.quality.addItem(tr(label), h)
        self.quality.setCurrentIndex(max(0, self.quality.findData(f.max_height)))
        row = QHBoxLayout()
        row.addWidget(self.what)
        row.addWidget(QLabel(tr("Quality")))
        row.addWidget(self.quality, 1)
        self.what.currentIndexChanged.connect(lambda: self.quality.setEnabled(not self.what.currentData()))
        self.quality.setEnabled(not f.audio_only)
        form.addRow(tr("Download"), row)
        self.folder = QLineEdit(f.folder)
        self.folder.setPlaceholderText(tr("Automatic: {folder}", folder=os.path.join(
            follower.m.settings.download_dir, "Followed", tr("<name>"))))
        form.addRow(tr("Folder"), folder_row(self, self.folder))
        self.interval = QComboBox()
        for m, label in INTERVALS:
            self.interval.addItem(tr(label), m)
        self.interval.setCurrentIndex(max(0, self.interval.findData(f.interval)))
        form.addRow(tr("Check"), self.interval)
        lay.addLayout(form)

        lay.addWidget(QLabel(tr("LIMITS"), objectName="SectionTitle"))
        lim = QFormLayout()
        lim.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.backfill = QSpinBox()
        self.backfill.setRange(0, 50)
        self.backfill.setValue(f.backfill)
        self.backfill.setSpecialValueText(tr("None, only new uploads"))
        self.backfill.setSuffix(tr(" newest"))
        if new:
            lim.addRow(tr("Right now, also get"), self.backfill)
        self.max_age = QSpinBox()
        self.max_age.setRange(0, 3650)
        self.max_age.setValue(f.max_age_days)
        self.max_age.setSpecialValueText(tr("No limit"))
        self.max_age.setSuffix(tr(" days"))
        lim.addRow(tr("Skip uploads older than"), self.max_age)
        self.keep = QSpinBox()
        self.keep.setRange(0, 1000)
        self.keep.setValue(f.keep_last)
        self.keep.setSpecialValueText(tr("Keep everything"))
        self.keep.setSuffix(tr(" newest files"))
        lim.addRow(tr("Keep only the"), self.keep)
        lay.addLayout(lim)
        note = QLabel(tr("With a keep limit, older files from this follow go to the Recycle Bin."), objectName="Muted")
        note.setWordWrap(True)
        lay.addWidget(note)
        self.enabled = QCheckBox(tr("Check for new uploads"))
        self.enabled.setChecked(f.enabled)
        if not new:
            lay.addWidget(self.enabled)
        self.err = QLabel("")
        self.err.setStyleSheet(f"color:{PALETTES[follower.m.settings.theme]['err']};")
        self.err.setWordWrap(True)
        self.err.setVisible(False)
        lay.addWidget(self.err)
        btns = QHBoxLayout()
        btns.addStretch()
        cancel = QPushButton(tr("Cancel"))
        cancel.clicked.connect(self.reject)
        ok = QPushButton(tr("  Follow") if new else tr("Save"), objectName="Primary")
        ok.setIcon(icon("rss", "#ffffff", 16))
        ok.setDefault(True)
        ok.clicked.connect(self._ok)
        btns.addWidget(cancel)
        btns.addWidget(ok)
        lay.addLayout(btns)

    def _ok(self):
        url = self.url.text().strip()
        if not url.lower().startswith(("http://", "https://")):
            self.err.setText(tr("Please enter a valid link starting with http:// or https://"))
            self.err.setVisible(True)
            return
        f = self.f or Follow(url=url)
        f.name = self.name.text().strip() or f.name
        f.audio_only = bool(self.what.currentData())
        f.max_height = self.quality.currentData()
        f.folder = self.folder.text().strip()
        f.interval = self.interval.currentData()
        f.max_age_days = self.max_age.value()
        f.keep_last = self.keep.value()
        if self.f is None:
            f.backfill = self.backfill.value()
            try:
                self.fol.add(f)
            except FollowError as e:
                self.err.setText(tr_dynamic(str(e)))
                self.err.setVisible(True)
                return
        else:
            f.enabled = self.enabled.isChecked()
            self.fol.update(f)
        self.accept()


class FollowsDialog(QDialog):
    COLS = (_tr("Name"), _tr("Type"), _tr("Rules"), _tr("Last checked"), _tr("Status"))

    def __init__(self, follower, parent=None):
        super().__init__(parent)
        self.fol = follower
        self.c = PALETTES[follower.m.settings.theme]
        self.setWindowTitle(tr("Auto-follow"))
        self.resize(940, 460)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 14)
        lay.setSpacing(10)
        head = QHBoxLayout()
        t = QLabel(tr("Followed channels and feeds"), objectName="Big")
        head.addWidget(t)
        head.addStretch()
        add = QPushButton(tr("  Follow new…"), objectName="Primary")
        add.setIcon(icon("plus", "#ffffff", 16))
        add.clicked.connect(lambda: self.add())
        head.addWidget(add)
        lay.addLayout(head)
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels([tr(c) for c in self.COLS])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setShowGrid(False)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.Stretch)
        for i in range(1, len(self.COLS)):
            hh.setSectionResizeMode(i, QHeaderView.ResizeToContents)
        self.table.itemSelectionChanged.connect(self._update_buttons)
        self.table.itemDoubleClicked.connect(lambda *_: self.edit())
        lay.addWidget(self.table, 1)
        self.empty = QLabel(tr("Nothing followed yet. Press “Follow new…” and paste a YouTube channel, playlist, "
                               "podcast or RSS link."), objectName="Muted")
        self.empty.setWordWrap(True)
        lay.addWidget(self.empty)
        btns = QHBoxLayout()
        self.b_check = QPushButton(tr("Check now"))
        self.b_check.setIcon(icon("refresh", self.c["text"], 16))
        self.b_check.clicked.connect(self.check)
        self.b_pause = QPushButton(tr("Pause"))
        self.b_pause.clicked.connect(self.toggle)
        self.b_edit = QPushButton(tr("Edit…"))
        self.b_edit.clicked.connect(self.edit)
        self.b_folder = QPushButton(tr("Open folder"))
        self.b_folder.setIcon(icon("folder", self.c["text"], 16))
        self.b_folder.clicked.connect(self.open_folder)
        self.b_remove = QPushButton(tr("Unfollow"))
        self.b_remove.setIcon(icon("trash", self.c["err"], 16))
        self.b_remove.clicked.connect(self.remove)
        for b in (self.b_check, self.b_pause, self.b_edit, self.b_folder):
            btns.addWidget(b)
        btns.addStretch()
        btns.addWidget(self.b_remove)
        close = QPushButton(tr("Close"))
        close.clicked.connect(self.accept)
        btns.addWidget(close)
        lay.addLayout(btns)

        self.sig = _Signals()
        self.sig.changed.connect(lambda _f: self.fill())
        self._listener = lambda f: self.sig.changed.emit(f)
        follower.listeners.append(self._listener)
        self._tick = QTimer(self, interval=30000, timeout=self.fill)  # "x minutes ago" stays right
        self._tick.start()
        self.fill()

    def done(self, r):
        if self._listener in self.fol.listeners:
            self.fol.listeners.remove(self._listener)
        super().done(r)

    # -------------------------------------------------------------- table
    def selected(self) -> Follow | None:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return None
        return self.fol.store.get(self.table.item(rows[0].row(), 0).data(Qt.UserRole))

    def fill(self):
        cur = self.selected()
        self.table.setRowCount(0)
        for f in self.fol.follows:
            r = self.table.rowCount()
            self.table.insertRow(r)
            if self.fol.is_checking(f.id):
                status = tr("Checking…")
            elif f.last_error:
                status = tr("Problem: {error}", error=tr_dynamic(f.last_error)[:90])
            elif not f.enabled:
                status = tr("Paused")
            elif f.last_new:
                status = tr("New upload {when}", when=fmt.when(f.last_new))
            else:
                status = tr("Waiting for new uploads")
            checked = tr("Never") if not f.last_check else _ago(f.last_check)
            cells = (f.name or f.url, kind_label(f), rules_text(f), checked, status)
            for col, text in enumerate(cells):
                it = QTableWidgetItem(text)
                if col == 0:
                    it.setData(Qt.UserRole, f.id)
                    it.setToolTip(f.url)
                    it.setIcon(icon("rss", self.c["accent"] if f.enabled else self.c["muted"], 16))
                if col == 4:
                    it.setToolTip(f.last_error or text)
                self.table.setItem(r, col, it)
            if cur and cur.id == f.id:
                self.table.selectRow(r)
        has = bool(self.fol.follows)
        self.table.setVisible(has)
        self.empty.setVisible(not has)
        self._update_buttons()

    def _update_buttons(self):
        f = self.selected()
        for b in (self.b_check, self.b_pause, self.b_edit, self.b_folder, self.b_remove):
            b.setEnabled(f is not None)
        if f:
            self.b_pause.setText(tr("Pause") if f.enabled else tr("Resume"))
            self.b_check.setEnabled(not self.fol.is_checking(f.id))

    # ------------------------------------------------------------ actions
    def add(self, url: str = ""):
        if FollowEditDialog(self.fol, None, self, url).exec():
            self.fill()

    def edit(self):
        f = self.selected()
        if f and FollowEditDialog(self.fol, f, self).exec():
            self.fill()

    def check(self):
        f = self.selected()
        if f:
            self.fol.check_now(f.id)

    def toggle(self):
        f = self.selected()
        if f:
            f.enabled = not f.enabled
            self.fol.update(f)
            self.fill()

    def open_folder(self):
        f = self.selected()
        if f:
            d = self.fol.folder_for(f)
            os.makedirs(d, exist_ok=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(d))

    def remove(self):
        f = self.selected()
        if not f:
            return
        if QMessageBox.question(self, tr("Unfollow"), tr("Stop following “{name}”? Files already downloaded stay.",
                                                         name=f.name or f.url)) == QMessageBox.Yes:
            self.fol.remove(f.id)
            self.fill()


def _ago(ts: float) -> str:
    mins = int((time.time() - ts) // 60)
    if mins < 1:
        return tr("Just now")
    if mins < 60:
        return tr("{n} min ago", n=mins)
    if mins < 24 * 60:
        return tr("{n} h ago", n=mins // 60)
    return fmt.when(ts)
