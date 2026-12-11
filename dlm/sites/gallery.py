"""Social galleries: every photo and video of an Instagram, X, Reddit (and similar) post, album
or profile, through gallery-dl. The result opens in the page-grabber gallery to tick and download.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

# gallery-dl handles hundreds of sites; these are the ones where a "gallery" is what people want.
GALLERY_SITES = {
    "instagram", "twitter", "reddit", "imgur", "pinterest", "tumblr", "flickr", "deviantart", "artstation",
    "bluesky", "threads", "facebook", "tiktok", "vsco", "weibo", "pixiv", "imgbb", "catbox", "bunkr",
    "redgifs", "behance", "500px", "danbooru", "gelbooru", "civitai", "mastodon", "kemonoparty", "fanbox",
}
VIDEO_EXT = {"mp4", "webm", "mov", "m4v", "mkv", "gif"}


NOTHING_FOUND = ("No photos or videos found. If the post is private, open it in your browser while "
                 "signed in and send it with the Barq extension.")


class GalleryError(Exception):
    pass


@dataclass
class Gallery:
    title: str
    site: str
    items: list[dict] = field(default_factory=list)  # {url, type, w, h, thumb, name}


def site_of(url: str) -> str:
    try:
        from gallery_dl import extractor
    except ImportError:
        return ""
    try:
        ex = extractor.find(url)
    except Exception:  # noqa: BLE001
        return ""
    return ex.category if ex and ex.category in GALLERY_SITES else ""


def is_gallery(url: str) -> bool:
    return bool(site_of(url))


def _title(meta: dict, fallback: str) -> str:
    for k in ("title", "description", "content", "fullname", "username", "author", "subcategory"):
        v = meta.get(k)
        if isinstance(v, dict):
            v = v.get("name") or v.get("nick")
        if isinstance(v, str) and v.strip():
            return v.strip().splitlines()[0][:80]
    return fallback


def items_from(data: list, url: str) -> Gallery:
    """Turn gallery-dl's messages (Directory / Url / Queue) into gallery items."""
    from gallery_dl.extractor.message import Message
    site = ""
    title = ""
    items, seen = [], set()
    for msg in data:
        kind = msg[0]
        if kind == -1:
            raise GalleryError(msg[1].get("message") or msg[1].get("error") or "failed")
        if kind == Message.Directory:
            meta = msg[1]
            site = site or meta.get("category", "")
            title = title or _title(meta, "")
        elif kind in (Message.Url, Message.Queue):
            u, meta = msg[1], msg[2] if len(msg) > 2 else {}
            if not isinstance(u, str) or u in seen:
                continue
            seen.add(u)
            ext = (meta.get("extension") or u.split("?")[0].rsplit(".", 1)[-1]).lower()
            if u.startswith("ytdl:"):  # a video gallery-dl hands to yt-dlp
                u, typ = u[5:], "stream"
            else:
                typ = "video" if ext in VIDEO_EXT and ext != "gif" else "image"
            name = meta.get("filename") or ""
            items.append({"url": u, "type": typ, "w": int(meta.get("width") or 0), "h": int(meta.get("height") or 0),
                          "thumb": meta.get("display_url") or meta.get("thumbnail") or "",
                          "name": f"{name}.{ext}" if name and ext and len(ext) <= 5 else ""})
            site = site or meta.get("category", "")
    return Gallery(title or site or url, site, items)


def _list(url: str, cookies: str = "", limit: int = 500) -> Gallery:
    import io

    from gallery_dl import config, job
    from .ytdlp import cookie_file
    config.clear()
    config.set(("extractor",), "image-range", f"1-{limit}")
    config.set(("output",), "mode", "null")
    jar = cookie_file(cookies, url) if cookies else None
    if jar:
        config.set(("extractor",), "cookies", jar)
    j = job.DataJob(url, file=io.StringIO(), resolve=1)  # follow links to other hosts (Reddit -> Imgur)
    j.run()
    return items_from(j.data, url)


async def list_media(url: str, cookies: str = "") -> Gallery:
    g = await asyncio.to_thread(_list, url, cookies)
    if not g.items:
        raise GalleryError(NOTHING_FOUND)
    return g
