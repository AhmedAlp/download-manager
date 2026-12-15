"""The download queue: runs downloads on a background asyncio loop, persists them, and schedules them.

The UI never blocks: it calls the thread-safe public methods here, and reads
``items`` (plain attributes) on a timer to refresh the table.
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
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
from ..engine.ratelimit import ChainLimiter, RateLimiter
from ..postprocess.video import VideoFixError, fix_video, is_video
from .queues import MAIN, Queue, all_queues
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
    scan: str = ""  # "" not scanned | clean | threat (Microsoft Defender)
    referer: str = ""
    cookies: str = ""
    checksum: str = ""
    note: str = ""  # e.g. "Video fixed for instant seeking"
    sub_langs: str | None = None  # sites: "en,ar"; None = settings default; "" = none
    chapters: bool | None = None  # sites: None = settings default
    cover: bool | None = None  # sites: None = settings default
    queue: str = "main"  # queue id (see core.queues)
    order: float = 0.0  # position in its queue; 0 = by time added
    convert_to: str = ""  # preset key to convert to after download (see postprocess.convert.PRESETS)
    clip: dict | None = None  # keep only a part: {"start": s, "end": s, "mode": fast|exact|gif, "width", "fps"}
    # Runtime only (not saved):
    speed: float = field(default=0.0, metadata={"runtime": True})
    active_conns: int = field(default=0, metadata={"runtime": True})
    segments: list = field(default_factory=list, metadata={"runtime": True})
    preview_path: str = field(default="", metadata={"runtime": True})  # sites: file being written now

    @property
    def category(self) -> str:
        return category_for(self.filename or self.url.split("?")[0])

    @property
    def link_expired(self) -> bool:
        from ..engine.relink import is_expired_error
        return self.status == Status.FAILED.value and self.kind == "direct" and is_expired_error(self.error)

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
        for f in self.__dataclass_fields__.values():
            if f.metadata.get("runtime"):
                d.pop(f.name)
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
        self._limiter = RateLimiter(self.effective_global_limit() or None)
        self._applied_limit = self.effective_global_limit()
        self._qlimiters: dict[str, RateLimiter] = {}
        self._window_paused: set[str] = set()  # paused because their queue's time window closed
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
        from ..sites.torrent import is_torrent, magnet_name
        kind = opts.pop("kind", None)
        if is_torrent(url):
            kind = "torrent"
            if not opts.get("filename"):
                opts["filename"] = magnet_name(url)
        kind = kind or ("site" if is_supported_site(url) or is_stream_manifest(url) else "direct")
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
        self.resume_many([item_id])

    def resume_many(self, item_ids: list[str]) -> None:
        """Queue them all first, then start in queue order (so the order you set is respected)."""
        def go():
            for i in item_ids:
                it = self.items.get(i)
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
        self.resume_many(list(self.items))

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

    def move_files(self, item_ids: list[str], folder: str):
        """Move finished files to another folder; downloads that have not started yet will save there.

        Downloads in progress or paused part-way keep their folder (their partial files stay put).
        Returns a future with (moved, skipped)."""
        async def go():
            moved = skipped = 0
            Path(folder).mkdir(parents=True, exist_ok=True)
            for i in item_ids:
                it = self.items.get(i)
                if not it:
                    continue
                if it.status == Status.COMPLETED.value and it.dest and os.path.isfile(it.dest):
                    src = Path(it.dest)
                    if src.parent.resolve() == Path(folder).resolve():
                        continue
                    target = Path(folder) / src.name
                    n = 1
                    while target.exists():
                        target = Path(folder) / f"{src.stem} ({n}){src.suffix}"
                        n += 1
                    try:
                        await asyncio.to_thread(shutil.move, str(src), str(target))
                    except OSError:
                        skipped += 1
                        continue
                    it.dest, it.dest_dir = str(target), folder
                    moved += 1
                elif i not in self._running and it.downloaded <= 0:
                    it.dest_dir, it.dest = folder, ""
                    moved += 1
                else:
                    skipped += 1
                    continue
                self._emit("updated", it)
            self._dirty = True
            return moved, skipped
        return asyncio.run_coroutine_threadsafe(go(), self._loop)

    def redownload(self, item_id: str) -> None:
        it = self.items.get(item_id)
        if it:
            opts = {k: getattr(it, k) for k in ("kind", "dest_dir", "connections", "speed_limit", "max_height",
                                                "audio_only", "playlist", "referer", "cookies", "checksum",
                                                "queue", "sub_langs", "chapters", "cover", "convert_to",
                                                "clip")}
            self.add(it.url, **opts)

    def slow_hours_active(self, now=None) -> bool:
        s = self.settings
        if not s.slow_hours or not s.slow_limit:
            return False
        from .queues import Queue
        return Queue("slow", schedule_enabled=True, start=s.slow_start, stop=s.slow_stop).is_open(now)

    def effective_global_limit(self, now=None) -> int:
        """The overall limit right now: the normal one, or the slower one during the set hours."""
        s = self.settings
        limits = [x for x in (s.global_speed_limit, s.slow_limit if self.slow_hours_active(now) else 0) if x]
        return min(limits) if limits else 0

    def _apply_global_limit(self) -> None:
        lim = self.effective_global_limit()
        self._applied_limit = lim
        self._limiter.set_rate(lim or None)
        from ..sites.torrent import TorrentDownloader
        for iid, d in list(self._running.items()):  # torrents take one plain number for everything
            it = self.items.get(iid)
            if isinstance(d, TorrentDownloader) and it:
                d.set_speed_limit(min((x for x in (it.speed_limit, self.queue(it.queue).speed_limit, lim) if x),
                                      default=None))

    def set_global_speed_limit(self, bps: int) -> None:
        self.settings.global_speed_limit = bps
        self._loop.call_soon_threadsafe(self._apply_global_limit)

    def set_item_speed_limit(self, item_id: str, bps: int) -> None:
        it = self.items.get(item_id)
        if not it:
            return
        it.speed_limit = bps
        d = self._running.get(item_id)
        if hasattr(d, "set_speed_limit"):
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

    # ---------------------------------------------------------------- clip cutter
    def clip_file(self, item_id: str, start: float, end: float, mode: str = "fast",
                  width: int = 480, fps: int = 12) -> None:
        """Cut part of a finished download (or make a GIF). The result shows up as a new item."""
        async def go():
            it = self.items.get(item_id)
            if it and it.dest and Path(it.dest).exists():
                await self._clip_to_new_item(it, it.dest, {"start": start, "end": end, "mode": mode,
                                                            "width": width, "fps": fps})
        asyncio.run_coroutine_threadsafe(go(), self._loop)

    def clip_path(self, path: str, start: float, end: float, mode: str = "fast", width: int = 480,
                  fps: int = 12, url: str = "") -> None:
        """Same as clip_file, for any file on the PC (e.g. from the media library)."""
        async def go():
            src = Item(url=url or Path(path).as_uri(), filename=Path(path).name, dest=path,
                       status=Status.COMPLETED.value)
            await self._clip_to_new_item(src, path, {"start": start, "end": end, "mode": mode,
                                                     "width": width, "fps": fps})
        asyncio.run_coroutine_threadsafe(go(), self._loop)

    @staticmethod
    def _clip_job(src: str, clip: dict, progress) -> Path:
        from ..postprocess.clip import cut, make_gif
        start, end = float(clip.get("start") or 0), float(clip.get("end") or 0)
        if clip.get("mode") == "gif":
            return make_gif(src, start, end, int(clip.get("width") or 480), int(clip.get("fps") or 12),
                            on_progress=progress)
        return cut(src, start, end, exact=clip.get("mode") == "exact", on_progress=progress)

    async def _clip_to_new_item(self, it: Item, src: str, clip: dict) -> None:
        from ..postprocess.clip import ClipError
        new = Item(url=it.url, kind=it.kind, filename=Path(src).name, status="converting",
                   note="Cutting clip: 0%", completed_at=0.0)
        self.items[new.id] = new
        self._emit("added", new)

        def progress(pct):
            new.note = f"Cutting clip: {pct:.0f}%"
        try:
            out = await asyncio.to_thread(self._clip_job, src, clip, progress)
        except ClipError as e:
            new.status, new.error, new.note = Status.FAILED.value, f"Clip failed: {e}", ""
            self._dirty = True
            self._emit("failed", new)
            return
        new.dest, new.filename = str(out), out.name
        new.size = new.downloaded = out.stat().st_size
        new.status, new.completed_at = Status.COMPLETED.value, time.time()
        new.note = f"Clip of {Path(src).name}"
        self._dirty = True
        self._emit("updated", new)
        self._emit("completed", new)

    async def _apply_clip(self, it: Item, whole_file: bool) -> None:
        """A download that asked for only a part: cut it (direct files) and/or make the GIF, then keep
        only the result. Video sites already downloaded just the part."""
        from ..postprocess.clip import ClipError, media_duration
        clip = dict(it.clip or {})
        if not whole_file:
            if clip.get("mode") != "gif":
                it.note = "Only the chosen part was downloaded"
                return
            # The downloaded file is already the part: make the GIF from all of it.
            clip.update(start=0, end=await asyncio.to_thread(media_duration, it.dest) or 0)
        old = it.dest
        it.status = "converting"

        def progress(pct):
            it.note = f"Cutting clip: {pct:.0f}%"
        progress(0)
        self._emit("updated", it)
        try:
            out = await asyncio.to_thread(self._clip_job, old, clip, progress)
        except ClipError as e:
            it.status = Status.COMPLETED.value
            it.note = f"Clip failed: {e} (the whole file was kept)"
            return
        Path(old).unlink(missing_ok=True)  # only the part was wanted
        it.dest, it.filename = str(out), out.name
        it.size = it.downloaded = out.stat().st_size
        it.status = Status.COMPLETED.value
        it.note = "GIF made from the chosen part" if clip.get("mode") == "gif" else "Only the chosen part was kept"

    def settings_changed(self) -> None:
        self.settings.save()
        self._loop.call_soon_threadsafe(self._apply_global_limit)
        for q in self.queues():
            if q.id in self._qlimiters:
                self._loop.call_soon_threadsafe(self._qlimiters[q.id].set_rate, q.speed_limit or None)
        self._call(self._pump)

    # ---------------------------------------------------------------------- queues
    def queues(self) -> list[Queue]:
        return all_queues(self.settings)

    def queue(self, qid: str) -> Queue:
        return next((q for q in self.queues() if q.id == qid), self.queues()[0])

    def save_queue(self, q: Queue) -> None:
        """Add a new queue or update one (the main queue's settings live in the Scheduler tab)."""
        if q.id == MAIN:
            s = self.settings
            s.schedule_enabled, s.schedule_start, s.schedule_stop = q.schedule_enabled, q.start, q.stop
            s.schedule_days = list(q.days)
        else:
            rest = [d for d in self.settings.queues if d.get("id") != q.id]
            pos = next((i for i, d in enumerate(self.settings.queues) if d.get("id") == q.id), len(rest))
            rest.insert(pos, q.to_json())
            self.settings.queues = rest
        self.settings_changed()

    def remove_queue(self, qid: str) -> None:
        """Delete a queue; its downloads move to the main queue."""
        if qid == MAIN:
            return
        self.settings.queues = [d for d in self.settings.queues if d.get("id") != qid]
        for it in self.items.values():
            if it.queue == qid:
                it.queue = MAIN
                self._emit("updated", it)
        self._dirty = True
        self.settings_changed()

    def move_to_queue(self, item_ids: list[str], qid: str) -> None:
        def go():
            for i in item_ids:
                it = self.items.get(i)
                if it and it.queue != qid:
                    it.queue = qid
                    if i in self._running and not self.queue(qid).is_open():
                        self._window_paused.add(i)
                        self._running[i].pause()
                    self._emit("updated", it)
            self._dirty = True
            self._pump()
        self._call(go)

    # ------------------------------------------------------------ expired links
    def find_expired_match(self, filename: str, size: int) -> Item | None:
        """A download that stopped because its link expired and looks like this file."""
        from ..engine.naming import sanitize
        name = sanitize(filename or "").lower()
        for it in sorted(self.items.values(), key=lambda i: -i.added_at):
            if not it.link_expired:
                continue
            same_name = name and sanitize(it.filename or "").lower() == name
            if same_name and (size <= 0 or it.size <= 0 or size == it.size):
                return it
        return None

    def refresh_link(self, item_id: str, new_url: str, referer: str = "", cookies: str = ""):
        """Continue a download from a fresh link. Returns a concurrent future: result() is ""
        on success or the reason it can't be used."""
        async def go() -> str:
            from ..engine.relink import RelinkError, relink
            it = self.items.get(item_id)
            if not it:
                return "That download is gone"
            if it.id in self._tasks:
                return "That download is still running"
            headers = {}
            if referer or it.referer:
                headers["Referer"] = referer or it.referer
            if cookies or it.cookies:
                headers["Cookie"] = cookies or it.cookies
            state = Path(it.dest + ".dlm.json") if it.dest else None
            if state and state.exists():
                try:
                    await relink(state, new_url, headers)
                except RelinkError as e:
                    return str(e)
            it.url = new_url
            if referer:
                it.referer = referer
            if cookies:
                it.cookies = cookies
            it.status, it.error = Status.QUEUED.value, ""
            it.note = "Continuing with a fresh link"
            self._dirty = True
            self._emit("updated", it)
            self._pump()
            return ""
        return asyncio.run_coroutine_threadsafe(go(), self._loop)

    # -------------------------------------------------------------------- preview
    def can_preview(self, it: Item) -> bool:
        return it.status != Status.COMPLETED.value and it.downloaded > 0 and it.category in ("Video", "Music")

    def preview_source(self, item_id: str):
        """Get a playable file for an unfinished download. Future -> (path, playable_bytes, total)."""
        async def go():
            from ..engine.models import DownloadState
            from ..postprocess.preview import PreviewError, prepare
            it = self.items.get(item_id)
            if not it:
                raise PreviewError("That download is gone")
            if it.kind == "site":
                if not it.preview_path:
                    raise PreviewError("Start the download first; preview works while it runs")
                return (*await prepare(it.preview_path, -1, []), -1)
            state = Path(it.dest + ".dlm.json") if it.dest else None
            if not (state and state.exists()):
                raise PreviewError("Nothing downloaded yet")
            st = DownloadState.load(state)
            segs = [(g.start, g.end, g.done) for g in st.segments]
            if it.id in self._running and it.segments:
                segs = it.segments  # live progress is newer than the saved state
            headers = {k: v for k, v in (("Referer", it.referer), ("Cookie", it.cookies)) if v}
            path, prefix = await prepare(st.part_path, st.total_size, segs, st.url, headers)
            return path, prefix, st.total_size
        return asyncio.run_coroutine_threadsafe(go(), self._loop)

    def ordered(self) -> list[Item]:
        """All items in queue order (what starts first)."""
        return sorted(self.items.values(), key=lambda i: i.order or i.added_at)

    def move_before(self, item_ids: list[str], before_id: str | None) -> None:
        """Drag-and-drop reordering: put ``item_ids`` just before ``before_id`` (None = at the end)."""
        moving = [self.items[i] for i in item_ids if i in self.items]
        rest = [it for it in self.ordered() if it.id not in item_ids]
        pos = next((n for n, it in enumerate(rest) if it.id == before_id), len(rest))
        for n, it in enumerate(rest[:pos] + moving + rest[pos:]):
            it.order = float(n + 1)
        self._dirty = True
        self._call(self._pump)

    def _qlimiter(self, qid: str) -> RateLimiter:
        if qid not in self._qlimiters:
            self._qlimiters[qid] = RateLimiter(self.queue(qid).speed_limit or None)
        return self._qlimiters[qid]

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
        queues = {q.id: q for q in self.queues()}
        open_now = {qid: q.is_open() for qid, q in queues.items()}
        active = len(self._tasks)  # tasks exist from the moment they're scheduled
        per_queue: dict[str, int] = {}
        for i in self._tasks:
            if i in self.items:
                qid = self.items[i].queue if self.items[i].queue in queues else MAIN
                per_queue[qid] = per_queue.get(qid, 0) + 1
        for it in self.ordered():
            if active >= max(1, self.settings.max_active):
                break
            if it.status != Status.QUEUED.value or it.id in self._tasks:
                continue
            q = queues.get(it.queue) or queues[MAIN]
            if not open_now[q.id]:
                note = f"Waiting for {q.name} ({q.start})"
                if it.note != note:
                    it.note = note
                    self._emit("updated", it)
                continue
            if q.max_active and per_queue.get(q.id, 0) >= q.max_active:
                continue
            if it.note.startswith("Waiting for "):
                it.note = ""
            self._tasks[it.id] = self._loop.create_task(self._run_item(it))
            per_queue[q.id] = per_queue.get(q.id, 0) + 1
            active += 1
            self._had_work = True

    def _folder_for(self, it: Item, name: str) -> str:
        return it.dest_dir or self.settings.folder_for(name, it.referer or it.url)

    async def _run_item(self, it: Item) -> None:
        it.status = Status.DOWNLOADING.value
        it.error = ""
        self._emit("updated", it)
        try:
            if it.kind == "site":
                await self._run_site(it)
            elif it.kind == "torrent":
                await self._run_torrent(it)
            else:
                await self._run_direct(it)
        except Exception as e:  # noqa: BLE001
            it.status = Status.FAILED.value
            it.error = str(e) or type(e).__name__
            self._emit("failed", it)
        finally:
            if it.id in self._window_paused:
                self._window_paused.discard(it.id)
                if it.status == Status.PAUSED.value:
                    it.status = Status.QUEUED.value  # continues when the window opens again
                    self._emit("updated", it)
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
            d = self._running.get(it.id)
            if getattr(d, "current_file", None):
                it.preview_path = d.current_file
            if getattr(d, "note", None) is not None and it.kind == "torrent":
                it.note = d.note
                if d.name and (not it.filename or it.filename == FETCHING):
                    it.filename = d.name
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
                  on_progress=self._progress_cb(it), headers=headers,
                  global_limiter=ChainLimiter(self._qlimiter(it.queue), self._limiter),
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
        if it.clip:
            await self._apply_clip(it, whole_file=True)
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
        d = SiteDownloader(it.url, it.dest_dir or s.folder_for("x.mp4" if not it.audio_only else "x.mp3", it.url),
                           max_height=h or None, audio_only=it.audio_only, playlist=it.playlist,
                           connections=it.connections or s.connections,
                           speed_limit=min((x for x in (it.speed_limit, self.queue(it.queue).speed_limit,
                                                        self.effective_global_limit()) if x), default=None),
                           on_progress=self._progress_cb(it),
                           cookies_from_browser=s.cookies_from_browser or None,
                           referer=it.referer or None, cookies=it.cookies or "",
                           filename=it.filename if it.filename and it.filename != FETCHING else None,
                           sub_langs=[x.strip() for x in (s.subtitle_langs if it.sub_langs is None
                                                          else it.sub_langs).split(",") if x.strip()],
                           embed_chapters=s.embed_chapters if it.chapters is None else it.chapters,
                           embed_cover=s.embed_cover if it.cover is None else it.cover,
                           clip=it.clip if not it.playlist else None)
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
        if it.clip and it.dest and not it.playlist:
            await self._apply_clip(it, whole_file=False)
        self._complete(it)
        if it.convert_to and it.dest:
            await self._convert(it, it.convert_to)

    async def _run_torrent(self, it: Item) -> None:
        from ..sites.torrent import TorrentDownloader
        s = self.settings
        headers = {k: v for k, v in (("Referer", it.referer), ("Cookie", it.cookies)) if v}
        d = TorrentDownloader(it.url, it.dest_dir or s.download_dir, on_progress=self._progress_cb(it),
                              speed_limit=min((x for x in (it.speed_limit, self.queue(it.queue).speed_limit,
                                                           self.effective_global_limit()) if x), default=None),
                              cache_dir=app_dir() / "torrents", headers=headers)
        self._running[it.id] = d
        if not it.filename:
            it.filename = FETCHING
        status = await d.run()
        if status == Status.PAUSED:
            it.status = Status.PAUSED.value
            self._emit("updated", it)
            return
        if d.files:
            f = d.files[0]
            it.dest, it.filename = str(f), f.name
            it.size = it.downloaded = (sum(p.stat().st_size for p in f.rglob("*") if p.is_file())
                                       if f.is_dir() else f.stat().st_size)
        it.note = ""
        self._complete(it)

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
        if self.settings.scan_downloads and it.dest and sys.platform == "win32":
            asyncio.ensure_future(self._scan(it))

    def scan_file(self, item_id: str) -> None:
        it = self.items.get(item_id)
        if it and it.dest:
            it.note = "Scanning for viruses…"
            self._emit("updated", it)
            asyncio.run_coroutine_threadsafe(self._scan(it, manual=True), self._loop)

    async def _scan(self, it: Item, manual: bool = False) -> None:
        from ..postprocess.scan import CLEAN, THREAT, scan
        if not os.path.exists(it.dest):
            return
        res = await asyncio.to_thread(scan, it.dest)
        if manual and it.note == "Scanning for viruses…":
            it.note = ""
        if res.status == CLEAN:
            it.scan = "clean"
            if manual:
                it.note = "No threats found"
        elif res.status == THREAT:
            it.scan = "threat"
            it.note = f"Threat found by Microsoft Defender ({res.detail})" if res.detail \
                else "Threat found by Microsoft Defender"
            self._emit("threat", it)
        self._dirty = True
        self._emit("updated", it)

    def _when_queue_done(self) -> None:
        if getattr(self, "ui_handles_power", False):
            return  # the window shows a countdown with Cancel, then calls power_action()
        action = self.settings.when_queue_done
        if action in ("shutdown", "restart") and sys.platform == "win32":
            flag = "/s" if action == "shutdown" else "/r"
            subprocess.Popen(["shutdown", flag, "/t", "60", "/c", "Barq: downloads finished"])
        elif action == "sleep":
            self.power_action("sleep")

    def power_action(self, action: str) -> None:
        if sys.platform != "win32":
            return
        self._save()
        if action == "shutdown":
            subprocess.Popen(["shutdown", "/s", "/t", "5", "/c", "Barq"])
        elif action == "restart":
            subprocess.Popen(["shutdown", "/r", "/t", "5", "/c", "Barq"])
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
        """Pause downloads whose queue's time window just closed; start ones whose window opened."""
        minute = datetime.now().strftime("%H:%M")
        if minute == self._last_schedule_minute:
            return
        self._last_schedule_minute = minute
        if self.effective_global_limit() != getattr(self, "_applied_limit", None):
            self._apply_global_limit()  # slow hours started or ended
        closed = {q.id for q in self.queues() if not q.is_open()}
        for i, d in list(self._running.items()):
            it = self.items.get(i)
            if it and (it.queue if it.queue in {q.id for q in self.queues()} else MAIN) in closed:
                self._window_paused.add(i)
                d.pause()
        self._pump()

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
