"""Add-download, batch-add, settings and properties dialogs."""
from __future__ import annotations

import asyncio
import re
import threading
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTime, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
                               QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton,
                               QSpinBox, QTabWidget, QTimeEdit, QVBoxLayout, QWidget)

from ..core.manager import DownloadManager, Item
from ..core.settings import Settings
from . import format as fmt

URL_RE = re.compile(r"https?://[^\s<>\"']+", re.I)


def extract_urls(text: str) -> list[str]:
    seen, out = set(), []
    for u in URL_RE.findall(text or ""):
        u = u.rstrip(").,;]")
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out


class _Bridge(QObject):
    done = Signal(object)


def run_bg(coro_fn, on_done):
    """Run an async function on a worker thread; deliver the result (or exception) on the UI thread."""
    bridge = _Bridge()
    bridge.done.connect(on_done)

    def work():
        try:
            res = asyncio.run(coro_fn())
        except Exception as e:  # noqa: BLE001
            res = e
        bridge.done.emit(res)
    threading.Thread(target=work, daemon=True).start()
    return bridge  # keep a reference


def folder_row(parent: QWidget, edit: QLineEdit) -> QHBoxLayout:
    row = QHBoxLayout()
    row.addWidget(edit, 1)
    b = QPushButton("Browse…")

    def pick():
        d = QFileDialog.getExistingDirectory(parent, "Choose folder", edit.text() or str(Path.home()))
        if d:
            edit.setText(d)
    b.clicked.connect(pick)
    row.addWidget(b)
    return row


