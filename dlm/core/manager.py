"""The download queue: runs downloads on a background asyncio loop, persists them, and schedules them.

The UI never blocks: it calls the thread-safe public methods here, and reads
``items`` (plain attributes) on a timer to refresh the table.
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

from ..engine.downloader import Downloader, DownloadError, Progress
from ..engine.models import Status
from ..engine.ratelimit import RateLimiter
from ..postprocess.video import VideoFixError, fix_video, is_video
from .settings import Settings, app_dir, category_for


@dataclass
class Item:
    url: str
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    kind: str = "direct"  # direct | site
    filename: str = ""
    dest: str = ""  # full path once known
    dest_dir: str = ""  # explicit folder chosen by the user ("" = automatic by category)
    status: str = Status.QUEUED.value
    size: int = -1
    downloaded: int = 0
    error: str = ""
    added_at: float = field(default_factory=time.time)
    completed_at: float = 0.0
    connections: int = 0  # 0 = use settings
    speed_limit: int = 0  # per-download, bytes/sec
    max_height: int = -1  # sites: -1 = use settings, 0 = best
    audio_only: bool = False
    playlist: bool = False
    referer: str = ""
    cookies: str = ""
    checksum: str = ""
    note: str = ""  # e.g. "Video fixed for instant seeking"
    sub_langs: str | None = None  # sites: "en,ar"; None = settings default; "" = none
    chapters: bool | None = None  # sites: None = settings default
    cover: bool | None = None  # sites: None = settings default
    convert_to: str = ""  # preset key to convert to after download (see postprocess.convert.PRESETS)
    # Runtime only (not saved):
    speed: float = field(default=0.0, metadata={"runtime": True})
    active_conns: int = field(default=0, metadata={"runtime": True})
    segments: list = field(default_factory=list, metadata={"runtime": True})

    @property
    def category(self) -> str:
        return category_for(self.filename or self.url.split("?")[0])

    @property
    def eta(self) -> float | None:
        if self.size <= 0 or self.speed <= 0:
            return None
        return (self.size - self.downloaded) / self.speed

    @property
    def percent(self) -> float:
        return 100.0 * self.downloaded / self.size if self.size > 0 else 0.0

    def to_json(self) -> dict:
        d = asdict(self)
        for k in ("speed", "active_conns", "segments"):
            d.pop(k)
        return d


EventCallback = Callable[[str, Item], None]  # ("added"|"updated"|"completed"|"failed"|"removed"|"queue_done", item)


FETCHING = "Fetching video info..."


def is_stream_manifest(url: str) -> bool:
    """HLS (.m3u8) and DASH (.mpd) playlists are videos split into many pieces: yt-dlp assembles them."""
    path = url.split("?", 1)[0].split("#", 1)[0].lower()
    return path.endswith((".m3u8", ".mpd"))


class DownloadManager:
    def __init__(self, settings: Settings | None = None, db_path: Path | None = None):
        self.settings = settings or Settings.load()
        self.db_path = db_path or app_dir() / "downloads.json"
        self.items: dict[str, Item] = {}
        self.listeners: list[EventCallback] = []
        self._running: dict[str, object] = {}  # id -> Downloader | SiteDownloader
        self._tasks: dict[str, asyncio.Task] = {}
        self._limiter = RateLimiter(self.settings.global_speed_limit or None)
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, name="dlm-engine", daemon=True)
        self._dirty = False
        self._last_schedule_minute = ""
        self._had_work = False
        from .history import History
        self.history = History(self.db_path.parent / "history.jsonl")
        self._load()

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> None:
        self._thread.start()
        self._bg = asyncio.run_coroutine_threadsafe(self._background(), self._loop)

    def start_browser_bridge(self, on_add) -> None:
        """Listen for links sent by the browser extension. ``on_add`` runs on the engine thread."""
        from .browser_bridge import BrowserBridge
        self.bridge = BrowserBridge(
            self.settings.browser_port, on_add,
            lambda: {"active": sum(1 for i in self.items.values() if i.status == Status.DOWNLOADING.value)})
        asyncio.run_coroutine_threadsafe(self.bridge.start(), self._loop)

    def shutdown(self) -> None:
        """Pause everything (keeping progress) and save. Called when the app exits."""
        fut = asyncio.run_coroutine_threadsafe(self._pause_all_and_wait(), self._loop)
        try:
            fut.result(timeout=10)
        except Exception:  # noqa: BLE001
            pass
        if getattr(self, "_bg", None):
            self._bg.cancel()
        self._save()
        self._loop.call_soon_threadsafe(self._loop.stop)

    # ------------------------------------------------------------- public (thread-safe)
    def add(self, url: str, start: bool = True, **opts) -> Item:
        from ..sites import is_supported_site
        kind = opts.pop("kind", None) or ("site" if is_supported_site(url) or is_stream_manifest(url) else "direct")
        item = Item(url=url.strip(), kind=kind, **opts)
        if not start:
            item.status = Status.PAUSED.value
        self.items[item.id] = item
        self._emit("added", item)
        self._dirty = True
        self._call(self._pump)
        return item

    def find_duplicate(self, url: str) -> dict | None:
        """Was this link (or the same video) downloaded or added before?"""
        from .history import normalize_url
        key = normalize_url(url)
        for it in sorted(self.items.values(), key=lambda i: -i.added_at):
            if it.status != Status.FAILED.value and normalize_url(it.url) == key:
                return {"where": "list", "item": it, "dest": it.dest, "status": it.status,
                        "when": it.completed_at or it.added_at}
        e = self.history.find(url)
        if e:
            return {"where": "history", "entry": e, "dest": e.dest, "status": "completed", "when": e.completed_at}
        return None

    def resume(self, item_id: str) -> None:
        def go():
            it = self.items.get(item_id)
            if it and it.status in (Status.PAUSED.value, Status.FAILED.value):
                it.status = Status.QUEUED.value
                it.error = ""
                self._emit("updated", it)
                self._pump()
        self._call(go)

    def pause(self, item_id: str) -> None:
        def go():
            it = self.items.get(item_id)
            if not it:
                return
            if item_id in self._running:
                self._running[item_id].pause()
            elif it.status == Status.QUEUED.value:
                it.status = Status.PAUSED.value
                self._emit("updated", it)
        self._call(go)

    def resume_all(self) -> None:
        for i in list(self.items):
            self.resume(i)

    def pause_all(self) -> None:
        for i in list(self.items):
            self.pause(i)

    def remove(self, item_id: str, delete_file: bool = False) -> None:
        async def go():
            it = self.items.get(item_id)
            if not it:
                return
            if item_id in self._running:
                self._running[item_id].pause()
                t = self._tasks.get(item_id)
                if t:
                    try:
                        await asyncio.wait_for(asyncio.shield(t), 10)
                    except Exception:  # noqa: BLE001
                        pass
            self.items.pop(item_id, None)
            if it.dest:
                for suffix in (".part", ".dlm.json"):
                    Path(it.dest + suffix).unlink(missing_ok=True)
                if delete_file:
                    Path(it.dest).unlink(missing_ok=True)
            self._dirty = True
            self._emit("removed", it)
        asyncio.run_coroutine_threadsafe(go(), self._loop)

    def redownload(self, item_id: str) -> None:
        it = self.items.get(item_id)
        if it:
            opts = {k: getattr(it, k) for k in ("kind", "dest_dir", "connections", "speed_limit", "max_height",
                                                "audio_only", "playlist", "referer", "cookies", "checksum")}
            self.add(it.url, **opts)

    def set_global_speed_limit(self, bps: int) -> None:
        self.settings.global_speed_limit = bps
        self._loop.call_soon_threadsafe(self._limiter.set_rate, bps or None)

    def set_item_speed_limit(self, item_id: str, bps: int) -> None:
        it = self.items.get(item_id)
        if not it:
            return
        it.speed_limit = bps
        d = self._running.get(item_id)
        if isinstance(d, Downloader):
            self._loop.call_soon_threadsafe(d.set_speed_limit, bps or None)
        self._dirty = True

    def fix_video_file(self, item_id: str) -> None:
        async def go():
            it = self.items.get(item_id)
            if it and it.dest and Path(it.dest).exists():
                await self._fix_video(it, force=False)
                self._emit("updated", it)
        asyncio.run_coroutine_threadsafe(go(), self._loop)

    def convert_file(self, item_id: str, preset: str) -> None:
        """Convert a finished download (e.g. to MP3). The result shows up as a new item."""
        async def go():
            it = self.items.get(item_id)
            if it and it.dest and Path(it.dest).exists():
                await self._convert(it, preset)
        asyncio.run_coroutine_threadsafe(go(), self._loop)

    async def _convert(self, it: Item, preset: str) -> None:
        from ..postprocess.convert import PRESETS, ConvertError, convert
        p = PRESETS.get(preset)
        if not p:
            return
        old_note = it.note
        old_status = it.status

        def progress(pct):
            it.note = f"Converting to {p.label}: {pct:.0f}%"
        it.status = "converting"
        progress(0)
        self._emit("updated", it)
        try:
            out = await asyncio.to_thread(convert, it.dest, preset, progress)
        except ConvertError as e:
            it.status = old_status
            it.note = f"Conversion failed: {e}"
            self._emit("updated", it)
            return
        it.status = old_status
        it.note = old_note
        new = Item(url=it.url, kind=it.kind, filename=out.name, dest=str(out), status=Status.COMPLETED.value,
                   size=out.stat().st_size, downloaded=out.stat().st_size, completed_at=time.time(),
                   note=f"Converted from {Path(it.dest).name} ({p.label})")
        self.items[new.id] = new
        self._dirty = True
        self._emit("added", new)
        self._emit("completed", new)

    def settings_changed(self) -> None:
        self.settings.save()
        self._loop.call_soon_threadsafe(self._limiter.set_rate, self.settings.global_speed_limit or None)
        self._call(self._pump)

    # ------------------------------------------------------------------- internals
    def _call(self, fn) -> None:
        self._loop.call_soon_threadsafe(fn)

    def _emit(self, kind: str, item: Item) -> None:
        for cb in list(self.listeners):
            try:
                cb(kind, item)
            except Exception:  # noqa: BLE001 - a UI bug must not kill the engine
                pass

    def _pump(self) -> None:
        active = len(self._tasks)  # tasks exist from the moment they're scheduled
        for it in sorted(self.items.values(), key=lambda i: i.added_at):
            if active >= max(1, self.settings.max_active):
                break
            if it.status == Status.QUEUED.value and it.id not in self._tasks:
                self._tasks[it.id] = self._loop.create_task(self._run_item(it))
                active += 1
                self._had_work = True

    def _folder_for(self, it: Item, name: str) -> str:
        return it.dest_dir or self.settings.folder_for(name)

    async def _run_item(self, it: Item) -> None:
        it.status = Status.DOWNLOADING.value
        it.error = ""
        self._emit("updated", it)
        try:
            if it.kind == "site":
                await self._run_site(it)
            else:
                await self._run_direct(it)
        except Exception as e:  # noqa: BLE001
            it.status = Status.FAILED.value
            it.error = str(e) or type(e).__name__
            self._emit("failed", it)
        finally:
            self._running.pop(it.id, None)
            self._tasks.pop(it.id, None)
            it.speed, it.active_conns = 0.0, 0
            self._dirty = True
            self._pump()
            if not self._tasks and self._had_work and not any(
                    i.status == Status.QUEUED.value for i in self.items.values()):
                self._had_work = False
                self._emit("queue_done", it)
                self._when_queue_done()

    def _progress_cb(self, it: Item):
        def cb(p: Progress):
            it.downloaded, it.speed, it.active_conns = p.downloaded, p.speed, p.connections
            if p.total > 0:
                it.size = p.total
        return cb

    async def _run_direct(self, it: Item) -> None:
        s = self.settings
        headers = {}
        if it.referer:
            headers["Referer"] = it.referer
        if it.cookies:
            headers["Cookie"] = it.cookies
        kw = dict(connections=it.connections or s.connections, speed_limit=it.speed_limit or None,
                  on_progress=self._progress_cb(it), headers=headers, global_limiter=self._limiter,
                  checksum=it.checksum or None)
        state_file = Path(it.dest + ".dlm.json") if it.dest else None
        if not (state_file and state_file.exists()) and await self._is_web_page(it.url, headers):
            # A web page, not a file (e.g. "download video on this page"): find the video in it instead.
            it.kind = "site"
            it.filename = "" if not it.filename.lower().endswith((".htm", ".html")) else it.filename
            return await self._run_site(it)
        if state_file and state_file.exists():
            d = Downloader.from_state_file(state_file, **kw)
        else:
            d = Downloader(it.url, it.dest_dir or s.download_dir, it.filename or None,
                           dir_resolver=lambda name: self._folder_for(it, name), **kw)
        self._running[it.id] = d

        async def track():  # copy name/size/segments into the item for the UI
            while True:
                st = d.state
                if st and st.dest:
                    it.dest, it.filename, it.size = st.dest, Path(st.dest).name, st.total_size
                    it.segments = [(g.start, g.end, g.done) for g in st.segments]
                await asyncio.sleep(0.3)
        tracker = asyncio.create_task(track())
        try:
            st = await d.run()
        finally:
            tracker.cancel()
        it.dest, it.filename = st.dest, Path(st.dest).name
        it.size, it.downloaded = st.total_size, st.downloaded
        it.segments = [(g.start, g.end, g.done) for g in st.segments]
        if st.status == Status.PAUSED:
            it.status = Status.PAUSED.value
            self._emit("updated", it)
            return
        if s.fix_videos and is_video(it.dest):
            await self._fix_video(it)
        self._complete(it)
        if it.convert_to:
            await self._convert(it, it.convert_to)

    @staticmethod
    async def _is_web_page(url: str, headers: dict) -> bool:
        path = url.split("?", 1)[0].lower()
        if path.endswith((".htm", ".html", ".php", ".asp", ".aspx")) and "/watch" not in path:
            return False  # the user really asked for a page file
        try:
            from ..engine import probe_url
            info = await probe_url(url, headers, timeout=15)
        except Exception:  # noqa: BLE001 - let the real download report the error
            return False
        return info.content_type.split(";")[0].strip().lower() in ("text/html", "application/xhtml+xml")

    async def _run_site(self, it: Item) -> None:
        from ..sites import SiteDownloader
        s = self.settings
        h = s.video_quality if it.max_height < 0 else it.max_height
        d = SiteDownloader(it.url, it.dest_dir or s.folder_for("x.mp4" if not it.audio_only else "x.mp3"),
                           max_height=h or None, audio_only=it.audio_only, playlist=it.playlist,
                           connections=it.connections or s.connections,
                           speed_limit=it.speed_limit or s.global_speed_limit or None,
                           on_progress=self._progress_cb(it),
                           cookies_from_browser=s.cookies_from_browser or None,
                           referer=it.referer or None,
                           filename=it.filename if it.filename and it.filename != FETCHING else None,
                           sub_langs=[x.strip() for x in (s.subtitle_langs if it.sub_langs is None
                                                          else it.sub_langs).split(",") if x.strip()],
                           embed_chapters=s.embed_chapters if it.chapters is None else it.chapters,
                           embed_cover=s.embed_cover if it.cover is None else it.cover)
        self._running[it.id] = d
        if not it.filename:
            it.filename = FETCHING
        status = await d.run()
        if status == Status.PAUSED:
            it.status = Status.PAUSED.value
            self._emit("updated", it)
            return
        if d.files:
            f = d.files[-1]
            it.dest, it.filename = str(f), f.name
            it.size = it.downloaded = sum(p.stat().st_size for p in d.files if p.exists())
            if len(d.files) > 1:
                it.filename = f"{len(d.files)} files ({d.files[0].parent.name})"
            if any(is_video(p) for p in d.files):
                it.note = "Video checked for instant seeking"
        self._complete(it)
        if it.convert_to and it.dest:
            await self._convert(it, it.convert_to)

    async def _fix_video(self, it: Item, force: bool = False) -> None:
        it.status = Status.VERIFYING.value
        it.note = "Checking video..."
        self._emit("updated", it)
        try:
            r = await asyncio.to_thread(fix_video, it.dest, self.settings.convert_ts_to_mp4, force)
            it.dest, it.filename = str(r.path), r.path.name
            it.size = it.downloaded = r.path.stat().st_size
            it.note = f"Video fixed for instant seeking ({r.reason})" if r.changed else "Video seeks correctly"
        except VideoFixError as e:
            it.note = f"Video check: {e}"
        if it.status == Status.VERIFYING.value:
            it.status = Status.COMPLETED.value

    def _complete(self, it: Item) -> None:
        it.status = Status.COMPLETED.value
        it.completed_at = time.time()
        it.speed = 0
        self._dirty = True
        try:
            self.history.add(it.url, it.filename, it.dest, it.size, it.completed_at)
        except OSError:
            pass
        self._emit("completed", it)

    def _when_queue_done(self) -> None:
        action = self.settings.when_queue_done
        if sys.platform != "win32" or action == "nothing":
            return
        if action == "shutdown":
            subprocess.Popen(["shutdown", "/s", "/t", "60", "/c", "Barq: downloads finished"])
        elif action == "sleep":
            subprocess.Popen(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"])

    async def _pause_all_and_wait(self) -> None:
        for d in list(self._running.values()):
            d.pause()
        tasks = list(self._tasks.values())
        if tasks:
            await asyncio.wait(tasks, timeout=8)

    async def _background(self) -> None:
        """Periodic work: save the list, run the scheduler."""
        while True:
            if self._dirty:
                self._save()
            self._check_schedule()
            await asyncio.sleep(2)

    def _check_schedule(self) -> None:
        s = self.settings
        if not s.schedule_enabled:
            return
        now = datetime.now()
        minute = now.strftime("%H:%M")
        if minute == self._last_schedule_minute or now.weekday() not in s.schedule_days:
            return
        self._last_schedule_minute = minute
        if minute == s.schedule_start:
            for it in self.items.values():
                if it.status == Status.PAUSED.value:
                    it.status = Status.QUEUED.value
                    self._emit("updated", it)
            self._pump()
        elif minute == s.schedule_stop:
            for d in list(self._running.values()):
                d.pause()

    # ---------------------------------------------------------------- persistence
    def _load(self) -> None:
        if not self.db_path.exists():
            return
        try:
            data = json.loads(self.db_path.read_text(encoding="utf-8"))
        except ValueError:
            return
        known = set(Item.__dataclass_fields__)
        for d in data.get("items", []):
            it = Item(**{k: v for k, v in d.items() if k in known})
            if it.status in (Status.DOWNLOADING.value, Status.PROBING.value, Status.VERIFYING.value):
                it.status = Status.PAUSED.value  # app was closed mid-download: resumable
            self.items[it.id] = it

    def _save(self) -> None:
        self._dirty = False
        data = {"version": 1, "items": [i.to_json() for i in list(self.items.values())]}
        tmp = self.db_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        os.replace(tmp, self.db_path)
