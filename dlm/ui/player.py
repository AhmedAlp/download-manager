"""A media player widget (video picture + controls), used by the media library and the clip cutter."""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QKeySequence, QPainter, QShortcut
from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QLabel, QPushButton, QSlider, QStackedLayout, QStyle,
                               QStyleOptionSlider, QVBoxLayout, QWidget)

from .i18n import tr
from .theme import _ICONS, PALETTES, icon

# Icons used by the player, library, clip cutter and follow screens.
_ICONS.update({
    "scissors": '<circle cx="6" cy="6" r="3"/><circle cx="6" cy="18" r="3"/><path d="M20 4 8.1 15.9M14.5 14.5 20 20M8.1 8.1 12 12"/>',
    "library": '<rect x="3" y="4" width="18" height="14" rx="2"/><path d="m10 8 5 3-5 3z"/><path d="M7 21h10"/>',
    "rss": '<path d="M4 11a9 9 0 0 1 9 9M4 4a16 16 0 0 1 16 16"/><circle cx="5" cy="19" r="1.5"/>',
    "volume": '<path d="M11 5 6 9H2v6h4l5 4z"/><path d="M15.5 8.5a5 5 0 0 1 0 7M19 5a10 10 0 0 1 0 14"/>',
    "mute": '<path d="M11 5 6 9H2v6h4l5 4z"/><path d="m22 9-6 6M16 9l6 6"/>',
    "fullscreen": '<path d="M3 9V3h6M21 9V3h-6M3 15v6h6M21 15v6h-6"/>',
    "back10": '<path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5"/>',
    "fwd10": '<path d="M21 12a9 9 0 1 1-3-6.7L21 8"/><path d="M21 3v5h-5"/>',
    "next": '<polygon points="5 4 15 12 5 20 5 4"/><path d="M19 5v14"/>',
    "prev": '<polygon points="19 20 9 12 19 4 19 20"/><path d="M5 19V5"/>',
})