class AddDialog(QDialog):
    """Paste a link, see the file name/size (or video qualities), choose where to save."""

    def __init__(self, manager: DownloadManager, url: str = "", parent=None, referer: str = "",
                 cookies: str = "", filename: str = "", kind: str | None = None):
        super().__init__(parent)
        self.m = manager
        self.forced_kind = kind  # "site" when the browser says it's a video page or stream
        self.referer, self.cookies = referer, cookies
        self.setWindowTitle("Add download")
        self.setMinimumWidth(560)
        s = manager.settings
        lay = QVBoxLayout(self)
        lay.setSpacing(12)
        lay.setContentsMargins(20, 20, 20, 20)

        title = QLabel("Add download")
        title.setObjectName("Big")
        lay.addWidget(title)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(10)
        self._initial_url = url
        self.url = QLineEdit(url)
        self.url.setPlaceholderText("Paste a link: file, video page, YouTube, playlist…")
        form.addRow("Link", self.url)
        self.info = QLabel("")
        self.info.setObjectName("Muted")
        self.info.setWordWrap(True)
        form.addRow("", self.info)
        self.name = QLineEdit(filename)
        self.name.setPlaceholderText("Automatic")
        form.addRow("Save as", self.name)
        self.folder = QLineEdit("")
        self.folder.setPlaceholderText(f"Automatic: {s.download_dir}\\<category>")
        form.addRow("Folder", folder_row(self, self.folder))

        self.quality = QComboBox()
        self.quality.addItem("Best available", 0)
        for h in (2160, 1440, 1080, 720, 480, 360):
            self.quality.addItem(f"{h}p", h)
        self.quality.setCurrentIndex(max(0, self.quality.findData(s.video_quality)))
        self.audio_only = QCheckBox("Audio only (MP3)")
        self.playlist = QCheckBox("Whole playlist")
        qrow = QHBoxLayout()
        qrow.addWidget(self.quality)
        qrow.addWidget(self.audio_only)
        qrow.addWidget(self.playlist)
        qrow.addStretch()
        self.video_row = QWidget()
        self.video_row.setLayout(qrow)
        qrow.setContentsMargins(0, 0, 0, 0)
        form.addRow("Video", self.video_row)
        self._form = form

        self.conns = QSpinBox()
        self.conns.setRange(1, 32)
        self.conns.setValue(s.connections)
        self.limit = QLineEdit()
        self.limit.setPlaceholderText("Unlimited (e.g. 500K, 2M)")
        crow = QHBoxLayout()
        crow.addWidget(self.conns)
        crow.addWidget(QLabel("Speed limit"))
        crow.addWidget(self.limit, 1)
        form.addRow("Connections", crow)
        self.checksum = QLineEdit()
        self.checksum.setPlaceholderText("Optional, e.g. sha256:3a7bd3e2…")
        form.addRow("Checksum", self.checksum)
        lay.addLayout(form)

        btns = QHBoxLayout()
        btns.addStretch()
        later = QPushButton("Add paused")
        later.clicked.connect(lambda: self._accept(False))
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        self.start_btn = QPushButton("Download")
        self.start_btn.setObjectName("Primary")
        self.start_btn.setDefault(True)
        self.start_btn.clicked.connect(lambda: self._accept(True))
        for b in (cancel, later, self.start_btn):
            btns.addWidget(b)
        lay.addLayout(btns)

        self._bridge = None
        self._is_site = False
        self.url.textChanged.connect(self._lookup)
        self._lookup()

    def _lookup(self):
        url = self.url.text().strip()
        from ..sites import is_supported_site
        from ..core.manager import is_stream_manifest
        self._is_site = bool(url) and (is_supported_site(url) or is_stream_manifest(url)
                                       or (self.forced_kind == "site" and url == getattr(self, "_initial_url", url)))
        self._form.setRowVisible(self.video_row, self._is_site)
        self.adjustSize()
        if not url.lower().startswith(("http://", "https://")):
            self.info.setText("")
            return
        self.info.setText("Looking up…")
        if self._is_site:
            from ..sites import fetch_info

            def show(res):
                if url != self.url.text().strip():
                    return
                if isinstance(res, Exception):
                    self.info.setText(f"Couldn't read video info: {str(res)[:160]}")
                    return
                if res.is_playlist:
                    self.info.setText(f"Playlist: {res.title} ({res.entries} videos)")
                    self.playlist.setChecked(True)
                else:
                    q = ", ".join(f"{h}p" for h in res.heights[:6]) or "audio"
                    self.info.setText(f"{res.title}   ·   {fmt.duration(res.duration)}   ·   {q}")
            self._bridge = run_bg(lambda: fetch_info(url), show)
        else:
            from ..engine import probe_url

            def show(res):
                if url != self.url.text().strip():
                    return
                if isinstance(res, Exception):
                    self.info.setText(f"Couldn't reach the server: {str(res)[:160]}")
                    return
                resume = "can resume" if res.resumable else "can't resume (server doesn't allow it)"
                self.info.setText(f"{res.filename}   ·   {fmt.size(res.size)}   ·   {resume}")
                if not self.name.text():
                    self.name.setPlaceholderText(res.filename)
            headers = {"Referer": self.referer} if self.referer else {}
            if self.cookies:
                headers["Cookie"] = self.cookies
            self._bridge = run_bg(lambda: probe_url(url, headers), show)

    def _accept(self, start: bool):
        url = self.url.text().strip()
        if not url.lower().startswith(("http://", "https://", "ftp://")):
            self.info.setText("Please enter a valid link starting with http:// or https://")
            return
        opts = dict(filename=self.name.text().strip(), dest_dir=self.folder.text().strip(),
                    connections=self.conns.value(), speed_limit=fmt.parse_speed(self.limit.text()),
                    checksum=self.checksum.text().strip(), referer=self.referer, cookies=self.cookies)
        if self._is_site:
            opts["kind"] = "site"
            opts.update(max_height=self.quality.currentData(), audio_only=self.audio_only.isChecked(),
                        playlist=self.playlist.isChecked())
        self.m.add(url, start=start, **opts)
        self.accept()


