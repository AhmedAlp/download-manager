"""Watch any web page: remember its links, and hand back the new ones that match a filter.

Used by auto-follow for pages that are not a channel or a feed, such as a series page on a film
site. The page is read like a browser would (with the sign-in cookies the extension passed). When
the list of links is built by scripts and the plain page has none, the page is opened in a hidden
Edge / Chrome window (``--headless --dump-dom``) and the finished page is read instead. That uses the
browser already on the PC, so Barq doesn't have to ship a second browser.
"""
from __future__ import annotations

import glob
import html as html_mod
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit, urlunsplit

from .settings import CATEGORIES

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/131.0 Safari/537.36")
FILE_EXTS = set().union(*CATEGORIES.values()) | {".m3u8", ".torrent"}
_A = re.compile(r"""<a\b[^>]*?\bhref\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))[^>]*>(.*?)</a\s*>""", re.I | re.S)
_TAGS = re.compile(r"<[^>]+>")
_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
_SKIP_SCHEMES = ("javascript:", "mailto:", "tel:", "data:", "#", "about:")
_JUNK = re.compile(r"/(login|signin|sign-in|register|signup|account|privacy|terms|contact|about|faq|help|dmca|"
                   r"tag|tags|category|categories|search|cart|feed)(/|$)|/wp-(admin|login)|\.(css|js|png|jpe?g|gif|"
                   r"svg|ico|webp|woff2?)(\?|$)", re.I)


class WatchError(Exception):
    pass


@dataclass
class Link:
    url: str
    text: str

    @property
    def is_file(self) -> bool:
        return Path(urlsplit(self.url).path).suffix.lower() in FILE_EXTS

    @property
    def title(self) -> str:
        if self.text:
            return self.text
        name = unquote(urlsplit(self.url).path.rstrip("/").rsplit("/", 1)[-1])
        return re.sub(r"[-_]+", " ", name).strip() or self.url


# ------------------------------------------------------------------- links
def normalize(url: str) -> str:
    """Same link, same key: no #fragment, no trailing slash, lower-case host."""
    u = urlsplit(url)
    path = u.path.rstrip("/") or "/"
    return urlunsplit((u.scheme.lower(), u.netloc.lower(), path, u.query, ""))


def page_title(page: str) -> str:
    m = _TITLE.search(page)
    return html_mod.unescape(_TAGS.sub("", m.group(1))).strip()[:120] if m else ""


def extract_links(page: str, base: str) -> list[Link]:
    """Every <a href> on the page plus video files named in its scripts, in page order, once each."""
    out: dict[str, Link] = {}
    for m in _A.finditer(page):
        href = html_mod.unescape((m.group(1) or m.group(2) or m.group(3) or "").strip())
        if not href or href.lower().startswith(_SKIP_SCHEMES):
            continue
        url = urljoin(base, href)
        if not url.lower().startswith(("http://", "https://")):
            continue
        text = re.sub(r"\s+", " ", html_mod.unescape(_TAGS.sub(" ", m.group(4)))).strip()[:200]
        key = normalize(url)
        if key not in out:
            out[key] = Link(url.split("#")[0], text)
        elif text and not out[key].text:
            out[key].text = text
    try:
        from ..sites.scrape import media_links
        for url in media_links(page, base):
            out.setdefault(normalize(url), Link(url, ""))
    except Exception:  # noqa: BLE001 - scripts we can't read: the plain links still count
        pass
    page_key = normalize(base)
    return [link for k, link in out.items() if k != page_key]


def _host(url: str) -> str:
    h = (urlsplit(url).hostname or "").lower()
    return h[4:] if h.startswith("www.") else h


def _shape(url: str) -> tuple:
    """Links to items of one list look alike: same host, same depth, same first folder."""
    parts = [p for p in urlsplit(url).path.split("/") if p]
    return _host(url), len(parts), parts[0].lower() if len(parts) > 1 else "", bool(urlsplit(url).query)


def parse_pattern(pattern: str):
    """"episode, s02" = any of these words; "-trailer" leaves out; "/regex/" = a regular expression."""
    p = (pattern or "").strip()
    if len(p) > 2 and p.startswith("/") and p.endswith("/"):
        try:
            rx = re.compile(p[1:-1], re.I)
        except re.error as e:
            raise WatchError("That filter isn't a valid regular expression") from e
        return lambda text: bool(rx.search(text))
    words = [w.strip().lower() for w in re.split(r"[,\n]+", p) if w.strip()]
    want = [w for w in words if not w.startswith("-")]
    skip = [w[1:].strip() for w in words if w.startswith("-") and len(w) > 1]

    def match(text: str) -> bool:
        t = text.lower()
        return (not want or any(w in t for w in want)) and not any(w in t for w in skip)
    return match


