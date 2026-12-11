"""Watch a video (or listen to audio) while it's still downloading.

The player reads the partly downloaded file directly. Two things make that work:
* Only the start of the file must be there, without gaps: we play the downloaded "prefix".
* MP4 files often keep their index (moov box) at the very end. Without it no player can start,
  so we fetch just that box from the server and write it into the file at its place.
"""
from __future__ import annotations

import os
import struct
from pathlib import Path

import httpx

from ..engine.downloader import USER_AGENT

MP4_LIKE = {".mp4", ".m4v", ".m4a", ".mov", ".3gp"}
MAX_INDEX = 64 * 1024 * 1024  # don't fetch more than this for the index


class PreviewError(Exception):
    pass


def covered(segments: list, start: int, end: int) -> bool:
    """Is every byte in [start, end] downloaded? segments: [(start, end, done), ...]"""
    pos = start
    for s, e, d in sorted(segments):
        if s > pos:
            break
        pos = max(pos, s + d)
        if pos > end:
            return True
    return pos > end


def contiguous_prefix(segments: list) -> int:
    """How many bytes from the start are downloaded without a gap."""
    pos = 0
    for s, e, d in sorted(segments):
        if s > pos:
            break
        pos = max(pos, s + d)
    return pos


def _boxes(f, limit: int):
    """Top-level MP4 boxes (type, offset, size) whose headers lie within ``limit`` bytes."""
    pos = 0
    while pos + 8 <= limit:
        f.seek(pos)
        size, typ = struct.unpack(">I4s", f.read(8))
        hdr = 8
        if size == 1:
            if pos + 16 > limit:
                return
            size = struct.unpack(">Q", f.read(8))[0]
            hdr = 16
        elif size == 0:
            yield typ.decode("latin-1"), pos, -1
            return
        if size < hdr:
            return
        yield typ.decode("latin-1"), pos, size
        pos += size


async def prepare(path: str | Path, total: int, segments: list, url: str | None = None,
                  headers: dict | None = None) -> tuple[Path, int]:
    """Make the partly downloaded file playable. Returns (file to play, bytes playable from the start)."""
    p = Path(path)
    if not p.exists():
        raise PreviewError("Nothing downloaded yet")
    if not segments:  # sequential download (video sites): the file is exactly what's there
        prefix = p.stat().st_size
    else:
        prefix = contiguous_prefix(segments)
    if prefix < 256 * 1024:
        raise PreviewError("Not enough downloaded yet to preview; try again in a moment")
    name = p.name[:-5] if p.name.endswith(".part") else p.name
    if Path(name).suffix.lower() not in MP4_LIKE or total <= 0 or not segments:
        return p, prefix
    with open(p, "rb") as f:
        boxes = list(_boxes(f, prefix))
    if any(t == "moov" and (size < 0 or covered(segments, off, off + size - 1)) for t, off, size in boxes):
        return p, prefix  # index at the start (or already downloaded)
    mdat = next(((off, size) for t, off, size in boxes if t == "mdat" and size > 0), None)
    if not mdat:
        raise PreviewError("This video can't be previewed until more of it is downloaded")
    start = mdat[0] + mdat[1]  # the index usually comes right after the media data
    if start >= total or total - start > MAX_INDEX:
        raise PreviewError("This video can't be previewed until it's finished")
    if not covered(segments, start, total - 1):
        if not url:
            raise PreviewError("This video can't be previewed until it's finished")
        async with httpx.AsyncClient(follow_redirects=True, timeout=30,
                                     headers={"User-Agent": USER_AGENT, **(headers or {})}) as c:
            r = await c.get(url, headers={"Range": f"bytes={start}-{total - 1}"})
            if r.status_code != 206 or len(r.content) != total - start:
                raise PreviewError("The server didn't send the video's index; preview works once it's finished")
        # Same bytes the download will write there later, so writing them now is harmless.
        fd = os.open(p, os.O_WRONLY | getattr(os, "O_BINARY", 0))
        try:
            os.lseek(fd, start, os.SEEK_SET)
            os.write(fd, r.content)
        finally:
            os.close(fd)
    return p, prefix
