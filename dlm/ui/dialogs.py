"""Add-download, batch-add, settings and properties dialogs."""
from __future__ import annotations

import asyncio
import re
import threading
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTime, QTimer, Signal
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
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


async def _wait(fut):
    """Await a concurrent.futures.Future (e.g. work running on the download engine's loop)."""
    return await asyncio.wrap_future(fut)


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
    """The "approve download" popup: shows what will be downloaded (title, thumbnail, size or qualities)
    and starts it with one click. Opens on top of the browser."""

    def __init__(self, manager: DownloadManager, url: str = "", parent=None, referer: str = "",
                 cookies: str = "", filename: str = "", kind: str | None = None):
        super().__init__(None)  # own top-level window, so it can pop up over the browser
        self.m = manager
        self.forced_kind = kind  # "site" when the browser says it's a video page or stream
        self.referer, self.cookies = referer, cookies
        self._initial_url = url
        self._info = None
        self._bridges = []
        s = manager.settings
        self.setWindowTitle("Barq: new download")
        self.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        from .theme import PALETTES, app_icon
        self.setWindowIcon(app_icon())
        self.c = PALETTES[s.theme]
        self.setMinimumWidth(600)

        lay = QVBoxLayout(self)
        lay.setSpacing(14)
        lay.setContentsMargins(22, 20, 22, 18)

        # Header card: thumbnail/icon + title + details
        card = QWidget(objectName="Details")
        ch = QHBoxLayout(card)
        ch.setContentsMargins(14, 14, 14, 14)
        ch.setSpacing(14)
        self.thumb = QLabel()
        self.thumb.setFixedSize(176, 99)
        self.thumb.setAlignment(Qt.AlignCenter)
        self.thumb.setStyleSheet(f"background:{self.c['panel2']}; border-radius:8px;")
        ch.addWidget(self.thumb)
        tv = QVBoxLayout()
        tv.setSpacing(4)
        self.title = QLabel("Looking up…", objectName="Big")
        self.title.setWordWrap(True)
        self.title.setMaximumHeight(52)
        self.sub = QLabel("", objectName="Muted")
        self.sub.setWordWrap(True)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        tv.addWidget(self.title)
        tv.addWidget(self.sub)
        tv.addStretch()
        tv.addWidget(self.status)
        ch.addLayout(tv, 1)
        lay.addWidget(card)

        # Duplicate warning
        self.dup = QWidget(objectName="Warn")
        self.dup.setAttribute(Qt.WA_StyledBackground, True)
        dl = QHBoxLayout(self.dup)
        dl.setContentsMargins(12, 8, 8, 8)
        self.dup_text = QLabel("")
        self.dup_text.setWordWrap(True)
        dl.addWidget(self.dup_text, 1)
        self.dup_open = QPushButton("Open existing file")
        self.dup_open.clicked.connect(self._open_dup)
        dl.addWidget(self.dup_open)
        self.dup.setVisible(False)
        lay.addWidget(self.dup)
        self._dup = None

        # "This is the expired download X": continue it instead of starting over
        self.relink = QWidget(objectName="Warn")
        self.relink.setAttribute(Qt.WA_StyledBackground, True)
        rl = QHBoxLayout(self.relink)
        rl.setContentsMargins(12, 8, 8, 8)
        self.relink_text = QLabel("")
        self.relink_text.setWordWrap(True)
        rl.addWidget(self.relink_text, 1)
        self.relink_btn = QPushButton("Continue that download", objectName="Primary")
        self.relink_btn.clicked.connect(self._do_relink)
        rl.addWidget(self.relink_btn)
        self.relink.setVisible(False)
        lay.addWidget(self.relink)
        self._relink_item = None

        # Quality chips (video sites)
        self.quality_box = QWidget()
        qv = QVBoxLayout(self.quality_box)
        qv.setContentsMargins(0, 0, 0, 0)
        qv.setSpacing(6)
        ql = QLabel("QUALITY", objectName="SectionTitle")
        ql.setContentsMargins(0, 0, 0, 0)
        qv.addWidget(ql)
        self.chips_row = QGridLayout()
        self.chips_row.setSpacing(8)
        qv.addLayout(self.chips_row)
        self.chip_group = QButtonGroup(self)
        self.chip_group.setExclusive(True)
        self.playlist = QCheckBox("Download the whole playlist")
        self.playlist.setVisible(False)
        qv.addWidget(self.playlist)
        # Extras (video sites): subtitles, chapters, cover image
        self.extras = QWidget()
        xl = QHBoxLayout(self.extras)
        xl.setContentsMargins(0, 2, 0, 0)
        xl.setSpacing(12)
        xl.addWidget(QLabel("Subtitles"))
        self.subs = QComboBox()
        self.subs.setMinimumWidth(200)
        self.subs.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.subs.setMinimumContentsLength(16)
        xl.addWidget(self.subs)
        self.chapters = QCheckBox("Chapters")
        self.chapters.setToolTip("Keep the video's chapters so your player can jump between parts")
        self.chapters.setChecked(s.embed_chapters)
        self.cover = QCheckBox("Cover image")
        self.cover.setToolTip("Use the video thumbnail as the file's cover picture")
        self.cover.setChecked(s.embed_cover)
        xl.addWidget(self.chapters)
        xl.addWidget(self.cover)
        xl.addStretch()
        qv.addWidget(self.extras)
        lay.addWidget(self.quality_box)
        self.quality_box.setVisible(False)

        # Where to save
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(10)
        self.url = QLineEdit(url)
        self.url.setPlaceholderText("Paste a link: file, video page, YouTube, playlist…")
        form.addRow("Link", self.url)
        self.name = QLineEdit(filename)
        self.name.setPlaceholderText("Automatic")
        form.addRow("Save as", self.name)
        self.folder = QLineEdit("")
        self.folder.setPlaceholderText(f"Automatic: {s.download_dir}\\<type>")
        form.addRow("Folder", folder_row(self, self.folder))
        self.after = QComboBox()
        self.after.addItem("Keep as is", "")
        from ..postprocess.convert import PRESETS
        for p in PRESETS.values():
            self.after.addItem(f"Convert to {p.label}  ·  {p.description}", p.key)
        self.after.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.after.setMinimumContentsLength(20)
        form.addRow("After download", self.after)
        lay.addLayout(form)

        # More options (collapsed)
        self.more_btn = QPushButton("More options ▾", objectName="Link")
        self.more_btn.setFlat(True)
        self.more_btn.setCursor(Qt.PointingHandCursor)
        self.more_btn.clicked.connect(self._toggle_more)
        lay.addWidget(self.more_btn, 0, Qt.AlignLeft)
        self.more = QWidget()
        mf = QFormLayout(self.more)
        mf.setContentsMargins(0, 0, 0, 0)
        mf.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.conns = QSpinBox()
        self.conns.setRange(1, 32)
        self.conns.setValue(s.connections)
        self.limit = QLineEdit()
        self.limit.setPlaceholderText("Unlimited (e.g. 500K, 2M)")
        crow = QHBoxLayout()
        crow.addWidget(self.conns)
        crow.addWidget(QLabel("Speed limit"))
        crow.addWidget(self.limit, 1)
        mf.addRow("Connections", crow)
        self.checksum = QLineEdit()
        self.checksum.setPlaceholderText("Optional, e.g. sha256:3a7bd3e2…")
        mf.addRow("Checksum", self.checksum)
        self.queue = QComboBox()
        for q in manager.queues():
            self.queue.addItem(q.name, q.id)
        mf.addRow("Queue", self.queue)
        self.more.setVisible(False)
        lay.addWidget(self.more)

        btns = QHBoxLayout()
        btns.addStretch()
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        later = QPushButton("Download later")
        later.clicked.connect(lambda: self._accept(False))
        self.start_btn = QPushButton("  Download now", objectName="Primary")
        from .theme import icon
        self.start_btn.setIcon(icon("download", "#ffffff", 18))
        self.start_btn.setMinimumHeight(36)
        self.start_btn.setDefault(True)
        self.start_btn.clicked.connect(lambda: self._accept(True))
        for b in (cancel, later, self.start_btn):
            btns.addWidget(b)
        lay.addLayout(btns)

        self._is_site = False
        self._lookup_timer = QTimer(self, singleShot=True, interval=350, timeout=self._lookup)
        self.url.textChanged.connect(lambda: self._lookup_timer.start())
        self._lookup()

    # ----------------------------------------------------------------- helpers
    def _toggle_more(self):
        v = not self.more.isVisible()
        self.more.setVisible(v)
        self.more_btn.setText("Fewer options ▴" if v else "More options ▾")
        self.adjustSize()

    def _set_icon_thumb(self, name: str):
        from .theme import icon
        self.thumb.setPixmap(icon(name, self.c["muted"], 44).pixmap(44, 44))

    def _set_status(self, text: str, kind: str = "muted"):
        color = {"ok": self.c["ok"], "err": self.c["err"], "warn": self.c["warn"]}.get(kind, self.c["muted"])
        self.status.setStyleSheet(f"color:{color};")
        self.status.setText(text)

    def _clear_chips(self):
        for b in self.chip_group.buttons():
            self.chip_group.removeButton(b)
            b.deleteLater()
        while self.chips_row.count():
            it = self.chips_row.takeAt(0)
            if it.widget():
                it.widget().deleteLater()

    def _add_chip(self, text: str, value, checked=False):
        b = QPushButton(text, objectName="Chip")
        b.setCheckable(True)
        b.setChecked(checked)
        b.setProperty("value", value)
        b.setCursor(Qt.PointingHandCursor)
        b.setMinimumHeight(48)
        n = len(self.chip_group.buttons())
        self.chip_group.addButton(b)
        self.chips_row.addWidget(b, n // 4, n % 4)

    def _show_qualities(self, heights: list[int], sizes: dict):
        self._clear_chips()
        pref = self.m.settings.video_quality or 0
        shown = [h for h in (2160, 1440, 1080, 720, 480, 360) if not heights or h in heights][:5]
        default = next((h for h in shown if not pref or h <= pref), shown[-1] if shown else 0)
        for h in shown:
            size = sizes.get(h)
            label = f"{'4K' if h == 2160 else f'{h}p'}" + (f"\n{fmt.size(size)}" if size else "")
            self._add_chip(label, h, h == default)
        a = sizes.get(0)
        self._add_chip("Audio only (MP3)" + (f"\n{fmt.size(a)}" if a else ""), -1, not shown)
        if self.subs.count() == 0:
            self._show_subtitles(None)
        self.quality_box.setVisible(True)

    def _show_subtitles(self, subs: dict | None = None, auto: dict | None = None):
        """Fill the subtitle picker. None = not looked up yet (use the default from Settings)."""
        self.subs.clear()
        default = [x.strip() for x in self.m.settings.subtitle_langs.split(",") if x.strip()]
        if subs is None:
            self.subs.addItem("From settings" if default else "None", None)
            return
        self.subs.addItem("None", "")
        for code, name in sorted(subs.items(), key=lambda kv: kv[1].lower()):
            self.subs.addItem(name, code)
        for code, name in sorted(auto.items(), key=lambda kv: (not kv[0].endswith("-orig"), kv[1].lower())):
            if code not in subs:
                self.subs.addItem(f"{name} (auto)", code)
        if len(subs) + len(auto) > 1:
            self.subs.addItem("All listed above", ",".join([*subs, *[c for c in auto if c not in subs]]))
        for i in range(1, self.subs.count()):
            code = self.subs.itemData(i) or ""
            if "," not in code and code.split("-")[0] in default:
                self.subs.setCurrentIndex(i)
                break
        if self.subs.count() == 1:
            self.subs.setItemText(0, "None available")

    def _load_thumbnail(self, url: str):
        import httpx

        async def get():
            async with httpx.AsyncClient(follow_redirects=True, timeout=10) as c:
                r = await c.get(url)
                r.raise_for_status()
                return r.content

        def show(data):
            if isinstance(data, Exception):
                return
            from PySide6.QtGui import QPainter, QPainterPath, QPixmap
            pm = QPixmap()
            if not pm.loadFromData(data):
                return
            w, h = self.thumb.width(), self.thumb.height()
            pm = pm.scaled(w, h, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            pm = pm.copy((pm.width() - w) // 2, (pm.height() - h) // 2, w, h)
            out = QPixmap(w, h)
            out.fill(Qt.transparent)
            p = QPainter(out)
            p.setRenderHint(QPainter.Antialiasing)
            path = QPainterPath()
            path.addRoundedRect(0, 0, w, h, 8, 8)
            p.setClipPath(path)
            p.drawPixmap(0, 0, pm)
            p.end()
            self.thumb.setPixmap(out)
        self._bridges.append(run_bg(get, show))

    # ------------------------------------------------------------------ lookup
    def _lookup(self):
        url = self.url.text().strip()
        from ..core.manager import is_stream_manifest
        from ..sites import is_supported_site
        self._is_site = bool(url) and (is_supported_site(url) or is_stream_manifest(url)
                                       or (self.forced_kind == "site" and url == self._initial_url))
        self.quality_box.setVisible(False)
        self.relink.setVisible(False)
        self.subs.clear()
        from ..sites.torrent import is_torrent
        if is_torrent(url):
            self._lookup_torrent(url)
            return
        if not url.lower().startswith(("http://", "https://")):
            self.title.setText("Paste a link to download")
            self.sub.setText("")
            self._set_status("")
            self._set_icon_thumb("link")
            return
        self.title.setText(self.name.text() or "Looking up…")
        self.sub.setText(url)
        self._check_duplicate(url)
        self._set_status("Checking the link…")
        if self._is_site:
            self._lookup_site(url)
        else:
            self._lookup_file(url)

    def _lookup_torrent(self, url: str):
        from ..sites.torrent import magnet_name
        self._is_site = False
        self._set_icon_thumb("magnet")
        self._check_duplicate(url)
        if url.lower().startswith("magnet:"):
            self.title.setText(self.name.text() or magnet_name(url) or "Magnet link")
            self.sub.setText("Torrent  ·  the file list comes from other people sharing it")
            self._set_status("Ready", "ok")
            return
        self.title.setText(Path(url.split("?")[0]).name)
        self.sub.setText("Torrent file")

        async def read():
            import libtorrent as lt
            if url.lower().startswith(("http://", "https://")):
                import httpx
                async with httpx.AsyncClient(follow_redirects=True, timeout=20) as c:
                    r = await c.get(url)
                    r.raise_for_status()
                    data = r.content
            else:
                data = Path(url).read_bytes()
            ti = lt.torrent_info(lt.bdecode(data))
            return ti.name(), ti.total_size(), ti.num_files()

        def show(res):
            if url != self.url.text().strip():
                return
            if isinstance(res, Exception):
                self._set_status(f"Couldn't read the torrent: {str(res)[:140]}", "err")
                return
            name, size, n = res
            self.title.setText(name)
            self.sub.setText(f"Torrent  ·  {fmt.size(size)}  ·  {n} file{'s' if n != 1 else ''}")
            self._set_status("Ready", "ok")
        self._bridges.append(run_bg(read, show))

    def _lookup_site(self, url: str):
        from ..sites import fetch_info
        self._set_icon_thumb("video")

        def show(res):
            if url != self.url.text().strip():
                return
            if isinstance(res, Exception):
                self.title.setText(self.name.text() or "Video")
                self._set_status(f"Couldn't read the video details: {str(res)[:140]}", "warn")
                self._show_qualities([], {})
                return
            self._info = res
            if res.is_playlist:
                self.title.setText(res.title)
                self.sub.setText(f"Playlist · {res.entries} videos")
                self.playlist.setVisible(True)
                self.playlist.setChecked(True)
                self._show_qualities([], {})
                self._set_status("Ready", "ok")
                return
            self.title.setText(res.title)
            bits = [b for b in (res.site, fmt.duration(res.duration)) if b]
            self.sub.setText("  ·  ".join(bits))
            self._show_qualities(res.heights, res.sizes)
            self._show_subtitles(res.subtitles, res.auto_subtitles)
            self.chapters.setText(f"Chapters ({res.chapters})" if res.chapters else "Chapters")
            self.chapters.setEnabled(bool(res.chapters))
            self._set_status("Ready: pick a quality and press Download now", "ok")
            if res.thumbnail:
                self._load_thumbnail(res.thumbnail)
        self._bridges.append(run_bg(lambda: fetch_info(url), show))

    def _lookup_file(self, url: str):
        from ..core.settings import category_for
        from ..engine import probe_url
        from .model import CATEGORY_ICON

        def show(res):
            if url != self.url.text().strip():
                return
            if isinstance(res, Exception):
                self.title.setText(self.name.text() or url.rsplit("/", 1)[-1][:80] or url)
                self._set_status(f"Couldn't reach the server: {str(res)[:140]}", "err")
                self._set_icon_thumb("alert")
                return
            if res.content_type.split(";")[0].strip().lower() in ("text/html", "application/xhtml+xml") \
                    and not url.split("?")[0].lower().endswith((".htm", ".html")):
                # It's a web page, not a file: look for the video on it.
                self.forced_kind = "site"
                self._initial_url = url
                self._is_site = True
                self._lookup_site(url)
                return
            name = self.name.text() or res.filename
            self._offer_relink(res.filename, res.size)
            self.title.setText(name)
            if not self.name.text():
                self.name.setPlaceholderText(res.filename)
            self.sub.setText(f"{fmt.size(res.size)}  ·  {category_for(name)}  ·  {res.url.split('/')[2]}")
            self._set_icon_thumb(CATEGORY_ICON.get(category_for(name), "file"))
            if res.resumable:
                self._set_status("Ready · can pause and resume", "ok")
            else:
                self._set_status("Ready · this server doesn't allow pause and resume", "warn")
        headers = {"Referer": self.referer} if self.referer else {}
        if self.cookies:
            headers["Cookie"] = self.cookies
        self._bridges.append(run_bg(lambda: probe_url(url, headers), show))

    def _offer_relink(self, filename: str, size: int):
        it = self.m.find_expired_match(filename, size)
        self._relink_item = it
        self.relink.setVisible(bool(it))
        if it:
            have = fmt.size(it.downloaded) if it.downloaded > 0 else "part"
            self.relink_text.setText(f"<b>This is the download whose link expired</b> ({have} already saved). "
                                     "Continue it with this new link instead of starting over?")
            self.adjustSize()

    def _do_relink(self):
        it = self._relink_item
        if not it:
            return
        self.relink_btn.setEnabled(False)
        self._set_status("Checking that it's the same file…")
        fut = self.m.refresh_link(it.id, self.url.text().strip(), self.referer, self.cookies)

        def done(reason):
            self.relink_btn.setEnabled(True)
            if isinstance(reason, Exception):
                reason = str(reason)
            if reason:
                self._set_status(f"Can't continue that download: {reason}", "warn")
                self.relink.setVisible(False)
            else:
                self.accept()
        self._bridges.append(run_bg(lambda: _wait(fut), done))

    def _check_duplicate(self, url: str):
        d = self.m.find_duplicate(url)
        self._dup = d
        if not d:
            self.dup.setVisible(False)
            self.start_btn.setText("  Download now")
            return
        exists = bool(d.get("dest")) and Path(d["dest"]).exists()
        when = fmt.when(d.get("when") or 0)
        if d["status"] == "completed":
            msg = f"<b>You already downloaded this</b> ({when})."
            msg += " The file is still on your PC." if exists else " The file was moved or deleted."
        else:
            msg = f"<b>This link is already in your list</b> ({d['status']}, added {when})."
        self.dup_text.setText(msg)
        self.dup_open.setVisible(exists)
        self.dup.setVisible(True)
        self.start_btn.setText("  Download again")

    def _open_dup(self):
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        if self._dup and self._dup.get("dest"):
            QDesktopServices.openUrl(QUrl.fromLocalFile(self._dup["dest"]))
            self.reject()

    # ------------------------------------------------------------------ accept
    def _accept(self, start: bool):
        url = self.url.text().strip()
        from ..sites.torrent import is_torrent
        if not (url.lower().startswith(("http://", "https://", "ftp://")) or is_torrent(url)):
            self._set_status("Please enter a valid link starting with http:// or https://", "err")
            return
        opts = dict(filename=self.name.text().strip(), dest_dir=self.folder.text().strip(),
                    connections=self.conns.value(), speed_limit=fmt.parse_speed(self.limit.text()),
                    checksum=self.checksum.text().strip(), referer=self.referer, cookies=self.cookies,
                    convert_to=self.after.currentData() or "", queue=self.queue.currentData() or "main")
        if self._is_site:
            b = self.chip_group.checkedButton()
            v = b.property("value") if b else -2
            opts.update(kind="site", audio_only=(v == -1), max_height=v if v and v > 0 else -1,
                        playlist=self.playlist.isVisible() and self.playlist.isChecked(),
                        sub_langs=self.subs.currentData(), cover=self.cover.isChecked(),
                        chapters=self.chapters.isChecked() if self.chapters.isEnabled() else None)
        self.m.add(url, start=start, **opts)
        self.accept()


class HistoryDialog(QDialog):
    """Everything downloaded before, even items removed from the list: search, open, download again."""

    def __init__(self, manager: DownloadManager, parent=None):
        super().__init__(parent)
        from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QTableWidget, QTableWidgetItem
        self._QTableWidgetItem = QTableWidgetItem
        self.m = manager
        self.setWindowTitle("Download history")
        self.resize(860, 520)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 20, 20, 20)
        top = QHBoxLayout()
        t = QLabel("Download history", objectName="Big")
        top.addWidget(t)
        top.addStretch()
        self.search = QLineEdit(objectName="Search")
        self.search.setPlaceholderText("Search history")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._fill)
        top.addWidget(self.search)
        lay.addLayout(top)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["File", "Size", "Finished", "Status"])
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setDefaultSectionSize(36)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.Stretch)
        hh.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        for i, w in ((1, 90), (2, 150), (3, 90)):
            self.table.setColumnWidth(i, w)
        self.table.doubleClicked.connect(lambda *_: self._open())
        lay.addWidget(self.table, 1)
        row = QHBoxLayout()
        clear = QPushButton("Clear history")
        clear.clicked.connect(self._clear)
        row.addWidget(clear)
        row.addStretch()
        for text, fn in (("Show in folder", self._reveal), ("Download again", self._again),
                         ("Open", self._open)):
            b = QPushButton(text, objectName="Primary" if text == "Open" else "")
            b.clicked.connect(fn)
            row.addWidget(b)
        lay.addLayout(row)
        self._fill()

    def _fill(self, *_):
        self.rows = self.m.history.search(self.search.text())[:2000]
        self.table.setRowCount(len(self.rows))
        for r, e in enumerate(self.rows):
            vals = [e.filename or e.url, fmt.size(e.size), fmt.when(e.completed_at),
                    "On disk" if e.exists else "Missing"]
            for c, v in enumerate(vals):
                it = self._QTableWidgetItem(v)
                it.setToolTip(e.dest or e.url)
                self.table.setItem(r, c, it)

    def _current(self):
        r = self.table.currentRow()
        return self.rows[r] if 0 <= r < len(self.rows) else None

    def _open(self):
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        e = self._current()
        if e and e.exists:
            QDesktopServices.openUrl(QUrl.fromLocalFile(e.dest))

    def _reveal(self):
        import subprocess
        import sys
        e = self._current()
        if e and e.exists:
            if sys.platform == "win32":
                subprocess.Popen(["explorer", "/select,", e.dest])
            else:
                from PySide6.QtCore import QUrl
                from PySide6.QtGui import QDesktopServices
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(e.dest).parent)))

    def _again(self):
        e = self._current()
        if e:
            self.m.add(e.url)
            self.accept()

    def _clear(self):
        from PySide6.QtWidgets import QMessageBox
        if QMessageBox.question(self, "Clear history", "Forget all past downloads? Files stay on disk.") \
                == QMessageBox.Yes:
            self.m.history.clear()
            self._fill()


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
        self.sublangs = QLineEdit(settings.subtitle_langs)
        self.sublangs.setPlaceholderText("None (e.g. en, ar, tr)")
        f.addRow("Subtitle languages", self.sublangs)
        self.emb_ch = QCheckBox("Keep chapters (jump between parts in your player)")
        self.emb_ch.setChecked(settings.embed_chapters)
        f.addRow("", self.emb_ch)
        self.emb_cov = QCheckBox("Use the thumbnail as the cover image")
        self.emb_cov.setChecked(settings.embed_cover)
        f.addRow("", self.emb_cov)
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
        self.sched = QCheckBox("Main queue: only download between these times")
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

        # Updates
        up = QWidget()
        uf = QFormLayout(up)
        uf.setContentsMargins(16, 16, 16, 16)
        uf.setVerticalSpacing(12)
        from ..core.updater import build_info, current_ytdlp_version
        bi = build_info()
        uf.addRow("Barq version", QLabel(bi["version"] + (f"  ({bi['commit'][:7]})" if bi["commit"] else "")))
        uf.addRow("YouTube support", QLabel(current_ytdlp_version()))
        self.auto_update = QCheckBox("Keep Barq and YouTube support up to date automatically")
        self.auto_update.setChecked(settings.auto_update)
        uf.addRow("", self.auto_update)
        self.token = QLineEdit(settings.update_token)
        self.token.setEchoMode(QLineEdit.Password)
        self.token.setPlaceholderText("Only needed while the GitHub repository is private")
        uf.addRow("GitHub token", self.token)
        self.check_now = QPushButton("Check for updates now")
        self.check_now.clicked.connect(self._check_now)
        self.update_status = QLabel("", objectName="Muted")
        self.update_status.setWordWrap(True)
        uf.addRow("", self.check_now)
        uf.addRow("", self.update_status)
        tabs.addTab(up, "Updates")

        bb = QDialogButtonBox()
        ok = bb.addButton("Save", QDialogButtonBox.AcceptRole)
        ok.setObjectName("Primary")
        bb.addButton(QDialogButtonBox.Cancel)
        bb.accepted.connect(self._save)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _check_now(self):
        win = self.parent()
        self.s.update_token = self.token.text().strip()
        if not hasattr(win, "check_updates"):
            return
        self.update_status.setText("Checking…")
        win.check_updates(manual=True)
        QTimer.singleShot(6000, lambda: self.update_status.setText(
            "\n".join(getattr(win, "_update_msg", [])) or "Still checking… a banner appears if an update is found."))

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
        s.subtitle_langs = ",".join(x.strip().lower() for x in self.sublangs.text().replace(" ", ",").split(",")
                                    if x.strip())
        s.embed_chapters = self.emb_ch.isChecked()
        s.embed_cover = self.emb_cov.isChecked()
        s.cookies_from_browser = self.cookies.currentData()
        s.schedule_enabled = self.sched.isChecked()
        s.schedule_start = self.start_t.time().toString("HH:mm")
        s.schedule_stop = self.stop_t.time().toString("HH:mm")
        s.schedule_days = [i for i, cb in enumerate(self.days) if cb.isChecked()]
        s.when_queue_done = self.when_done.currentData()
        s.auto_update = self.auto_update.isChecked()
        s.update_token = self.token.text().strip()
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