class BatchDialog(QDialog):
    """Paste many links at once (one per line, or any text containing links)."""

    def __init__(self, manager: DownloadManager, text: str = "", parent=None):
        super().__init__(parent)
        self.m = manager
        self.setWindowTitle("Add many links")
        self.resize(620, 420)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 20, 20, 20)
        t = QLabel("Add many links")
        t.setObjectName("Big")
        lay.addWidget(t)
        hint = QLabel("Paste links or any text that contains links. Use [1-20] for numbered files, "
                      "e.g. https://site.com/part[01-12].zip")
        hint.setObjectName("Muted")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        self.edit = QPlainTextEdit(text)
        lay.addWidget(self.edit, 1)
        self.count = QLabel("")
        self.count.setObjectName("Muted")
        lay.addWidget(self.count)
        row = QHBoxLayout()
        self.folder = QLineEdit()
        self.folder.setPlaceholderText("Automatic folder by category")
        row.addWidget(QLabel("Folder"))
        row.addLayout(folder_row(self, self.folder), 1)
        lay.addLayout(row)
        bb = QDialogButtonBox()
        ok = bb.addButton("Add all", QDialogButtonBox.AcceptRole)
        ok.setObjectName("Primary")
        bb.addButton(QDialogButtonBox.Cancel)
        bb.accepted.connect(self._go)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.edit.textChanged.connect(self._update)
        self._update()

    def urls(self) -> list[str]:
        out = []
        for u in extract_urls(self.edit.toPlainText()):
            m = re.search(r"\[(\d+)-(\d+)\]", u)
            if m:
                a, b = m.group(1), m.group(2)
                width = len(a) if a.startswith("0") else 0
                for n in range(int(a), int(b) + 1):
                    out.append(u[:m.start()] + str(n).zfill(width) + u[m.end():])
            else:
                out.append(u)
        return out

    def _update(self):
        self.count.setText(f"{len(self.urls())} links found")

    def _go(self):
        for u in self.urls():
            self.m.add(u, dest_dir=self.folder.text().strip())
        self.accept()