def clock(ms: int) -> str:
    s = max(0, int(ms // 1000))
    h, m, s = s // 3600, s // 60 % 60, s % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


class SeekSlider(QSlider):
    """A seek bar that jumps where you click, and can show a highlighted part (the clip range)."""

    def __init__(self, parent=None):
        super().__init__(Qt.Horizontal, parent)
        self._mark: tuple[int, int] | None = None
        self.mark_color = QColor(79, 140, 255, 110)

    def set_mark(self, start_ms: int | None, end_ms: int | None):
        self._mark = (start_ms, end_ms) if start_ms is not None and end_ms is not None else None
        self.update()

    def _value_at(self, x: int) -> int:
        opt = QStyleOptionSlider()
        self.initStyleOption(opt)
        groove = self.style().subControlRect(QStyle.CC_Slider, opt, QStyle.SC_SliderGroove, self)
        handle = self.style().subControlRect(QStyle.CC_Slider, opt, QStyle.SC_SliderHandle, self)
        span = max(1, groove.width() - handle.width())
        pos = x - groove.x() - handle.width() // 2
        return QStyle.sliderValueFromPosition(self.minimum(), self.maximum(), pos, span, opt.upsideDown)

    def _x_of(self, value: int) -> int:
        opt = QStyleOptionSlider()
        self.initStyleOption(opt)
        groove = self.style().subControlRect(QStyle.CC_Slider, opt, QStyle.SC_SliderGroove, self)
        handle = self.style().subControlRect(QStyle.CC_Slider, opt, QStyle.SC_SliderHandle, self)
        span = max(1, groove.width() - handle.width())
        return groove.x() + handle.width() // 2 + QStyle.sliderPositionFromValue(
            self.minimum(), self.maximum(), value, span, opt.upsideDown)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and self.maximum() > self.minimum():
            opt = QStyleOptionSlider()
            self.initStyleOption(opt)
            handle = self.style().subControlRect(QStyle.CC_Slider, opt, QStyle.SC_SliderHandle, self)
            if not handle.contains(e.position().toPoint()):
                v = self._value_at(int(e.position().x()))
                self.setValue(v)
                self.sliderMoved.emit(v)
        super().mousePressEvent(e)

    def paintEvent(self, e):
        if self._mark and self.maximum() > self.minimum():
            p = QPainter(self)
            a, b = (self._x_of(v) for v in self._mark)
            if self.layoutDirection() == Qt.RightToLeft:
                a, b = self.width() - a, self.width() - b
            a, b = min(a, b), max(a, b)
            h = 10
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(Qt.NoPen)
            p.setBrush(self.mark_color)
            p.drawRoundedRect(a, (self.height() - h) // 2, max(3, b - a), h, 4, 4)
            p.end()
        super().paintEvent(e)


class Player(QWidget):
    """Video/audio player. Call ``load(path, start_ms)``; listen to ``position_changed`` / ``ended``."""

    position_changed = Signal(int)
    duration_changed = Signal(int)
    ended = Signal()
    failed = Signal(str)

    SPEEDS = (0.5, 0.75, 1.0, 1.25, 1.5, 1.75, 2.0)

    def __init__(self, theme: str = "dark", parent=None, show_speed: bool = True):
        super().__init__(parent)
        from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
        from PySide6.QtMultimediaWidgets import QVideoWidget
        self.c = PALETTES.get(theme, PALETTES["dark"])
        self.path = ""
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        self.stage = QWidget()
        self.stage.setStyleSheet("background:#000; border-radius:10px;")
        self.stage.setMinimumHeight(220)
        self.stack = QStackedLayout(self.stage)
        self.video = QVideoWidget()
        self.stack.addWidget(self.video)
        self.cover = QLabel()
        self.cover.setAlignment(Qt.AlignCenter)
        self.cover.setPixmap(icon("music", self.c["muted"], 96).pixmap(96, 96))
        self.stack.addWidget(self.cover)
        self.msg = QLabel(tr("Pick something to play"))
        self.msg.setAlignment(Qt.AlignCenter)
        self.msg.setWordWrap(True)
        self.msg.setStyleSheet("color:#c9ccd6; font-size:11pt; padding:30px;")
        self.stack.addWidget(self.msg)
        self.stack.setCurrentWidget(self.msg)
        lay.addWidget(self.stage, 1)

        self.slider = SeekSlider()
        self.slider.setRange(0, 0)
        self.slider.sliderMoved.connect(self.set_position)
        lay.addWidget(self.slider)

        bar = QHBoxLayout()
        bar.setSpacing(4)

        def btn(ic, tip, slot, size=34):
            b = QPushButton(objectName="Icon")
            b.setFixedSize(size, size)
            b.setIconSize(QSize(18, 18))
            b.setToolTip(tip)
            b.setProperty("ic", ic)
            b.clicked.connect(slot)
            bar.addWidget(b)
            return b
        self.prev_btn = btn("prev", tr("Previous"), lambda: self.prev_requested())
        self.back_btn = btn("back10", tr("Back 10 seconds (Left arrow: 5)"), lambda: self.skip(-10000))
        self.play_btn = btn("play", tr("Play / pause (Space)"), self.toggle, 40)
        self.fwd_btn = btn("fwd10", tr("Forward 10 seconds (Right arrow: 5)"), lambda: self.skip(10000))
        self.next_btn = btn("next", tr("Next"), lambda: self.next_requested())
        self.prev_btn.setVisible(False)
        self.next_btn.setVisible(False)
        self.time = QLabel("0:00 / 0:00", objectName="Muted")
        self.time.setMinimumWidth(110)
        bar.addSpacing(6)
        bar.addWidget(self.time)
        bar.addStretch()
        self.speed = QComboBox()
        for s in self.SPEEDS:
            self.speed.addItem(f"{s:g}×", s)
        self.speed.setCurrentIndex(self.SPEEDS.index(1.0))
        self.speed.setToolTip(tr("Playback speed"))
        self.speed.currentIndexChanged.connect(lambda: self.player.setPlaybackRate(self.speed.currentData()))
        self.speed.setVisible(show_speed)
        bar.addWidget(self.speed)
        self.mute_btn = btn("volume", tr("Mute (M)"), self.toggle_mute)
        self.vol = QSlider(Qt.Horizontal)
        self.vol.setRange(0, 100)
        self.vol.setValue(80)
        self.vol.setFixedWidth(90)
        self.vol.valueChanged.connect(lambda v: self.audio.setVolume(v / 100))
        bar.addWidget(self.vol)
        self.full_btn = btn("fullscreen", tr("Full screen (F, Esc to leave)"), self.toggle_fullscreen)
        lay.addLayout(bar)

        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.audio.setVolume(0.8)
        self.player.setAudioOutput(self.audio)
        self.player.setVideoOutput(self.video)
        self.player.positionChanged.connect(self._pos)
        self.player.durationChanged.connect(self._dur)
        self.player.playbackStateChanged.connect(lambda *_: self._update_icons())
        self.player.mediaStatusChanged.connect(self._status)
        self.player.errorOccurred.connect(self._error)
        self.player.hasVideoChanged.connect(self._has_video)
        self._seek_to = 0
        self._stop_at: int | None = None
        self.prev_requested = lambda: None
        self.next_requested = lambda: None
        for keys, slot in (("Space", self.toggle), ("Left", lambda: self.skip(-5000)),
                           ("Right", lambda: self.skip(5000)), ("F", self.toggle_fullscreen),
                           ("M", self.toggle_mute)):
            sc = QShortcut(QKeySequence(keys), self)
            sc.setContext(Qt.WidgetWithChildrenShortcut)
            sc.activated.connect(slot)
        self.video.installEventFilter(self)  # keys and double-click while in full screen
        self._update_icons()

    # ---------------------------------------------------------------- control
    def load(self, path: str, start_ms: int = 0, autoplay: bool = True):
        self.path = path
        self._seek_to = max(0, int(start_ms))
        self._stop_at = None
        self.player.stop()
        self.player.setSource(QUrl.fromLocalFile(path))
        self.stack.setCurrentWidget(self.video)
        if autoplay:
            self.player.play()
        else:
            self.player.pause()

    def release(self):
        """Stop and let go of the file (so it can be moved, deleted or cut)."""
        self.player.stop()
        self.player.setSource(QUrl())
        self.path = ""
        self.video.setFullScreen(False)

    def position(self) -> int:
        return self.player.position()

    def duration(self) -> int:
        return self.player.duration()

    def set_position(self, ms: int):
        self.player.setPosition(max(0, int(ms)))

    def skip(self, delta_ms: int):
        d = self.player.duration()
        pos = self.player.position() + delta_ms
        self.set_position(min(pos, d - 500) if d else pos)

    def play_range(self, start_ms: int, end_ms: int):
        """Play just this part (clip preview), then pause."""
        self._stop_at = end_ms
        self.set_position(start_ms)
        self.player.play()

    def playing(self) -> bool:
        from PySide6.QtMultimedia import QMediaPlayer
        return self.player.playbackState() == QMediaPlayer.PlayingState

    def toggle(self):
        if not self.path:
            return
        if self.playing():
            self.player.pause()
        else:
            self.player.play()

    def toggle_mute(self):
        self.audio.setMuted(not self.audio.isMuted())
        self._update_icons()

    def toggle_fullscreen(self):
        if self.stack.currentWidget() is self.video:
            self.video.setFullScreen(not self.video.isFullScreen())
            if self.video.isFullScreen():
                self.video.setFocus()

    def eventFilter(self, obj, e):
        from PySide6.QtCore import QEvent
        if obj is self.video:
            if e.type() == QEvent.MouseButtonDblClick:
                self.toggle_fullscreen()
                return True
            if e.type() == QEvent.KeyPress and self.video.isFullScreen():
                k = e.key()
                if k in (Qt.Key_Escape, Qt.Key_F):
                    self.video.setFullScreen(False)
                elif k == Qt.Key_Space:
                    self.toggle()
                elif k == Qt.Key_Left:
                    self.skip(-5000)
                elif k == Qt.Key_Right:
                    self.skip(5000)
                elif k == Qt.Key_M:
                    self.toggle_mute()
                else:
                    return False
                return True
        return super().eventFilter(obj, e)

    def show_message(self, text: str):
        self.msg.setText(text)
        self.stack.setCurrentWidget(self.msg)

    # --------------------------------------------------------------- signals
    def _pos(self, ms: int):
        if self._stop_at is not None and ms >= self._stop_at:
            self._stop_at = None
            self.player.pause()
        if not self.slider.isSliderDown():
            self.slider.setValue(ms)
        self.time.setText(f"{clock(ms)} / {clock(self.player.duration())}")
        self.position_changed.emit(ms)

    def _dur(self, d: int):
        self.slider.setRange(0, d)
        self.duration_changed.emit(d)

    def _status(self, st):
        from PySide6.QtMultimedia import QMediaPlayer
        if st in (QMediaPlayer.LoadedMedia, QMediaPlayer.BufferedMedia) and self._seek_to:
            to, self._seek_to = self._seek_to, 0
            QTimer.singleShot(0, lambda: self.player.setPosition(to))
        elif st == QMediaPlayer.EndOfMedia:
            self.video.setFullScreen(False)
            self.ended.emit()

    def _has_video(self, v: bool):
        if self.stack.currentWidget() is not self.msg or self.path:
            self.stack.setCurrentWidget(self.video if v else self.cover)

    def _error(self, err, text):
        self.show_message(tr("Can't play this file: {error}", error=text))
        self.failed.emit(text)

    def _update_icons(self):
        col = self.c["text"]
        self.play_btn.setIcon(icon("pause" if self.playing() else "play", col, 20))
        for b in (self.prev_btn, self.back_btn, self.fwd_btn, self.next_btn, self.full_btn):
            b.setIcon(icon(b.property("ic"), col, 18))
        self.mute_btn.setIcon(icon("mute" if self.audio.isMuted() else "volume", col, 18))