class QueueDialog(QDialog):
    """Create or edit a queue: name, how many at once, speed limit, time window."""

    def __init__(self, queue, parent=None):
        super().__init__(parent)
        from ..core.queues import MAIN
        self.q = queue
        is_main = queue.id == MAIN
        self.setWindowTitle("Queue")
        self.setMinimumWidth(600)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(12)
        lay.addWidget(QLabel("Edit queue" if queue.name else "New queue", objectName="Big"))
        f = QFormLayout()
        f.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        f.setVerticalSpacing(10)
        self.name = QLineEdit(queue.name)
        self.name.setPlaceholderText("e.g. Night, Movies, Work")
        self.name.setEnabled(not is_main)
        f.addRow("Name", self.name)
        self.max_active = QSpinBox()
        self.max_active.setRange(0, 20)
        self.max_active.setSpecialValueText("No limit")
        self.max_active.setValue(queue.max_active)
        self.limit = QLineEdit("" if not queue.speed_limit else fmt.size(queue.speed_limit)
                               .replace(" ", "").replace("B", "").replace(".0", ""))
        self.limit.setPlaceholderText("Unlimited (e.g. 500K, 2M)")
        if not is_main:  # the main queue uses the app-wide limits from Settings
            f.addRow("Downloads at once", self.max_active)
            f.addRow("Speed limit (/s)", self.limit)
        self.sched = QCheckBox("Only download between these times")
        self.sched.setChecked(queue.schedule_enabled)
        f.addRow("", self.sched)
        times = QHBoxLayout()
        self.start_t = QTimeEdit(QTime.fromString(queue.start, "HH:mm"))
        self.start_t.setDisplayFormat("HH:mm")
        self.stop_t = QTimeEdit(QTime.fromString(queue.stop, "HH:mm"))
        self.stop_t.setDisplayFormat("HH:mm")
        times.addWidget(self.start_t)
        times.addWidget(QLabel("to"))
        times.addWidget(self.stop_t)
        times.addStretch()
        f.addRow("From", times)
        days = QHBoxLayout()
        days.setSpacing(14)
        self.days = []
        for i, d in enumerate(("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")):
            cb = QCheckBox(d)
            cb.setChecked(i in queue.days)
            self.days.append(cb)
            days.addWidget(cb)
        days.addStretch()
        f.addRow("Days", days)
        lay.addLayout(f)
        hint = QLabel("Downloads in this queue wait outside these times and continue where they stopped "
                      "when the time comes. Drag downloads in the list to change which one starts first.",
                      objectName="Muted")
        hint.setWordWrap(True)
        lay.addWidget(hint)

        def toggle():
            for w in (self.start_t, self.stop_t, *self.days):
                w.setEnabled(self.sched.isChecked())
        self.sched.toggled.connect(toggle)
        toggle()
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _ok(self):
        name = self.name.text().strip()
        if not name:
            self.name.setFocus()
            return
        q = self.q
        q.name = name
        q.max_active = self.max_active.value()
        q.speed_limit = fmt.parse_speed(self.limit.text())
        q.schedule_enabled = self.sched.isChecked()
        q.start = self.start_t.time().toString("HH:mm")
        q.stop = self.stop_t.time().toString("HH:mm")
        q.days = [i for i, cb in enumerate(self.days) if cb.isChecked()]
        self.accept()