class SettingsDialog(QDialog):
    def __init__(self, settings: Settings, parent=None):
        super().__init__(parent)
        self.s = settings
        self.setWindowTitle("Settings")
        self.resize(600, 500)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 20, 20, 20)
        t = QLabel("Settings")
        t.setObjectName("Big")
        lay.addWidget(t)
        tabs = QTabWidget()
        lay.addWidget(tabs, 1)

        # General
        g = QWidget()
        f = QFormLayout(g)
        f.setContentsMargins(16, 16, 16, 16)
        f.setVerticalSpacing(12)
        self.folder = QLineEdit(settings.download_dir)
        f.addRow("Download folder", folder_row(self, self.folder))
        self.sort = QCheckBox("Sort into folders by type (Video, Music, Documents…)")
        self.sort.setChecked(settings.sort_into_category_folders)
        f.addRow("", self.sort)
        self.theme = QComboBox()
        self.theme.addItem("Dark", "dark")
        self.theme.addItem("Light", "light")
        self.theme.setCurrentIndex(self.theme.findData(settings.theme))
        f.addRow("Theme", self.theme)
        self.clip = QCheckBox("Offer to download links I copy")
        self.clip.setChecked(settings.watch_clipboard)
        f.addRow("", self.clip)
        self.notify = QCheckBox("Show a notification when a download finishes")
        self.notify.setChecked(settings.notify_on_complete)
        f.addRow("", self.notify)
        self.tray = QCheckBox("Closing the window keeps Barq running in the tray")
        self.tray.setChecked(settings.minimize_to_tray)
        f.addRow("", self.tray)
        self.autostart = QCheckBox("Start Barq when Windows starts")
        self.autostart.setChecked(settings.start_with_windows)
        f.addRow("", self.autostart)
        tabs.addTab(g, "General")

        # Connection
        c = QWidget()
        f = QFormLayout(c)
        f.setContentsMargins(16, 16, 16, 16)
        f.setVerticalSpacing(12)
        self.conns = QSpinBox()
        self.conns.setRange(1, 32)
        self.conns.setValue(settings.connections)
        f.addRow("Connections per download", self.conns)
        self.active = QSpinBox()
        self.active.setRange(1, 20)
        self.active.setValue(settings.max_active)
        f.addRow("Downloads at the same time", self.active)
        self.limit = QLineEdit("" if not settings.global_speed_limit else fmt.size(settings.global_speed_limit)
                               .replace(" ", "").replace("B", "").replace(".0", ""))
        self.limit.setPlaceholderText("Unlimited (e.g. 500K, 2M)")
        f.addRow("Overall speed limit (/s)", self.limit)
        tabs.addTab(c, "Connection")

        # Video
        v = QWidget()
        f = QFormLayout(v)
        f.setContentsMargins(16, 16, 16, 16)
        f.setVerticalSpacing(12)
        self.fix = QCheckBox("Fix videos after download so skipping forward is instant")
        self.fix.setChecked(settings.fix_videos)
        f.addRow("", self.fix)
        self.ts = QCheckBox("Convert .ts / .flv streams to .mp4 (no quality loss)")
        self.ts.setChecked(settings.convert_ts_to_mp4)
        f.addRow("", self.ts)
        self.quality = QComboBox()
        self.quality.addItem("Best available", 0)
        for h in (2160, 1440, 1080, 720, 480, 360):
            self.quality.addItem(f"{h}p", h)
        self.quality.setCurrentIndex(max(0, self.quality.findData(settings.video_quality)))
        f.addRow("Default video quality", self.quality)
        self.cookies = QComboBox()
        for label, val in (("Don't use", ""), ("Chrome", "chrome"), ("Edge", "edge"), ("Brave", "brave"),
                           ("Firefox", "firefox")):
            self.cookies.addItem(label, val)
        self.cookies.setCurrentIndex(max(0, self.cookies.findData(settings.cookies_from_browser)))
        f.addRow("Use my login from", self.cookies)
        note = QLabel("Lets you download private or age-restricted videos you can watch in that browser.")
        note.setObjectName("Muted")
        note.setWordWrap(True)
        f.addRow("", note)
        tabs.addTab(v, "Video")

        # Scheduler
        sc = QWidget()
        f = QFormLayout(sc)
        f.setContentsMargins(16, 16, 16, 16)
        f.setVerticalSpacing(12)
        self.sched = QCheckBox("Start and stop downloads on a schedule")
        self.sched.setChecked(settings.schedule_enabled)
        f.addRow("", self.sched)
        self.start_t = QTimeEdit(QTime.fromString(settings.schedule_start, "HH:mm"))
        self.start_t.setDisplayFormat("HH:mm")
        self.stop_t = QTimeEdit(QTime.fromString(settings.schedule_stop, "HH:mm"))
        self.stop_t.setDisplayFormat("HH:mm")
        f.addRow("Start at", self.start_t)
        f.addRow("Stop at", self.stop_t)
        days = QGridLayout()
        self.days = []
        for i, d in enumerate(("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")):
            cb = QCheckBox(d)
            cb.setChecked(i in settings.schedule_days)
            self.days.append(cb)
            days.addWidget(cb, 0, i)
        f.addRow("Days", days)
        self.when_done = QComboBox()
        for label, val in (("Do nothing", "nothing"), ("Sleep", "sleep"), ("Shut down", "shutdown")):
            self.when_done.addItem(label, val)
        self.when_done.setCurrentIndex(max(0, self.when_done.findData(settings.when_queue_done)))
        f.addRow("When all downloads finish", self.when_done)
        tabs.addTab(sc, "Scheduler")

        # Browser
        br = QWidget()
        bl = QVBoxLayout(br)
        bl.setContentsMargins(16, 16, 16, 16)
        bl.setSpacing(10)
        txt = QLabel(
            "<b>Catch downloads from your browser</b><br><br>"
            "<b>Chrome, Brave, Edge:</b> open the extensions page (chrome://extensions, brave://extensions or "
            "edge://extensions), turn on <i>Developer mode</i>, click <i>Load unpacked</i> and choose the "
            "<i>chromium</i> folder.<br><br>"
            "<b>Firefox:</b> open about:debugging, click <i>This Firefox</i> → <i>Load Temporary Add-on</i> "
            "and choose <i>barq-firefox.xpi</i>.<br><br>"
            "Then right-click any link or video and choose <i>Download with Barq</i>.")
        txt.setWordWrap(True)
        txt.setTextFormat(Qt.RichText)
        bl.addWidget(txt)
        open_ext = QPushButton("Open extension folder")
        open_ext.clicked.connect(self._open_extension_folder)
        bl.addWidget(open_ext, 0, Qt.AlignLeft)
        bl.addStretch()
        tabs.addTab(br, "Browser")

        bb = QDialogButtonBox()
        ok = bb.addButton("Save", QDialogButtonBox.AcceptRole)
        ok.setObjectName("Primary")
        bb.addButton(QDialogButtonBox.Cancel)
        bb.accepted.connect(self._save)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _open_extension_folder(self):
        import sys
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        if getattr(sys, "frozen", False):
            folder = Path(sys.executable).parent / "extension"
        else:
            folder = Path(__file__).resolve().parents[2] / "dist"
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder if folder.exists() else folder.parent)))

    def _save(self):
        s = self.s
        s.download_dir = self.folder.text().strip() or s.download_dir
        s.sort_into_category_folders = self.sort.isChecked()
        s.theme = self.theme.currentData()
        s.watch_clipboard = self.clip.isChecked()
        s.notify_on_complete = self.notify.isChecked()
        s.minimize_to_tray = self.tray.isChecked()
        s.start_with_windows = self.autostart.isChecked()
        s.connections = self.conns.value()
        s.max_active = self.active.value()
        s.global_speed_limit = fmt.parse_speed(self.limit.text())
        s.fix_videos = self.fix.isChecked()
        s.convert_ts_to_mp4 = self.ts.isChecked()
        s.video_quality = self.quality.currentData()
        s.cookies_from_browser = self.cookies.currentData()
        s.schedule_enabled = self.sched.isChecked()
        s.schedule_start = self.start_t.time().toString("HH:mm")
        s.schedule_stop = self.stop_t.time().toString("HH:mm")
        s.schedule_days = [i for i, cb in enumerate(self.days) if cb.isChecked()]
        s.when_queue_done = self.when_done.currentData()
        self.accept()


