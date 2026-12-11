"""Expired-link repair: continue a stopped download from a fresh link to the same file.

Download links from file hosts and CDNs often stop working after a few hours (HTTP 403/410).
Getting a new link (click download again on the page) and pointing the old download at it keeps
everything already downloaded. Before switching, we make sure the new link is really the same
file: same size, and the bytes we already have match what the new link sends.
"""
from __future__ import annotations

from pathlib import Path

import httpx

from .downloader import USER_AGENT, filename_from_response
from .models import DownloadState

SAMPLE = 64 * 1024
EXPIRED_CODES = (401, 403, 404, 410)


class RelinkError(Exception):
    pass


def is_expired_error(error: str) -> bool:
    """Does this error message mean the link stopped working (as opposed to a network problem)?"""
    e = error or ""
    return "link may have expired" in e or any(f"HTTP {c}" in e for c in EXPIRED_CODES)


async def relink(state_path: str | Path, new_url: str, headers: dict | None = None,
                 timeout: float = 20.0) -> DownloadState:
    """Point a partly downloaded file's saved state at ``new_url`` after checking it's the same file.
    Raises RelinkError (with a reason a person can read) if it isn't."""
    st = DownloadState.load(state_path)
    async with httpx.AsyncClient(follow_redirects=True, timeout=timeout,
                                 headers={"User-Agent": USER_AGENT, **(headers or {})}) as c:
        # 1. Size and resume support
        try:
            async with c.stream("GET", new_url, headers={"Range": "bytes=0-0"}) as r:
                r.raise_for_status()
                size, ranges = -1, False
                if r.status_code == 206 and "content-range" in r.headers:
                    ranges = True
                    t = r.headers["content-range"].rsplit("/", 1)[-1]
                    size = int(t) if t.isdigit() else -1
                elif "content-length" in r.headers:
                    size = int(r.headers["content-length"])
                name = filename_from_response(str(r.url), r.headers)
        except httpx.HTTPStatusError as e:
            raise RelinkError(f"The new link doesn't work either (HTTP {e.response.status_code})") from e
        except httpx.TransportError as e:
            raise RelinkError(f"Couldn't reach the new link: {e}") from e
        if st.downloaded and not ranges:
            raise RelinkError("The new link's server doesn't allow continuing, so the download would restart")
        if st.total_size > 0 and size > 0 and size != st.total_size:
            raise RelinkError(f"That's a different file ({name}, {size:,} bytes instead of {st.total_size:,})")

        # 2. Compare bytes we already have with what the new link sends
        seg = max(st.segments, key=lambda s: s.done, default=None)
        part = Path(st.dest + ".part")
        etag = last_mod = None
        if seg and seg.done > 0 and part.exists():
            n = min(seg.done, SAMPLE)
            with open(part, "rb") as f:
                f.seek(seg.start)
                have = f.read(n)
            try:
                r = await c.get(new_url, headers={"Range": f"bytes={seg.start}-{seg.start + n - 1}"})
                r.raise_for_status()
            except httpx.HTTPError as e:
                raise RelinkError(f"Couldn't check the new link: {e}") from e
            if r.status_code != 206 or r.content[:n] != have:
                raise RelinkError("The new link sends different data, so it isn't the same file")
            etag, last_mod = r.headers.get("etag"), r.headers.get("last-modified")

    st.url = new_url
    st.accepts_ranges = ranges or st.accepts_ranges
    if size > 0:
        st.total_size = size
    # The old server's ETag means nothing to the new one; use the new link's own (or none).
    st.etag, st.last_modified = etag, last_mod
    st.error = None
    st.save()
    return st