class RefreshLinkDialog(QDialog):
    """Continue a download whose link expired, using a fresh link to the same file."""

    def __init__(self, manager: DownloadManager, item: Item, parent=None):
        super().__init__(parent)
        self.m, self.it = manager, item
        self.setWindowTitle("Continue with a new link")
        self.setMinimumWidth(560)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(10)
        lay.addWidget(QLabel("Continue with a new link", objectName="Big"))
        done = f"{fmt.size(item.downloaded)} of {fmt.size(item.size)}" if item.size > 0 else "part of it"
        txt = QLabel(
            f"<b>{item.filename or item.url}</b> stopped because its download link expired "
            f"({done} is already saved).<br><br>"
            "1. Open the page you downloaded it from and click its download button again. "
            "Barq notices it's the same file and offers to continue.<br>"
            "2. Or copy the new link and paste it here.")
        txt.setWordWrap(True)
        lay.addWidget(txt)
        self.url = QLineEdit()
        self.url.setPlaceholderText("Paste the new download link")
        from PySide6.QtGui import QGuiApplication
        clip = QGuiApplication.clipboard().text().strip()
        if clip.startswith(("http://", "https://")) and clip != item.url and "\n" not in clip:
            self.url.setText(clip)
        lay.addWidget(self.url)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        lay.addWidget(self.status)
        btns = QHBoxLayout()
        page = item.referer or item.url.split("/", 3)[0] + "//" + item.url.split("/", 3)[2]
        open_page = QPushButton("Open the download page")
        open_page.setToolTip(page)
        open_page.clicked.connect(lambda: self._open(page))
        btns.addWidget(open_page)
        btns.addStretch()
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        self.go = QPushButton("Continue download", objectName="Primary")
        self.go.setDefault(True)
        self.go.clicked.connect(self._go)
        btns.addWidget(cancel)
        btns.addWidget(self.go)
        lay.addLayout(btns)
        self._bridges = []

    def _open(self, url: str):
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl(url))
        self.reject()

    def _go(self):
        url = self.url.text().strip()
        if not url.startswith(("http://", "https://")):
            self.status.setText("Paste a link that starts with http:// or https://")
            return
        self.go.setEnabled(False)
        self.status.setText("Checking that it's the same file…")
        fut = self.m.refresh_link(self.it.id, url)

        def done(reason):
            self.go.setEnabled(True)
            if isinstance(reason, Exception):
                reason = str(reason)
            if reason:
                self.status.setText(f"Can't continue with this link: {reason}")
            else:
                self.accept()
        self._bridges.append(run_bg(lambda: _wait(fut), done))