def set_autostart(enabled: bool) -> None:
    """Add/remove Barq from Windows startup (HKCU Run key)."""
    import sys
    if sys.platform != "win32":
        return
    import winreg
    key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0,
                         winreg.KEY_SET_VALUE)
    try:
        if enabled:
            exe = sys.executable if getattr(sys, "frozen", False) else f'"{sys.executable}" -m dlm'
            winreg.SetValueEx(key, "Barq", 0, winreg.REG_SZ, f'{exe} --minimized')
        else:
            try:
                winreg.DeleteValue(key, "Barq")
            except FileNotFoundError:
                pass
    finally:
        winreg.CloseKey(key)


class PropertiesDialog(QDialog):
    def __init__(self, it: Item, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Download details")
        self.setMinimumWidth(560)
        lay = QFormLayout(self)
        lay.setContentsMargins(20, 20, 20, 20)
        lay.setVerticalSpacing(10)

        def ro(text):
            e = QLineEdit(text)
            e.setReadOnly(True)
            return e
        lay.addRow("File", ro(it.filename))
        lay.addRow("Saved to", ro(it.dest))
        lay.addRow("Link", ro(it.url))
        lay.addRow("Size", QLabel(fmt.size(it.size)))
        lay.addRow("Status", QLabel(it.status.capitalize()))
        lay.addRow("Added", QLabel(fmt.when(it.added_at)))
        if it.completed_at:
            lay.addRow("Finished", QLabel(fmt.when(it.completed_at)))
        if it.note:
            lay.addRow("Video", QLabel(it.note))
        if it.error:
            e = QLabel(it.error)
            e.setWordWrap(True)
            lay.addRow("Error", e)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        lay.addRow(bb)
