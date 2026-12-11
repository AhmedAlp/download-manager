"""Clip cutter screens: cut part of a finished video/song or make a GIF (ClipDialog), and the
"only download a part" option of the new-download popup (ClipOptions)."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QDialog, QGridLayout, QHBoxLayout, QLabel,
                               QLineEdit, QPushButton, QRadioButton, QSpinBox, QVBoxLayout, QWidget)

from ..core.library import media_kind
from ..postprocess.clip import fmt_time, parse_time
from .i18n import tr
from .player import Player
from .theme import PALETTES, icon

GIF_WIDTHS = (240, 320, 480, 640, 800)


def _read_time(edit: QLineEdit) -> float | None:
    try:
        return parse_time(edit.text())
    except ValueError:
        return None


class ClipDialog(QDialog):
    """Pick a part of a file with the player, then save it as a clip or a GIF."""

    def __init__(self, manager, path: str, item_id: str | None = None, parent=None, start_ms: int = 0):
        super().__init__(parent)
        self.m, self.path, self.item_id = manager, path, item_id
        self.c = PALETTES[manager.settings.theme]
        self.is_video = media_kind(path) == "video"
        self.setWindowTitle(tr("Cut a clip: {name}", name=Path(path).name))
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.resize(900, 680 if self.is_video else 420)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        self.player = Player(manager.settings.theme, self, show_speed=False)
        if not self.is_video:
            self.player.stage.setMinimumHeight(120)
        lay.addWidget(self.player, 1)
        self.player.duration_changed.connect(self._got_duration)

        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(8)
        self.start = QLineEdit("0:00")
        self.end = QLineEdit("")
        for row, (label, edit, which) in enumerate(((tr("Start"), self.start, "start"),
                                                     (tr("End"), self.end, "end"))):
            grid.addWidget(QLabel(label), row, 0)
            edit.setPlaceholderText(tr("e.g. 1:23 or 1:23.5"))
            edit.setMaximumWidth(140)
            edit.textChanged.connect(self._update)
            grid.addWidget(edit, row, 1)
            b = QPushButton(tr("Set to current spot"))
            b.setIcon(icon("clock", self.c["text"], 16))
            b.clicked.connect(lambda _=False, w=which: self._set_here(w))
            grid.addWidget(b, row, 2)
        self.length = QLabel("", objectName="Muted")
        grid.addWidget(self.length, 0, 3)
        self.preview_btn = QPushButton(tr("Play this part"))
        self.preview_btn.setIcon(icon("play", self.c["text"], 16))
        self.preview_btn.clicked.connect(self._preview)
        grid.addWidget(self.preview_btn, 1, 3)
        grid.setColumnStretch(4, 1)
        lay.addLayout(grid)

        # What to save
        self.modes = QButtonGroup(self)
        mode_box = QVBoxLayout()
        mode_box.setSpacing(4)
        if self.is_video:
            for key, text in (("fast", tr("Video, fast: no quality loss, ready in seconds "
                                          "(may start up to a couple of seconds early)")),
                              ("exact", tr("Video, exact: starts and ends on the exact frame (takes longer)")),
                              ("gif", tr("Animated GIF"))):
                rb = QRadioButton(text)
                rb.setProperty("mode", key)
                self.modes.addButton(rb)
                mode_box.addWidget(rb)
            self.modes.buttons()[0].setChecked(True)
            gif_row = QHBoxLayout()
            gif_row.setContentsMargins(26, 0, 0, 0)
            gif_row.addWidget(QLabel(tr("Width")))
            self.gif_width = QComboBox()
            for w in GIF_WIDTHS:
                self.gif_width.addItem(tr("{px} px", px=w), w)
            self.gif_width.setCurrentIndex(GIF_WIDTHS.index(480))
            gif_row.addWidget(self.gif_width)
            gif_row.addWidget(QLabel(tr("Frames per second")))
            self.gif_fps = QSpinBox()
            self.gif_fps.setRange(5, 30)
            self.gif_fps.setValue(12)
            gif_row.addWidget(self.gif_fps)
            gif_row.addStretch()
            self.gif_opts = QWidget()
            self.gif_opts.setLayout(gif_row)
            mode_box.addWidget(self.gif_opts)
            self.modes.buttonToggled.connect(lambda *_: self._update())
        lay.addLayout(mode_box)

        self.status = QLabel("", objectName="Muted")
        self.status.setWordWrap(True)
        lay.addWidget(self.status)
        btns = QHBoxLayout()
        btns.addStretch()
        cancel = QPushButton(tr("Cancel"))
        cancel.clicked.connect(self.reject)
        self.save_btn = QPushButton(tr("  Save clip"), objectName="Primary")
        self.save_btn.setIcon(icon("scissors", "#ffffff", 18))
        self.save_btn.setMinimumHeight(36)
        self.save_btn.clicked.connect(self._save)
        btns.addWidget(cancel)
        btns.addWidget(self.save_btn)
        lay.addLayout(btns)

        self._duration_ms = 0
        self.player.load(path, start_ms, autoplay=False)
        self._update()

    # ------------------------------------------------------------- helpers
    def mode(self) -> str:
        b = self.modes.checkedButton() if self.is_video else None
        return b.property("mode") if b else "fast"

    def _got_duration(self, d: int):
        self._duration_ms = d
        if d and not self.end.text().strip():
            self.end.setText(fmt_time(d / 1000))
        self._update()

    def _set_here(self, which: str):
        t = fmt_time(self.player.position() / 1000)
        (self.start if which == "start" else self.end).setText(t)

    def _range(self) -> tuple[float, float] | str:
        a, b = _read_time(self.start), _read_time(self.end)
        if a is None:
            return tr("The start time isn't a time (use e.g. 1:23)")
        if b is None:
            return tr("The end time isn't a time (use e.g. 1:23)")
        total = self._duration_ms / 1000
        if total and b > total + 0.5:
            b = total
        if b <= a:
            return tr("The end must be after the start")
        if self.mode() == "gif" and b - a > 120:
            return tr("A GIF can be at most 2 minutes long")
        return a, b

    def _update(self):
        if self.is_video:
            self.gif_opts.setEnabled(self.mode() == "gif")
            self.save_btn.setText(tr("  Make GIF") if self.mode() == "gif" else tr("  Save clip"))
        r = self._range()
        if isinstance(r, str):
            self.length.setText("")
            self.status.setText(r)
            self.save_btn.setEnabled(False)
            self.player.slider.set_mark(None, None)
            return
        a, b = r
        self.length.setText(tr("Length: {time}", time=fmt_time(b - a)))
        self.status.setText(tr("The clip is saved next to the original, which stays as it is."))
        self.save_btn.setEnabled(True)
        self.player.slider.set_mark(int(a * 1000), int(b * 1000))

    def _preview(self):
        r = self._range()
        if not isinstance(r, str):
            self.player.play_range(int(r[0] * 1000), int(r[1] * 1000))

    def _save(self):
        r = self._range()
        if isinstance(r, str):
            return
        a, b = r
        mode = self.mode()
        w = self.gif_width.currentData() if self.is_video else 480
        fps = self.gif_fps.value() if self.is_video else 12
        self.player.release()
        if self.item_id and self.item_id in self.m.items:
            self.m.clip_file(self.item_id, a, b, mode, w, fps)
        else:
            self.m.clip_path(self.path, a, b, mode, w, fps)
        self.accept()

    def closeEvent(self, e):
        self.player.release()
        super().closeEvent(e)

    def done(self, r):
        self.player.release()
        super().done(r)


class ClipOptions(QWidget):
    """"Only download a part" row of the new-download popup."""

    def __init__(self, parent=None):
        super().__init__(parent)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(6)
        self.enable = QCheckBox(tr("Only download a part (clip or GIF)"))
        self.enable.setToolTip(tr("Video sites download just this part, which is much faster than the whole video"))
        v.addWidget(self.enable)
        self.box = QWidget()
        row = QHBoxLayout(self.box)
        row.setContentsMargins(24, 0, 0, 0)
        row.setSpacing(8)
        row.addWidget(QLabel(tr("From")))
        self.start = QLineEdit("0:00")
        self.start.setMaximumWidth(90)
        row.addWidget(self.start)
        row.addWidget(QLabel(tr("to")))
        self.end = QLineEdit("")
        self.end.setPlaceholderText(tr("end"))
        self.end.setMaximumWidth(90)
        row.addWidget(self.end)
        self.mode = QComboBox()
        self.mode.addItem(tr("Video, fast"), "fast")
        self.mode.addItem(tr("Video, exact"), "exact")
        self.mode.addItem(tr("Animated GIF"), "gif")
        row.addWidget(self.mode)
        row.addStretch()
        v.addWidget(self.box)
        self.box.setVisible(False)
        self.enable.toggled.connect(self._toggled)
        self.duration: float | None = None
        self.setVisible(False)

    def _toggled(self, on: bool):
        self.box.setVisible(on)
        if self.window():
            self.window().adjustSize()

    def offer(self, duration: float | None, video: bool):
        self.duration = duration or None
        if duration and not self.end.text().strip():
            self.end.setText(fmt_time(duration, decimals=False))
        model = self.mode.model()
        for i in range(self.mode.count()):
            if self.mode.itemData(i) == "gif":
                model.item(i).setEnabled(video)
        if not video and self.mode.currentData() == "gif":
            self.mode.setCurrentIndex(0)
        self.setVisible(True)

    def withdraw(self):
        self.enable.setChecked(False)
        self.end.clear()
        self.setVisible(False)

    def value(self) -> dict | None | str:
        """None (whole file), {"start", "end", "mode"} or an error text."""
        if self.isHidden() or not self.enable.isChecked():
            return None
        a, b = _read_time(self.start), _read_time(self.end) if self.end.text().strip() else (self.duration or 0)
        if a is None:
            return tr("The start time isn't a time (use e.g. 1:23)")
        if b is None:
            return tr("The end time isn't a time (use e.g. 1:23)")
        if b and b <= a:
            return tr("The end must be after the start")
        if not b and not a:
            return None
        if self.mode.currentData() == "gif" and (b or 0) - a > 120:
            return tr("A GIF can be at most 2 minutes long")
        return {"start": a, "end": b or 0, "mode": self.mode.currentData(), "width": 480, "fps": 12}
