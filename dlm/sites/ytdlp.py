"""Downloads from video sites (YouTube, Vimeo, X, Instagram, TikTok, ... ~1800 sites) via yt-dlp."""
from __future__ import annotations

import asyncio
import os
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

from ..engine.downloader import Progress
from ..engine.models import Status
from ..postprocess.video import find_tool
from .scrape import NOT_SUPPORTED

try:
    import yt_dlp
    from yt_dlp.utils import DownloadError as YtDownloadError
except ImportError:  # pragma: no cover - optional dependency
    yt_dlp = None
    YtDownloadError = Exception


class SiteError(Exception):
    pass


class _Paused(Exception):
    pass


_extractors = None


def is_supported_site(url: str) -> bool:
    """True if a dedicated yt-dlp extractor (not the generic fallback) handles this URL."""
    global _extractors
    if yt_dlp is None:
        return False
    if _extractors is None:
        _extractors = [ie for ie in yt_dlp.extractor.gen_extractor_classes() if ie.IE_NAME != "generic"]
    return any(ie.suitable(url) for ie in _extractors)


@dataclass
class MediaInfo:
    title: str
    duration: float | None
    thumbnail: str | None
    heights: list[int] = field(default_factory=list)  # available video qualities, e.g. [2160, 1080, 720]
    is_playlist: bool = False
    entries: int = 0
    sizes: dict = field(default_factory=dict)  # height -> estimated bytes (video + audio); 0 -> audio only
    site: str = ""
    subtitles: dict = field(default_factory=dict)  # lang code -> display name (made by people)
    auto_subtitles: dict = field(default_factory=dict)  # lang code -> display name (auto-generated)
    chapters: int = 0
    items: list = field(default_factory=list)  # playlist: [(url, title), ...]


def _sub_names(subs: dict | None) -> dict:
    out = {}
    for code, tracks in (subs or {}).items():
        if code == "live_chat" or not tracks:
            continue
        name = next((t.get("name") for t in tracks if t.get("name")), "") or code
        out[code] = name
    return out


def pick_auto_langs(auto: dict, wanted: list[str]) -> dict:
    """YouTube offers auto-translated captions in ~150 languages. Keep the original-language
    track(s) ("-orig") plus the languages the user cares about."""
    keep = {}
    for code, name in auto.items():
        base = code.split("-")[0]
        if code.endswith("-orig") or base in wanted:
            keep[code] = name
    return keep


def _base_opts() -> dict:
    opts = {"quiet": True, "no_warnings": True, "noprogress": True}
    ff = find_tool("ffmpeg")
    if ff:
        opts["ffmpeg_location"] = ff
    return opts


def cookie_file(cookies: str, url: str) -> str | None:
    """Write the browser's cookies for this site (sent by the Barq extension) as a cookies.txt
    file yt-dlp can read, so videos behind a sign-in download like they play in the browser."""
    import tempfile
    host = urlsplit(url).hostname or ""
    pairs = [c.strip().split("=", 1) for c in (cookies or "").split(";") if "=" in c]
    if not host or not pairs:
        return None
    parts = host.split(".")
    domain = "." + ".".join(parts[-2:]) if len(parts) >= 2 else host  # whole site, e.g. .youtube.com
    lines = ["# Netscape HTTP Cookie File"]
    for name, value in pairs:
        lines.append("\t".join([domain, "TRUE", "/", "TRUE", "2147483647", name.strip(), value.strip()]))
    fd, path = tempfile.mkstemp(prefix="barq-cookies-", suffix=".txt")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return path


def _unsupported(e: Exception) -> bool:
    return "unsupported url" in str(e).lower()


def _clean(e: Exception) -> str:
    return re.sub(r"^(ERROR:\s*)+", "", str(e)).strip()


def _scrape(url: str, referer: str | None = None, cookies: str | None = None):
    from .scrape import find_media
    try:
        return find_media(url, referer, cookies or None)
    except Exception:  # noqa: BLE001 - a failed look just means "nothing found"
        return None


