"""Preview window: watch a video or listen to audio while it's still downloading."""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt, QTimer, QUrl
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QPushButton, QSlider, QStackedLayout, QVBoxLayout,
                               QWidget)

from . import format as fmt
from .dialogs import _wait, run_bg
from .theme import PALETTES, icon
from .i18n import tr, tr_dynamic


def _clock(ms: int) -> str:
    s = max(0, int(ms // 1000))
    h, m, s = s // 3600, s // 60 % 60, s % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


class PreviewDialog(QDialog):
    def __init__(self, manager, item, parent=None):
        super().__init__(parent)
        from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
        from PySide6.QtMultimediaWidgets import QVideoWidget
        self.m, self.it = manager, item
        self.c = PALETTES[manager.settings.theme]
        self.setWindowTitle(tr("Preview: {name}", name=item.filename or ""))
        self.resize(860, 560)
        self.setAttribute(Qt.WA_DeleteOnClose)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 12)
        lay.setSpacing(10)

        stage = QWidget()
        stage.setStyleSheet("background:#000;")
        self.stack = QStackedLayout(stage)
        self.video = QVideoWidget()
        self.stack.addWidget(self.video)
        self.cover = QLabel()
        self.cover.setAlignment(Qt.AlignCenter)
        self.cover.setPixmap(icon("music", self.c["muted"], 96).pixmap(96, 96))
        self.stack.addWidget(self.cover)
        self.msg = QLabel(tr("Getting the preview ready…"))
        self.msg.setAlignment(Qt.AlignCenter)
        self.msg.setWordWrap(True)
        self.msg.setStyleSheet("color:#c9ccd6; font-size:11pt; padding:30px;")
        self.stack.addWidget(self.msg)
        self.stack.setCurrentWidget(self.msg)
        lay.addWidget(stage, 1)

        bar = QHBoxLayout()
        bar.setContentsMargins(14, 0, 14, 0)
        self.play_btn = QPushButton(objectName="Icon")
        self.play_btn.setFixedSize(36, 36)
        self.play_btn.setIconSize(QSize(18, 18))
        self.play_btn.clicked.connect(self._toggle)
        bar.addWidget(self.play_btn)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, 0)
        self.slider.sliderMoved.connect(self._seek)
        bar.addWidget(self.slider, 1)
        self.time = QLabel("0:00 / 0:00", objectName="Muted")
        bar.addWidget(self.time)
        self.more = QPushButton(tr("Load newer part"))
        self.more.setToolTip(tr("Pick up what has downloaded since the preview opened"))
        self.more.clicked.connect(lambda: self._load(keep_position=True))
        bar.addWidget(self.more)
        lay.addLayout(bar)
        self.info = QLabel("", objectName="Muted")
        self.info.setContentsMargins(14, 0, 14, 0)
        lay.addWidget(self.info)

        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        self.player.setVideoOutput(self.video)
        self.player.positionChanged.connect(self._pos)
        self.player.durationChanged.connect(lambda d: self.slider.setRange(0, d))
        self.player.playbackStateChanged.connect(lambda *_: self._update_play_icon())
        self.player.errorOccurred.connect(self._error)
        self.player.mediaStatusChanged.connect(self._status)
        self.player.hasVideoChanged.connect(
            lambda v: self.stack.setCurrentWidget(self.video if v else self.cover))
        self._playable = 1.0  # fraction of the file that can be played
        self._resume_at = 0
        self._final = False
        self._bridges = []
        self._update_play_icon()
        self._watch = QTimer(self, interval=1000, timeout=self._check_done)
        self._watch.start()
        self._load()

    # ------------------------------------------------------------------ loading
    def _load(self, keep_position: bool = False):
        self._resume_at = self.player.position() if keep_position else 0
        self.player.stop()
        self.player.setSource(QUrl())  # let go of the file before re-reading it
        if self.it.status == "completed" and self.it.dest:
            self._final = True
            self._play(self.it.dest, 1.0, tr("Download finished: this is the whole file"))
            return
        self.more.setEnabled(False)
        fut = self.m.preview_source(self.it.id)

        def done(res):
            self.more.setEnabled(True)
            if isinstance(res, Exception):
                self.stack.setCurrentWidget(self.msg)
                self.msg.setText(tr_dynamic(str(res)))
                return
            path, prefix, total = res
            frac = prefix / total if total > 0 else 1.0
            note = tr("Downloaded so far: {done} of {total} can be played. Press “Load newer part” for more.",
                      done=fmt.size(prefix), total=fmt.size(total)) if total > 0 else \
                tr("Playing what's downloaded so far. Press “Load newer part” for more.")
            self._play(str(path), frac, note)
        self._bridges.append(run_bg(lambda: _wait(fut), done))

    def _play(self, path: str, playable: float, note: str):
        self._playable = playable
        self.info.setText(note)
        self.player.setSource(QUrl.fromLocalFile(path))
        if self._resume_at:
            self.player.setPosition(self._resume_at)
        self.player.play()

    def _check_done(self):
        if self.it.status == "completed" and not self._final and self.it.dest:
            self._load(keep_position=True)  # switch to the finished file without losing the spot

    # ----------------------------------------------------------------- controls
    def _limit(self) -> int:
        d = self.player.duration()
        return int(d * self._playable) if d else 0

    def _seek(self, ms: int):
        lim = self._limit()
        if lim and self._playable < 1.0 and ms > lim - 2000:
            ms = max(0, lim - 2000)  # beyond this point nothing is downloaded yet
            self.slider.setValue(ms)
        self.player.setPosition(ms)

    def _pos(self, ms: int):
        if not self.slider.isSliderDown():
            self.slider.setValue(ms)
        d = self.player.duration()
        lim = self._limit()
        extra = "  ·  " + tr("playable to {time}", time=_clock(lim)) if self._playable < 1.0 and lim else ""
        self.time.setText(f"{_clock(ms)} / {_clock(d)}{extra}")

    def _toggle(self):
        from PySide6.QtMultimedia import QMediaPlayer
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
        else:
            self.player.play()

    def _update_play_icon(self):
        from PySide6.QtMultimedia import QMediaPlayer
        playing = self.player.playbackState() == QMediaPlayer.PlayingState
        self.play_btn.setIcon(icon("pause" if playing else "play", self.c["text"], 18))

    def _status(self, st):
        from PySide6.QtMultimedia import QMediaPlayer
        if st == QMediaPlayer.EndOfMedia and not self._final:
            self.info.setText(tr("Reached the end of what's downloaded. Press “Load newer part” to continue."))

    def _error(self, err, text):
        self.stack.setCurrentWidget(self.msg)
        self.msg.setText(tr("This part can't be played yet. Wait a little and press “Load newer part”.")
                         if not self._final else tr("Can't play this file: {error}", error=text))

    def closeEvent(self, e):
        self._watch.stop()
        self.player.stop()
        self.player.setSource(QUrl())  # release the file so the download can finish
        super().closeEvent(e)
