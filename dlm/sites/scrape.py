"""Find the video file on a page that yt-dlp doesn't know (file hosts like mp4upload).

Many small video hosts hide the file link inside "packed" JavaScript or an embedded player
page. This looks in the page, unpacks that JavaScript, follows embedded player frames, and
tries the usual ``/embed-<id>.html`` player page of XFileSharing-style hosts.
"""
from __future__ import annotations

import html
import re
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

import httpx

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
NOT_SUPPORTED = ("This site isn't supported and no video was found on the page. "
                 "Play the video in your browser, then use the Barq button on it.")

_MEDIA = re.compile(
    r"""(?P<u>(?:https?:)?//[^"'\s<>()\\]+?\.(?P<ext>mp4|m4v|webm|mkv|mov|flv|m3u8|mpd)(?:\?[^"'\s<>()\\]*)?)(?=["'\s<>)\\]|$)""",
    re.I)
_PACKED = re.compile(
    r"""eval\(function\(p,a,c,k,e,[rd]\).*?\}\(\s*(['"])(?P<p>.*?)\1\s*,\s*(?P<a>\d+)\s*,\s*(?P<c>\d+)\s*,"""
    r"""\s*(['"])(?P<k>.*?)\5\.split\(['"]\|['"]\)""", re.S)
_IFRAME = re.compile(r"""<iframe[^>]+?src\s*=\s*["']([^"']+)["']""", re.I)
_TITLE = re.compile(r"""<meta[^>]+property=["']og:title["'][^>]+content=["']([^"']+)|<title[^>]*>([^<]+)</title>""", re.I)
_SKIP = re.compile(r"preview|trailer|thumb|sprite|/ads?/|advert|promo|intro\.mp4|blank\.mp4", re.I)
_DIGITS = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"


@dataclass
class Found:
    url: str
    referer: str
    title: str = ""


def _decode(word: str, base: int) -> int:
    n = 0
    for ch in word:
        d = _DIGITS.find(ch)
        if d < 0 or d >= base:
            raise ValueError(word)
        n = n * base + d
    return n


def unpack(text: str) -> str:
    """Undo Dean Edwards' JavaScript packer (``eval(function(p,a,c,k,e,d)...``), as often as it's used."""
    out = []
    for m in _PACKED.finditer(text):
        p, a, keys = m["p"], int(m["a"]), m["k"].split("|")
        p = p.replace("\\'", "'").replace('\\"', '"')

        def sub(w, keys=keys, a=a):
            word = w.group(0)
            try:
                i = _decode(word, a)
            except ValueError:
                return word
            return keys[i] if i < len(keys) and keys[i] else word
        out.append(re.sub(r"\b\w+\b", sub, p))
    return "\n".join(out)


def media_links(text: str, base_url: str) -> list[str]:
    """Video file and stream links in a page, best first."""
    text = html.unescape(text).replace("\\/", "/")
    text = text + "\n" + unpack(text)
    seen, found = set(), []
    for m in _MEDIA.finditer(text):
        u = urljoin(base_url, m["u"])
        if u in seen or _SKIP.search(u):
            continue
        seen.add(u)
        found.append((0 if m["ext"].lower() in ("mp4", "m4v", "webm", "mkv", "mov") else 1, len(found), u))
    return [u for *_, u in sorted(found)]


def _title(text: str) -> str:
    m = _TITLE.search(text)
    t = html.unescape((m.group(1) or m.group(2)) if m else "").strip()
    t = re.sub(r"^(watch|download)\s+", "", t, flags=re.I)
    t = re.sub(r"\s*[-|–]\s*[^-|–]*$", "", t) if len(t) > 12 else t  # " - SiteName"
    return t.strip()


def _embed_guess(url: str) -> str | None:
    """XFileSharing hosts (mp4upload and many others): /<12-char id> -> /embed-<id>.html."""
    s = urlsplit(url)
    m = re.fullmatch(r"/([a-z0-9]{12})(?:/[^/]*)?(?:\.html?)?", s.path, re.I)
    return f"{s.scheme}://{s.netloc}/embed-{m.group(1)}.html" if m else None


def find_media(url: str, referer: str | None = None, cookies: str | None = None,
               timeout: float = 20) -> Found | None:
    headers = {"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"}
    if cookies:
        headers["Cookie"] = cookies
    title = ""
    with httpx.Client(headers=headers, follow_redirects=True, timeout=timeout) as c:
        def get(u: str, ref: str | None) -> str:
            try:
                r = c.get(u, headers={"Referer": ref} if ref else None)
            except httpx.HTTPError:
                return ""
            ctype = r.headers.get("content-type", "")
            return r.text if r.status_code < 400 and ("html" in ctype or "javascript" in ctype or not ctype) else ""

        pages = [(url, referer)]
        guess = _embed_guess(url)
        if guess:
            pages.append((guess, url))
        done: set[str] = set()
        while pages and len(done) < 6:
            page, ref = pages.pop(0)
            if page in done:
                continue
            done.add(page)
            text = get(page, ref)
            if not text:
                continue
            title = title or _title(text)
            links = media_links(text, page)
            if links:
                return Found(links[0], page, title)
            for src in _IFRAME.findall(text)[:4]:
                src = urljoin(page, html.unescape(src))
                if src.startswith("http") and src not in done:
                    pages.append((src, page))
    return None