async def fetch_info(url: str, cookies: str = "") -> MediaInfo:
    """Get title and available qualities without downloading (for the UI's quality picker)."""
    jar = cookie_file(cookies, url)

    def work(u=url, headers=None):
        opts = {**_base_opts(), "extract_flat": "in_playlist"}
        if jar:
            opts["cookiefile"] = jar
        if headers:
            opts["http_headers"] = headers
        with yt_dlp.YoutubeDL(opts) as ydl:
            return ydl.extract_info(u, download=False)
    try:
        info = await asyncio.to_thread(work)
    except YtDownloadError as e:
        if not _unsupported(e):
            raise SiteError(_clean(e)) from e
        found = await asyncio.to_thread(_scrape, url, None, cookies)
        if not found:
            raise SiteError(NOT_SUPPORTED) from e
        try:
            info = await asyncio.to_thread(work, found.url, {"Referer": found.referer})
        except YtDownloadError as e2:
            raise SiteError(_clean(e2)) from e2
        if found.title and (info.get("extractor_key") or "").lower() in ("generic", ""):
            info["title"] = found.title
        info["extractor_key"] = urlsplit(url).netloc.removeprefix("www.")
    if info.get("_type") == "playlist":
        entries = list(info.get("entries") or [])
        # A YouTube channel lists its tabs (Videos, Shorts, Live): open the Videos tab.
        tabs = [e for e in entries if e.get("_type") in ("url", "playlist") and
                re.search(r"/(videos|shorts|streams)/?$", e.get("url") or "")]
        if tabs and len(tabs) == len(entries):
            tab = next((t for t in tabs if t["url"].rstrip("/").endswith("/videos")), tabs[0])
            sub = await asyncio.to_thread(work, tab["url"])
            entries = list(sub.get("entries") or [])
        items = [(e.get("url") or e.get("webpage_url"), e.get("title") or "")
                 for e in entries if e.get("url") or e.get("webpage_url")]
        return MediaInfo(info.get("title") or "Playlist", None, None, [], True, len(items),
                         site=info.get("extractor_key") or "", items=items)
    formats = info.get("formats") or [info]
    heights = sorted({f["height"] for f in formats if f.get("height") and f.get("vcodec") != "none"}, reverse=True)
    return MediaInfo(info.get("title") or "video", info.get("duration"), info.get("thumbnail"), heights,
                     sizes=estimate_sizes(formats, info.get("duration")),
                     site=info.get("extractor_key") or info.get("webpage_url_domain") or "",
                     subtitles=_sub_names(info.get("subtitles")),
                     auto_subtitles=pick_auto_langs(_sub_names(info.get("automatic_captions")),
                                                    ["en", "ar", "tr"]),
                     chapters=len(info.get("chapters") or []))


def _fsize(f: dict, duration: float | None) -> int:
    n = f.get("filesize") or f.get("filesize_approx")
    if not n and duration and f.get("tbr"):
        n = f["tbr"] * 1000 / 8 * duration
    return int(n or 0)


def estimate_sizes(formats: list[dict], duration: float | None) -> dict:
    """Rough download size per quality, like video sites' own download menus show."""
    audio = [f for f in formats if f.get("vcodec") == "none" and f.get("acodec") not in (None, "none")]
    best_audio = max((_fsize(f, duration) for f in audio), default=0)
    out = {}
    for f in formats:
        h = f.get("height")
        if not h or f.get("vcodec") == "none":
            continue
        size = _fsize(f, duration)
        if not size:
            continue
        if f.get("acodec") == "none":
            size += best_audio  # video-only stream gets merged with the audio
        out[h] = max(out.get(h, 0), size)
    if best_audio:
        out[0] = best_audio
    return out


def format_selector(max_height: int | None, audio_only: bool) -> str:
    if audio_only:
        return "bestaudio[ext=m4a]/bestaudio/best"
    h = f"[height<={max_height}]" if max_height else ""
    # Prefer H.264/AAC in MP4 (plays everywhere, seeks perfectly), then anything.
    return (f"bestvideo{h}[vcodec^=avc1]+bestaudio[ext=m4a]/"
            f"bestvideo{h}+bestaudio/best{h}/best")