def select(links: list[Link], page_url: str, pattern: str = "") -> list[Link]:
    """The links worth watching. With a filter: those that match it (address or link text).
    Without one: files, plus the biggest group of look-alike links on the same site
    (the episode / film list), so menus, ads and footers don't count as "new"."""
    if pattern.strip():
        match = parse_pattern(pattern)
        return [link for link in links if match(f"{unquote(link.url)} {link.text}")]
    site = _host(page_url)
    files = [link for link in links if link.is_file]
    pages = [link for link in links if not link.is_file and _host(link.url) == site and not _JUNK.search(link.url)
             and urlsplit(link.url).path.strip("/")]
    groups = Counter(_shape(link.url) for link in pages)
    best = [s for s, n in groups.most_common() if n >= 3 and s[1] >= 1]
    keep = {best[0]} if best else set()
    chosen = [link for link in pages if _shape(link.url) in keep]
    seen = {normalize(link.url) for link in chosen}
    return chosen + [f for f in files if normalize(f.url) not in seen]


# ------------------------------------------------------------- reading pages
def fetch_html(url: str, cookies: str = "", timeout: float = 25) -> str:
    import httpx
    headers = {"User-Agent": UA, "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
               "Accept-Language": "en-US,en;q=0.9"}
    if cookies:
        headers["Cookie"] = cookies
    try:
        with httpx.Client(follow_redirects=True, timeout=timeout, headers=headers) as c:
            r = c.get(url)
    except httpx.HTTPError as e:
        raise WatchError(f"Couldn't open the page: {str(e) or type(e).__name__}") from e
    if r.status_code >= 400:
        raise WatchError(f"The site answered HTTP {r.status_code}")
    return r.text


def find_browser() -> str | None:
    """Edge (always there on Windows 10/11), else Chrome, Brave or Chromium."""
    env = os.environ.get("BARQ_BROWSER")
    if env and os.path.isfile(env):
        return env
    if sys.platform == "win32":
        roots = [os.environ.get(k, "") for k in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA")]
        rel = (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe",
               r"BraveSoftware\Brave-Browser\Application\brave.exe")
        for r in rel:
            for root in roots:
                p = os.path.join(root, r) if root else ""
                if p and os.path.isfile(p):
                    return p
        return None
    for name in ("microsoft-edge", "google-chrome", "chromium", "chromium-browser", "brave-browser"):
        p = shutil.which(name)
        if p:
            return p
    found = sorted(glob.glob("/opt/pw-browsers/chromium*/chrome-linux*/chrome"))
    return found[-1] if found else None


def render_html(url: str, timeout: float = 45) -> str:
    """The page after its scripts ran, from a hidden browser window."""
    exe = find_browser()
    if not exe:
        raise WatchError("No Edge or Chrome found to read pages that are built by scripts")
    profile = tempfile.mkdtemp(prefix="barq-watch-")
    args = [exe, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
            "--mute-audio", "--disable-extensions", "--disable-background-networking", "--disable-component-update",
            f"--user-data-dir={profile}", f"--user-agent={UA}",
            "--virtual-time-budget=12000", "--dump-dom", url]
    if sys.platform != "win32":
        args.insert(1, "--no-sandbox")
    flags = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW
    try:
        r = subprocess.run(args, capture_output=True, timeout=timeout, creationflags=flags)
    except subprocess.TimeoutExpired as e:
        raise WatchError("The page took too long to load") from e
    except OSError as e:
        raise WatchError(str(e)) from e
    finally:
        shutil.rmtree(profile, ignore_errors=True)
    text = r.stdout.decode("utf-8", "replace")
    if "<" not in text:
        raise WatchError("The hidden browser couldn't open the page")
    return text


def read_page(url: str, pattern: str = "", cookies: str = "", render: str = "auto",
              fetch=None, renderer=None) -> tuple[str, list[Link], bool]:
    """(page title, links to watch, whether the hidden browser was needed).

    render: "auto" = only when the plain page has no matching links, "always", or "never"."""
    fetch, renderer = fetch or fetch_html, renderer or render_html
    page, links, used = "", [], False
    if render != "always":
        page = fetch(url, cookies)
        links = select(extract_links(page, url), url, pattern)
    if render == "always" or (render == "auto" and not links):
        try:
            rendered = renderer(url)
        except WatchError:
            if render == "always" or not page:
                raise
        else:
            page, used = rendered, True
            links = select(extract_links(page, url), url, pattern)
    return page_title(page), links, used
