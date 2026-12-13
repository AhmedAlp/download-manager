"""Auto-follow: watch a YouTube channel or playlist, a podcast, an RSS/Atom feed or any channel page
yt-dlp understands, and download new uploads by themselves while Barq runs.

Everything lives on this PC (``follows.json`` in the app folder); nothing is sent to any server
except the feed itself being read.

Rules per follow:

* the first check only remembers what's already there (plus, optionally, downloads the newest few),
  so following a channel with 2,000 videos doesn't download 2,000 videos;
* "skip uploads older than X days";
* "keep only the newest N": older files this follow downloaded go to the Recycle Bin.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import time
import uuid
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qs, urlsplit

from .settings import app_dir

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) " \
             "Chrome/131.0 Safari/537.36"
MAX_PER_CHECK = 10  # never start more than this many downloads from one check
MIN_INTERVAL = 15  # minutes
_YT_HOST = re.compile(r"(^|\.)(youtube\.com|youtu\.be)$", re.I)


class FollowError(Exception):
    pass


@dataclass
class Follow:
    url: str
    name: str = ""
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:10])
    kind: str = ""  # youtube | feed | site (filled in on the first check) | page (watch any web page)
    feed_url: str = ""  # YouTube: its RSS feed, found on the first check
    audio_only: bool = False
    max_height: int = -1  # -1 = settings default
    folder: str = ""  # "" = <downloads>\Followed\<name>
    keep_last: int = 0  # 0 = keep everything
    max_age_days: int = 0  # 0 = any age
    interval: int = 60  # minutes between checks
    backfill: int = 1  # first check: also download the newest N that are already there
    enabled: bool = True
    created_at: float = field(default_factory=time.time)
    last_check: float = 0.0
    last_new: float = 0.0  # when something new was last found
    last_error: str = ""
    seen: list[str] = field(default_factory=list)
    downloads: list[dict] = field(default_factory=list)  # {key, item_id, title, published, dest, at}
    # "page" follows: watch any web page for new links
    pattern: str = ""  # only links containing one of these words ("" = the page's main list of links)
    cookies: str = ""  # sign-in cookies from the browser extension
    render: str = "auto"  # auto | always | never: open the page in a hidden browser first
    rendered: bool = False  # the last check needed the hidden browser

    @property
    def due(self) -> bool:
        return self.enabled and time.time() - self.last_check >= max(MIN_INTERVAL, self.interval) * 60


@dataclass
class Entry:
    key: str
    url: str  # what to download
    title: str
    published: float = 0.0  # unix time, 0 = unknown
    direct: bool = False  # a file link (podcast episode) rather than a video page


# ------------------------------------------------------------------------- feeds
def _ts(text: str | None) -> float:
    if not text:
        return 0.0
    text = text.strip()
    try:
        return parsedate_to_datetime(text).timestamp()  # RSS: "Wed, 02 Oct 2026 08:00:00 +0000"
    except (TypeError, ValueError, IndexError):
        pass
    try:
        d = datetime.fromisoformat(text.replace("Z", "+00:00"))  # Atom: 2026-10-02T08:00:00+00:00
        return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()
    except ValueError:
        return 0.0


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child(el, name: str):
    for c in el:
        if _local(c.tag) == name:
            return c
    return None


def _text(el, name: str) -> str:
    c = _child(el, name)
    return (c.text or "").strip() if c is not None and c.text else ""


def parse_feed(xml: bytes | str) -> tuple[str, list[Entry]]:
    """RSS 2.0 (podcasts, blogs) or Atom (YouTube) -> (feed title, entries newest first)."""
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as e:
        raise FollowError("That address isn't a feed") from e
    entries: list[Entry] = []
    title = ""
    if _local(root.tag) == "rss" or _local(root.tag) == "RDF":
        channel = _child(root, "channel")
        title = _text(channel, "title") if channel is not None else ""
        items = [i for i in (channel if channel is not None else root) if _local(i.tag) == "item"]
        if not items:
            items = [i for i in root if _local(i.tag) == "item"]
        for it in items:
            enc = _child(it, "enclosure")
            media = enc.get("url") if enc is not None and enc.get("url") else ""
            link = _text(it, "link")
            guid = _text(it, "guid") or media or link
            url = media or link
            if not url:
                continue
            entries.append(Entry(key=guid, url=url, title=_text(it, "title"),
                                 published=_ts(_text(it, "pubDate") or _text(it, "date")), direct=bool(media)))
    elif _local(root.tag) == "feed":
        title = _text(root, "title")
        for it in root:
            if _local(it.tag) != "entry":
                continue
            link = ""
            enclosure = ""
            for c in it:
                if _local(c.tag) == "link":
                    rel = c.get("rel", "alternate")
                    if rel == "alternate" and not link:
                        link = c.get("href", "")
                    elif rel == "enclosure":
                        enclosure = c.get("href", "")
            vid = _text(it, "videoId")  # YouTube's yt:videoId
            url = enclosure or link or (f"https://www.youtube.com/watch?v={vid}" if vid else "")
            if not url:
                continue
            key = f"youtube:{vid}" if vid else (_text(it, "id") or url)
            entries.append(Entry(key=key, url=url, title=_text(it, "title"),
                                 published=_ts(_text(it, "published") or _text(it, "updated")),
                                 direct=bool(enclosure)))
    else:
        raise FollowError("That address isn't a feed")
    entries.sort(key=lambda e: -e.published)  # unknown dates (0) keep their order at the end
    return title, entries


# ---------------------------------------------------------------------- fetching
def _get(url: str, timeout: float = 20) -> tuple[str, bytes]:
    import httpx
    with httpx.Client(follow_redirects=True, timeout=timeout, headers={"User-Agent": USER_AGENT}) as c:
        r = c.get(url)
    if r.status_code >= 400:
        raise FollowError(f"The site answered HTTP {r.status_code}")
    return r.headers.get("content-type", ""), r.content


def is_youtube(url: str) -> bool:
    return bool(_YT_HOST.search(urlsplit(url).hostname or ""))


def youtube_feed_url(url: str) -> str:
    """The RSS feed for a YouTube playlist or channel link, when it can be told from the link alone."""
    u = urlsplit(url)
    q = parse_qs(u.query)
    if q.get("list"):
        return f"https://www.youtube.com/feeds/videos.xml?playlist_id={q['list'][0]}"
    m = re.match(r"/channel/(UC[\w-]{22})", u.path)
    if m:
        return f"https://www.youtube.com/feeds/videos.xml?channel_id={m.group(1)}"
    return ""


def _ytdlp_list(url: str, limit: int) -> tuple[str, list[Entry], str]:
    """List the newest uploads of a channel/playlist page with yt-dlp (no downloading).
    Returns (title, entries, channel id)."""
    try:
        import yt_dlp
    except ImportError as e:  # pragma: no cover
        raise FollowError("yt-dlp is not installed") from e
    u = urlsplit(url)
    if is_youtube(url) and re.fullmatch(r"/(@[^/]+|c/[^/]+|user/[^/]+|channel/[^/]+)/?", u.path or ""):
        url = url.split("?")[0].rstrip("/") + "/videos"  # the channel's Videos tab, newest first
    opts = {"quiet": True, "no_warnings": True, "extract_flat": "in_playlist", "playlistend": limit,
            "skip_download": True}
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as e:  # noqa: BLE001
        raise FollowError(re.sub(r"^(ERROR:\s*)+", "", str(e)).strip()[:200]) from e
    if not info:
        raise FollowError("Nothing found at that address")
    raw = info.get("entries") or ([info] if info.get("id") else [])
    entries = []
    for e in list(raw)[:limit]:
        if not e:
            continue
        link = e.get("url") or e.get("webpage_url") or ""
        if is_youtube(url) and e.get("id") and len(str(e.get("id"))) == 11:
            link = f"https://www.youtube.com/watch?v={e['id']}"
            key = f"youtube:{e['id']}"
        else:
            key = f"{e.get('ie_key') or info.get('extractor_key') or 'site'}:{e.get('id') or link}"
        if not link:
            continue
        ts = e.get("timestamp") or e.get("release_timestamp") or 0
        if not ts and e.get("upload_date"):
            try:
                ts = datetime.strptime(e["upload_date"], "%Y%m%d").replace(tzinfo=timezone.utc).timestamp()
            except ValueError:
                ts = 0
        entries.append(Entry(key=key, url=link, title=e.get("title") or "", published=float(ts or 0)))
    title = info.get("channel") or info.get("uploader") or info.get("title") or ""
    return re.sub(r"\s+-\s+Videos$", "", title), entries, info.get("channel_id") or ""


def page_entries(f: Follow, limit: int = 300) -> tuple[str, list[Entry]]:
    """Links on a watched web page that match its filter, in page order."""
    from .watch import WatchError, normalize, read_page
    render = "always" if f.render == "auto" and f.rendered else f.render
    try:
        title, links, used = read_page(f.url, f.pattern, f.cookies, render)
        if not links and render == "always" and f.render == "auto":  # the site changed: try plain again
            title, links, used = read_page(f.url, f.pattern, f.cookies, "auto")
    except WatchError as e:
        raise FollowError(str(e)) from e
    f.rendered = used
    return title, [Entry(key=normalize(link.url), url=link.url, title=link.title, direct=link.is_file)
                   for link in links[:limit]]


def fetch_entries(f: Follow, limit: int = 30) -> tuple[str, list[Entry]]:
    """Newest uploads of a follow. Updates ``f.kind`` / ``f.feed_url`` the first time."""
    if f.kind == "page":
        return page_entries(f)
    if not f.kind:
        f.kind = "youtube" if is_youtube(f.url) else ""
    if f.kind == "youtube":
        feed = f.feed_url or youtube_feed_url(f.url)
        if feed:
            try:
                title, entries = parse_feed(_get(feed)[1])
                f.feed_url = feed
                return title, entries[:limit]
            except FollowError:
                pass  # YouTube's feeds go down now and then: read the channel page instead
        title, entries, channel_id = _ytdlp_list(f.url, limit)
        if channel_id and not f.feed_url and not parse_qs(urlsplit(f.url).query).get("list"):
            f.feed_url = f"https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}"
        return title, entries
    if f.kind in ("", "feed"):
        try:
            ctype, body = _get(f.url)
        except FollowError:
            if f.kind == "feed":
                raise
            ctype, body = "", b""
        head = body[:2000].lstrip().lower()
        if b"<rss" in head or b"<feed" in head or b"<rdf" in head or "xml" in ctype and b"<html" not in head:
            title, entries = parse_feed(body)
            f.kind = "feed"
            return title, entries[:limit]
        f.kind = "site"
    title, entries, _ = _ytdlp_list(f.url, limit)
    return title, entries


# ---------------------------------------------------------------- recycle bin
def to_recycle_bin(path: str) -> bool:
    """Delete a file the undoable way (Windows Recycle Bin). Elsewhere it's just deleted."""
    if not os.path.exists(path):
        return False
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class SHFILEOPSTRUCTW(ctypes.Structure):
            _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR),
                        ("pTo", wintypes.LPCWSTR), ("fFlags", ctypes.c_uint16), ("fAnyOperationsAborted", wintypes.BOOL),
                        ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]
        FO_DELETE, FOF_SILENT, FOF_NOCONFIRMATION, FOF_ALLOWUNDO, FOF_NOERRORUI = 3, 0x4, 0x10, 0x40, 0x400
        op = SHFILEOPSTRUCTW(None, FO_DELETE, os.path.abspath(path) + "\0", None,
                             FOF_SILENT | FOF_NOCONFIRMATION | FOF_ALLOWUNDO | FOF_NOERRORUI, False, None, None)
        if ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op)) == 0:
            return True
    os.remove(path)
    return True