def postprocessors(audio_only: bool, audio_format: str, subs: bool, chapters: bool, cover: bool) -> list[dict]:
    """Same order as yt-dlp's own command line uses."""
    pps: list[dict] = []
    if subs and not audio_only:
        # .srt next to the video (most players pick it up) and embedded in the MP4 too.
        pps.append({"key": "FFmpegSubtitlesConvertor", "format": "srt", "when": "before_dl"})
    if cover:
        pps.append({"key": "FFmpegThumbnailsConvertor", "format": "jpg", "when": "before_dl"})
    if audio_only:
        pps.append({"key": "FFmpegExtractAudio", "preferredcodec": audio_format})
    if subs and not audio_only:
        pps.append({"key": "FFmpegEmbedSubtitle", "already_have_subtitle": True})
    # Title/artist tags always; chapters only when asked (lets players jump between parts).
    pps.append({"key": "FFmpegMetadata", "add_chapters": chapters, "add_metadata": True})
    if cover:
        pps.append({"key": "EmbedThumbnail", "already_have_thumbnail": False})
    return pps


class SiteDownloader:
    """Same interface as ``engine.Downloader``: ``await run()``, ``pause()``, ``on_progress``."""

    def __init__(
        self,
        url: str,
        dest_dir: str | Path = ".",
        max_height: int | None = None,
        audio_only: bool = False,
        audio_format: str = "mp3",
        sub_langs: list[str] | None = None,
        embed_chapters: bool = True,
        embed_cover: bool = True,
        playlist: bool = False,
        connections: int = 8,
        speed_limit: int | None = None,
        on_progress: Callable[[Progress], None] | None = None,
        cookies_from_browser: str | None = None,
        referer: str | None = None,
        filename: str | None = None,
        cookies: str = "",
        clip: dict | None = None,
    ):
        if yt_dlp is None:
            raise SiteError("yt-dlp is not installed")
        self.url = url
        self.dest_dir = Path(dest_dir)
        self.max_height = max_height
        self.audio_only = audio_only
        self.audio_format = audio_format
        self.sub_langs = list(sub_langs or [])  # e.g. ["en", "ar-orig"]; [] = no subtitles
        self.embed_chapters = embed_chapters
        self.embed_cover = embed_cover
        self.playlist = playlist
        self.connections = connections
        self.speed_limit = speed_limit
        self.on_progress = on_progress
        self.cookies_from_browser = cookies_from_browser
        self.referer = referer
        self.cookies = cookies  # "a=1; b=2" from the browser extension (signed-in sites)
        self.filename = filename  # optional title for the saved file (streams have no title)
        # Only download part of the video: {"start": s, "end": s, "mode": "fast" | "exact" | "gif"}
        self.clip = clip if clip and not playlist else None
        self.status = Status.QUEUED
        self.files: list[Path] = []
        self._seen: list[tuple[str, str]] = []  # (partial, final) files of this download, for preview
        self.error: str | None = None
        self._pause = threading.Event()

    def pause(self) -> None:
        self._pause.set()

    @property
    def current_file(self) -> str | None:
        """The first stream (the video, when video and audio come separately) as far as it got."""
        for tmp, final in self._seen:
            for f in (tmp, final):
                if f and Path(f).exists():
                    return f
        return None

    def _hook(self, d: dict) -> None:
        if self._pause.is_set():
            raise _Paused()
        if d["status"] == "downloading":
            pair = (d.get("tmpfilename") or "", d.get("filename") or "")
            if pair not in self._seen:
                self._seen.append(pair)
        if d["status"] == "downloading" and self.on_progress:
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or -1
            self.on_progress(Progress(int(d.get("downloaded_bytes") or 0), int(total),
                                      float(d.get("speed") or 0), self.connections))

    def _post_hook(self, filename: str) -> None:
        # Called by yt-dlp with the final file path, after merging/conversion.
        self.files.append(Path(filename))

    def _opts(self) -> dict:
        self.dest_dir.mkdir(parents=True, exist_ok=True)
        tmpl = "%(playlist_title)s/%(playlist_index)03d - %(title)s.%(ext)s" if self.playlist \
            else "%(title)s.%(ext)s"
        opts = {
            **_base_opts(),
            "outtmpl": str(self.dest_dir / tmpl),
            "format": format_selector(self.max_height, self.audio_only),
            "noplaylist": not self.playlist,
            "continuedl": True,
            "retries": 20,
            "fragment_retries": 20,
            "concurrent_fragment_downloads": self.connections,
            "windowsfilenames": True,
            "progress_hooks": [self._hook],
            "post_hooks": [self._post_hook],
            "postprocessors": [],
        }
        if self.speed_limit:
            opts["ratelimit"] = self.speed_limit
        if self.referer:
            opts["http_headers"] = {"Referer": self.referer}
        if self.filename and not self.playlist:
            from ..engine.naming import sanitize
            stem = sanitize(self.filename)
            if Path(stem).suffix.lower() in {".mp4", ".mkv", ".webm", ".mp3", ".m4a", ".mov", ".ts"}:
                stem = Path(stem).stem
            opts["outtmpl"] = str(self.dest_dir / (stem.replace("%", "%%") + ".%(ext)s"))
        if self.cookies_from_browser:
            opts["cookiesfrombrowser"] = (self.cookies_from_browser,)
        elif self.cookies:
            jar = cookie_file(self.cookies, self.url)
            if jar:
                opts["cookiefile"] = jar
        opts["postprocessors"] = postprocessors(self.audio_only, self.audio_format, bool(self.sub_langs),
                                                self.embed_chapters, self.embed_cover)
        if not self.audio_only:
            opts["merge_output_format"] = "mp4"
        if self.clip:
            from yt_dlp.utils import download_range_func
            start, end = float(self.clip.get("start") or 0), float(self.clip.get("end") or 0)
            opts["download_ranges"] = download_range_func(None, [(start, end if end > start else float("inf"))])
            # Exact cuts (and GIFs, which start on the chosen frame) need the cut points re-encoded.
            opts["force_keyframes_at_cuts"] = self.clip.get("mode") in ("exact", "gif")
            opts["outtmpl"] = opts["outtmpl"].replace(".%(ext)s", " (clip).%(ext)s")
        if self.sub_langs and not self.audio_only:
            # Ask for both kinds; yt-dlp takes the person-made track when a language has one.
            opts.update(writesubtitles=True, writeautomaticsub=True, subtitleslangs=self.sub_langs,
                        subtitlesformat="srt/vtt/best")
        if self.embed_cover:
            opts["writethumbnail"] = True
        return opts

    async def run(self) -> Status:
        self._pause.clear()
        self.status = Status.DOWNLOADING

        def work():
            with yt_dlp.YoutubeDL(self._opts()) as ydl:
                ydl.download([self.url])

        try:
            try:
                await asyncio.to_thread(work)
            except YtDownloadError as e:
                if self._pause.is_set() or not _unsupported(e):
                    raise
                # A site yt-dlp doesn't know: look for the video file on the page itself.
                found = await asyncio.to_thread(_scrape, self.url, self.referer, self.cookies)
                if not found:
                    raise SiteError(NOT_SUPPORTED) from e
                self.url, self.referer = found.url, found.referer
                if not self.filename and found.title:
                    self.filename = found.title
                await asyncio.to_thread(work)
        except (_Paused, YtDownloadError, SiteError) as e:
            if self._pause.is_set():
                self.status = Status.PAUSED
                return self.status
            self.status = Status.FAILED
            self.error = _clean(e)
            raise SiteError(self.error) from e

        # Make every video seek instantly (fixes the "+10 seconds keeps loading" problem).
        from ..postprocess.video import VideoFixError, fix_video, is_video
        fixed = []
        for f in self.files:
            if f.exists() and is_video(f):
                try:
                    fixed.append(fix_video(f).path)
                    continue
                except VideoFixError:
                    pass
            fixed.append(f)
        self.files = fixed
        self.status = Status.COMPLETED
        return self.status