# --------------------------------------------------------------------- store
class FollowStore:
    def __init__(self, path: Path | None = None):
        self.path = path or app_dir() / "follows.json"
        self.follows: list[Follow] = []
        self._load()

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        known = set(Follow.__dataclass_fields__)
        for d in data.get("follows", []):
            try:
                self.follows.append(Follow(**{k: v for k, v in d.items() if k in known}))
            except TypeError:
                continue

    def save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"version": 1, "follows": [asdict(f) for f in self.follows]}, indent=1),
                       encoding="utf-8")
        os.replace(tmp, self.path)

    def get(self, fid: str) -> Follow | None:
        return next((f for f in self.follows if f.id == fid), None)


# ------------------------------------------------------------------- follower
class Follower:
    """Checks follows on the download engine's loop and adds new uploads to the download list."""

    def __init__(self, manager, store: FollowStore | None = None,
                 fetch: Callable[[Follow], tuple[str, list[Entry]]] | None = None):
        self.m = manager
        self.store = store or FollowStore(manager.db_path.parent / "follows.json")
        self.fetch = fetch or fetch_entries
        self.listeners: list[Callable[[Follow], None]] = []  # called (engine thread) after each check
        self._checking: set[str] = set()
        self._task = None
        manager.listeners.append(self._on_item_event)

    # ------------------------------------------------------------- public API
    @property
    def follows(self) -> list[Follow]:
        return self.store.follows

    def start(self) -> None:
        self._task = asyncio.run_coroutine_threadsafe(self._run(), self.m._loop)

    def add(self, f: Follow, check: bool = True) -> Follow:
        if any(x.url.strip() == f.url.strip() for x in self.store.follows):
            raise FollowError("You already follow this")
        self.store.follows.append(f)
        self.store.save()
        if check:
            self.check_now(f.id)
        return f

    def update(self, f: Follow) -> None:
        self.store.save()
        self._prune_later(f)

    def remove(self, fid: str) -> None:
        self.store.follows = [f for f in self.store.follows if f.id != fid]
        self.store.save()

    def is_checking(self, fid: str) -> bool:
        return fid in self._checking

    def check_now(self, fid: str):
        return asyncio.run_coroutine_threadsafe(self._check_id(fid), self.m._loop)

    def folder_for(self, f: Follow) -> str:
        if f.folder:
            return f.folder
        from ..engine.naming import sanitize
        return os.path.join(self.m.settings.download_dir, "Followed", sanitize(f.name or "Follow") or "Follow")

    # -------------------------------------------------------------- internals
    async def _run(self) -> None:
        await asyncio.sleep(20)  # let the app start first
        while True:
            for f in list(self.store.follows):
                if f.due and f.id not in self._checking:
                    try:
                        await self._check(f)
                    except Exception as e:  # noqa: BLE001 - keep checking the others
                        f.last_error = str(e) or type(e).__name__
                        f.last_check = time.time()
            await asyncio.sleep(60)

    async def _check_id(self, fid: str):
        f = self.store.get(fid)
        if f:
            await self._check(f)
        return f

    async def _check(self, f: Follow) -> list:
        if f.id in self._checking:
            return []
        self._checking.add(f.id)
        self._notify(f)
        try:
            title, entries = await asyncio.to_thread(self.fetch, f)
        except Exception as e:  # noqa: BLE001 - a broken feed must not stop the others
            f.last_error = str(e) or type(e).__name__
            f.last_check = time.time()
            self.store.save()
            self._checking.discard(f.id)
            self._notify(f)
            return []
        added = []
        try:
            if not f.name and title:
                f.name = title
            first = not f.seen and f.last_check == 0
            seen = set(f.seen)
            now = time.time()
            fresh = [e for e in entries if e.key not in seen]
            if f.max_age_days:
                too_old = [e for e in fresh if e.published and e.published < now - f.max_age_days * 86400]
                seen.update(e.key for e in too_old)
                fresh = [e for e in fresh if e not in too_old]
            if first:
                pick = fresh[:max(0, f.backfill)]
                seen.update(e.key for e in fresh)  # everything older is "already there"
            else:
                pick = fresh[:MAX_PER_CHECK]  # the rest waits for the next check
                seen.update(e.key for e in pick)
            for e in reversed(pick):  # oldest first, so the newest ends up on top of the list
                added.append(self._download(f, e))
            if pick:
                f.last_new = now
            old = set(f.seen)
            f.seen = (f.seen + [e.key for e in entries if e.key in seen and e.key not in old])[-1000:]
            f.downloads = f.downloads[-300:]
            f.last_error = ""
            f.last_check = now
            self.store.save()
        finally:
            self._checking.discard(f.id)
            self._notify(f)
        return added

    def _download(self, f: Follow, e: Entry):
        from ..engine.naming import sanitize
        opts = dict(dest_dir=self.folder_for(f))
        if f.kind == "page":  # links from a watched page: open them as that page would
            opts["referer"] = f.url
            if f.cookies:
                opts["cookies"] = f.cookies
        if e.direct:
            ext = os.path.splitext(urlsplit(e.url).path)[1].lower()
            if e.title and re.fullmatch(r"\.[a-z0-9]{2,4}", ext or ""):
                opts["filename"] = sanitize(e.title) + ext
            opts["kind"] = "direct"
        else:
            opts["kind"] = "site"
            opts["audio_only"] = f.audio_only
            opts["max_height"] = f.max_height
            if e.title:
                opts["filename"] = e.title
        it = self.m.add(e.url, **opts)
        f.downloads.append({"key": e.key, "item_id": it.id, "title": e.title, "published": e.published,
                            "dest": "", "at": time.time()})
        return it

    def _on_item_event(self, kind: str, it) -> None:
        if kind != "completed":
            return
        for f in self.store.follows:
            for d in f.downloads:
                if d.get("item_id") == it.id:
                    d["dest"] = it.dest
                    self.store.save()
                    self._prune_later(f)
                    return

    def _prune_later(self, f: Follow) -> None:
        try:
            self.m._loop.call_soon_threadsafe(self._prune, f)
        except RuntimeError:
            self._prune(f)

    def _prune(self, f: Follow) -> list[str]:
        """Keep only the newest N files of this follow; older ones go to the Recycle Bin."""
        if f.keep_last <= 0:
            return []
        done = [d for d in f.downloads if d.get("dest")]
        done.sort(key=lambda d: (d.get("published") or 0, d.get("at") or 0), reverse=True)
        removed = []
        for d in done[f.keep_last:]:
            path = d["dest"]
            try:
                if to_recycle_bin(path):
                    removed.append(path)
            except OSError:
                continue
            d["dest"] = ""
            d["removed"] = True
            item = self.m.items.get(d.get("item_id"))
            if item:
                self.m.remove(item.id, delete_file=False)
        if removed:
            f.downloads = [d for d in f.downloads if not d.get("removed")]
            self.store.save()
        return removed

    def _notify(self, f: Follow) -> None:
        for cb in list(self.listeners):
            try:
                cb(f)
            except Exception:  # noqa: BLE001
                pass
