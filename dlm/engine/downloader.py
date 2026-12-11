"""Multi-connection, resumable HTTP(S) downloader.

How it works:
* The server is probed with a 1-byte range request to learn the size and
  whether it supports ranges.
* The file is split into segments, each fetched by its own connection and
  written straight to its offset in a preallocated ``.part`` file.
* When a connection finishes early it takes half of the biggest remaining
  segment (dynamic splitting), so all connections stay busy until the end.
* Progress is saved to ``<file>.dlm.json`` every second, so a pause, crash,
  or reboot resumes where it left off.
* Failed connections retry with backoff. If the file on the server changed
  since the download started (ETag / Last-Modified), it restarts cleanly
  instead of producing a corrupted mix of two files.
* Only after the size (and optional checksum) are verified is the ``.part``
  file renamed to its real name, so a finished file is never a broken file.
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import httpx

from .models import DownloadState, Segment, Status
from .naming import filename_from_response, unique_path
from .ratelimit import RateLimiter

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)
MIN_SPLIT = 512 * 1024  # never split a segment below this many remaining bytes
WRITE_BUFFER = 256 * 1024
SAVE_INTERVAL = 1.0


class DownloadError(Exception):
    pass


class FileChangedError(DownloadError):
    """The remote file changed since the download began."""


@dataclass
class Progress:
    downloaded: int
    total: int
    speed: float  # bytes/second, smoothed
    connections: int

    @property
    def percent(self) -> float:
        return 100.0 * self.downloaded / self.total if self.total > 0 else 0.0

    @property
    def eta(self) -> float | None:
        if self.total <= 0 or self.speed <= 0:
            return None
        return (self.total - self.downloaded) / self.speed


ProgressCallback = Callable[[Progress], None]


class Downloader:
    def __init__(
        self,
        url: str,
        dest_dir: str | Path = ".",
        filename: str | None = None,
        connections: int = 8,
        max_retries: int = 10,
        speed_limit: int | None = None,
        checksum: str | None = None,
        headers: dict[str, str] | None = None,
        on_progress: ProgressCallback | None = None,
        timeout: float = 30.0,
        global_limiter: RateLimiter | None = None,
        dir_resolver: Callable[[str], str | Path] | None = None,
    ):
        self.url = url
        self.dest_dir = Path(dest_dir)
        self.filename = filename
        self.connections = max(1, connections)
        self.max_retries = max_retries
        self.limiter = RateLimiter(speed_limit)
        self.global_limiter = global_limiter  # shared by all downloads (app-wide speed limit)
        self.dir_resolver = dir_resolver  # picks the folder once the file name is known
        self.checksum = checksum
        self.headers = {"User-Agent": USER_AGENT, **(headers or {})}
        self.on_progress = on_progress
        self.timeout = timeout

        self.state: DownloadState | None = None
        self._pause = asyncio.Event()
        self._active: set[int] = set()  # indexes of segments being fetched
        self._fh = None
        self._dirty = False
        self._speed = 0.0

    # ------------------------------------------------------------------ public
    def pause(self) -> None:
        """Stop all connections; progress is kept and ``run()`` returns."""
        self._pause.set()

    def set_speed_limit(self, bytes_per_sec: int | None) -> None:
        self.limiter.set_rate(bytes_per_sec)

    @classmethod
    def from_state_file(cls, path: str | Path, **kw) -> "Downloader":
        st = DownloadState.load(path)
        kw.setdefault("checksum", st.checksum)
        d = cls(st.url, Path(st.dest).parent, Path(st.dest).name, **kw)
        d.state = st
        return d

    async def run(self) -> DownloadState:
        """Download (or resume) until finished, paused, or failed."""
        self._pause.clear()
        limits = httpx.Limits(max_connections=self.connections + 2)
        timeout = httpx.Timeout(self.timeout, connect=15.0)
        async with httpx.AsyncClient(
            follow_redirects=True, headers=self.headers, limits=limits, timeout=timeout
        ) as client:
            self.client = client
            try:
                await self._prepare()
                await self._download_all()
                if self._pause.is_set() and not self._all_finished():
                    self.state.status = Status.PAUSED
                    self._save()
                    return self.state
                await self._finish()
            except FileChangedError:
                self._reset()
                return await self.run()
            except Exception as e:  # noqa: BLE001 - surface any failure as FAILED
                if self.state:
                    self.state.status = Status.FAILED
                    self.state.error = f"{type(e).__name__}: {e}"
                    self._save()
                raise
            finally:
                self._close_file()
        return self.state

    # --------------------------------------------------------------- prepare
    async def _probe(self) -> httpx.Response:
        for attempt in range(self.max_retries + 1):
            try:
                async with self.client.stream("GET", self.url, headers={"Range": "bytes=0-0"}) as r:
                    r.raise_for_status()
                    return r
            except (httpx.TransportError, httpx.HTTPStatusError) as e:
                if isinstance(e, httpx.HTTPStatusError) and e.response.status_code < 500 \
                        and e.response.status_code not in (408, 429):
                    raise DownloadError(f"Server refused the download: HTTP {e.response.status_code}") from e
                if attempt == self.max_retries:
                    raise DownloadError(f"Could not reach server: {e}") from e
                await asyncio.sleep(min(2 ** attempt, 30))
        raise AssertionError("unreachable")

    async def _prepare(self) -> None:
        if self.state is None:
            existing = None
            if self.filename:
                p = self.dest_dir / self.filename
                if Path(str(p) + ".dlm.json").exists():
                    existing = DownloadState.load(str(p) + ".dlm.json")
            if existing and existing.url == self.url:
                self.state = existing
        if self.state and self.state.part_path.exists() and self.state.segments:
            self.state.status = Status.DOWNLOADING
            self._open_file(preallocate=False)
            return

        if self.state:  # state without .part file: start over
            self.state.segments = []
        else:
            self.state = DownloadState(url=self.url, dest="", checksum=self.checksum)
        self.state.status = Status.PROBING
        r = await self._probe()
        st = self.state
        total = -1
        if r.status_code == 206 and "content-range" in r.headers:
            st.accepts_ranges = True
            total_s = r.headers["content-range"].rsplit("/", 1)[-1]
            total = int(total_s) if total_s.isdigit() else -1
        elif "content-length" in r.headers:
            total = int(r.headers["content-length"])
        st.total_size = total
        st.etag = r.headers.get("etag")
        st.last_modified = r.headers.get("last-modified")
        if not st.dest:
            name = self.filename or filename_from_response(str(r.url), r.headers)
            if self.dir_resolver:
                self.dest_dir = Path(self.dir_resolver(name))
            self.dest_dir.mkdir(parents=True, exist_ok=True)
            st.dest = str(unique_path(self.dest_dir / name))
        st.segments = self._plan_segments(total, st.accepts_ranges)
        st.status = Status.DOWNLOADING
        self._open_file(preallocate=True)
        self._save()

    def _plan_segments(self, total: int, ranges: bool) -> list[Segment]:
        if not ranges or total <= 0:
            return [Segment(0, total - 1 if total > 0 else -1)]
        n = max(1, min(self.connections, total // MIN_SPLIT or 1))
        size = total // n
        segs = []
        for i in range(n):
            start = i * size
            end = total - 1 if i == n - 1 else start + size - 1
            segs.append(Segment(start, end))
        return segs

    def _reset(self) -> None:
        self._close_file()
        st = self.state
        for p in (st.part_path, st.state_path):
            try:
                p.unlink()
            except FileNotFoundError:
                pass
        st.segments = []
        st.etag = st.last_modified = None

    # ------------------------------------------------------------- file I/O
    def _open_file(self, preallocate: bool) -> None:
        p = self.state.part_path
        if preallocate or not p.exists():
            with open(p, "wb") as f:
                if self.state.total_size > 0:
                    f.truncate(self.state.total_size)
        self._fh = open(p, "r+b")

    def _close_file(self) -> None:
        if self._fh:
            self._fh.flush()
            os.fsync(self._fh.fileno())
            self._fh.close()
            self._fh = None

    def _write(self, offset: int, data: bytes) -> None:
        # Single-threaded event loop: seek+write is atomic with respect to other tasks.
        self._fh.seek(offset)
        self._fh.write(data)

    def _save(self) -> None:
        if self._fh:
            self._fh.flush()
        self.state.save()
        self._dirty = False

    # ------------------------------------------------------------- download
    def _all_finished(self) -> bool:
        st = self.state
        if st.total_size <= 0:
            return all(s.end >= 0 and s.finished for s in st.segments) if st.segments else False
        return st.downloaded >= st.total_size

    def _next_segment(self) -> int | None:
        segs = self.state.segments
        for i, s in enumerate(segs):
            if i not in self._active and not s.finished:
                return i
        if not self.state.accepts_ranges:
            return None
        # Dynamic split: take the second half of the largest active segment.
        best, best_rem = None, 0
        for i in self._active:
            s = segs[i]
            rem = s.end - s.position + 1
            if rem > best_rem:
                best, best_rem = i, rem
        if best is None or best_rem < 2 * MIN_SPLIT:
            return None
        s = segs[best]
        mid = s.position + best_rem // 2
        new = Segment(mid, s.end)
        s.end = mid - 1
        segs.append(new)
        return len(segs) - 1

    async def _download_all(self) -> None:
        st = self.state
        if not st.accepts_ranges:
            # Without range support we can't resume: always restart from 0.
            st.segments = [Segment(0, st.total_size - 1 if st.total_size > 0 else -1)]
        workers = [asyncio.create_task(self._worker()) for _ in range(self.connections if st.accepts_ranges else 1)]
        reporter = asyncio.create_task(self._reporter())
        try:
            results = await asyncio.gather(*workers, return_exceptions=True)
        finally:
            reporter.cancel()
            try:
                await reporter
            except asyncio.CancelledError:
                pass
        self._save()
        for r in results:
            if isinstance(r, FileChangedError):
                raise r
        if not self._pause.is_set() and not self._all_finished():
            errs = [r for r in results if isinstance(r, BaseException)]
            raise errs[0] if errs else DownloadError("Download stopped before completion")

    async def _worker(self) -> None:
        while not self._pause.is_set():
            idx = self._next_segment()
            if idx is None:
                return
            self._active.add(idx)
            try:
                await self._fetch_segment(idx)
            finally:
                self._active.discard(idx)

    async def _fetch_segment(self, idx: int) -> None:
        st = self.state
        seg = st.segments[idx]
        failures = 0
        while not seg.finished and not self._pause.is_set():
            before = seg.done
            try:
                await self._stream_segment(seg)
                if seg.end < 0:  # unknown length: stream ended normally = done
                    seg.end = seg.start + seg.done - 1
                    st.total_size = seg.done
                    return
                if not seg.finished and not self._pause.is_set():
                    raise DownloadError("Connection closed early")
            except FileChangedError:
                raise
            except (httpx.TransportError, httpx.HTTPStatusError, DownloadError) as e:
                if isinstance(e, httpx.HTTPStatusError) and e.response.status_code in (401, 403, 404, 410):
                    raise DownloadError(f"HTTP {e.response.status_code} (link may have expired)") from e
                if seg.done > before:
                    failures = 0  # made progress; only count consecutive failures
                failures += 1
                if failures > self.max_retries:
                    raise DownloadError(f"Gave up after {self.max_retries} retries: {e}") from e
                if not st.accepts_ranges:
                    seg.done = 0  # can't resume mid-stream; restart
                delay = min(0.5 * 2 ** (failures - 1), 30)
                try:
                    await asyncio.wait_for(self._pause.wait(), delay)
                except asyncio.TimeoutError:
                    pass

    async def _stream_segment(self, seg: Segment) -> None:
        st = self.state
        headers = {}
        if st.accepts_ranges:
            headers["Range"] = f"bytes={seg.position}-{seg.end}"
            validator = st.etag if st.etag and not st.etag.startswith("W/") else st.last_modified
            if validator:
                headers["If-Range"] = validator
        async with self.client.stream("GET", self.url, headers=headers) as r:
            r.raise_for_status()
            if st.accepts_ranges:
                if r.status_code == 200:
                    raise FileChangedError("Server sent the whole file: it changed since download started")
                cr = r.headers.get("content-range", "")
                if not cr.startswith(f"bytes {seg.position}-"):
                    raise DownloadError(f"Unexpected Content-Range: {cr!r}")
            buf = bytearray()
            buf_start = seg.position
            async for chunk in r.aiter_bytes(64 * 1024):
                if self._pause.is_set():
                    break
                if seg.end >= 0:
                    remaining = seg.end - (buf_start + len(buf)) + 1
                    if remaining <= 0:
                        break  # segment was shortened by a dynamic split
                    chunk = chunk[:remaining]
                await self.limiter.acquire(len(chunk))
                if self.global_limiter:
                    await self.global_limiter.acquire(len(chunk))
                buf += chunk
                if len(buf) >= WRITE_BUFFER:
                    self._flush_buf(seg, buf_start, buf)
                    buf_start += len(buf)
                    buf = bytearray()
                if seg.end >= 0 and buf_start + len(buf) > seg.end:
                    break
            if buf:
                self._flush_buf(seg, buf_start, buf)

    def _flush_buf(self, seg: Segment, offset: int, buf: bytearray) -> None:
        self._write(offset, bytes(buf))
        seg.done = offset + len(buf) - seg.start
        self._dirty = True

    async def _reporter(self) -> None:
        last_t, last_b = time.monotonic(), self.state.downloaded
        last_save = last_t
        while True:
            await asyncio.sleep(0.5)
            now, b = time.monotonic(), self.state.downloaded
            inst = (b - last_b) / max(now - last_t, 1e-6)
            self._speed = inst if self._speed == 0 else 0.7 * self._speed + 0.3 * inst
            last_t, last_b = now, b
            if self._dirty and now - last_save >= SAVE_INTERVAL:
                self._save()
                last_save = now
            self._emit()

    def _emit(self) -> None:
        if self.on_progress:
            self.on_progress(Progress(self.state.downloaded, self.state.total_size,
                                      self._speed, len(self._active)))

    # --------------------------------------------------------------- finish
    async def _finish(self) -> None:
        st = self.state
        st.status = Status.VERIFYING
        self._save()
        self._close_file()
        size = st.part_path.stat().st_size
        if st.total_size > 0 and size != st.total_size:
            raise DownloadError(f"Size mismatch: expected {st.total_size}, got {size}")
        if st.total_size > 0 and st.downloaded != st.total_size:
            raise DownloadError("Not every byte was downloaded")
        if st.checksum:
            algo, _, expected = st.checksum.partition(":")
            actual = await asyncio.to_thread(file_hash, st.part_path, algo)
            if actual.lower() != expected.lower():
                raise DownloadError(f"Checksum mismatch ({algo}): expected {expected}, got {actual}")
        part, state_file = st.part_path, st.state_path
        final = Path(st.dest)
        if final.exists():
            final = unique_path(final)
            st.dest = str(final)
        for attempt in range(240):
            try:
                os.replace(part, final)
                break
            except PermissionError:
                # Windows: something (a preview player, antivirus) still has the file open. Wait for it.
                if attempt == 239:
                    raise
                await asyncio.sleep(0.5)
        st.status = Status.COMPLETED
        state_file.unlink(missing_ok=True)
        self._emit()


def file_hash(path: Path, algo: str = "sha256") -> str:
    h = hashlib.new(algo)
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


@dataclass
class RemoteInfo:
    url: str  # final URL after redirects
    filename: str
    size: int  # -1 if unknown
    resumable: bool
    content_type: str


async def probe_url(url: str, headers: dict[str, str] | None = None, timeout: float = 20.0) -> RemoteInfo:
    """Look up file name, size and resume support without downloading (for the Add dialog)."""
    async with httpx.AsyncClient(follow_redirects=True, timeout=timeout,
                                 headers={"User-Agent": USER_AGENT, **(headers or {})}) as c:
        async with c.stream("GET", url, headers={"Range": "bytes=0-0"}) as r:
            r.raise_for_status()
            size, resumable = -1, False
            if r.status_code == 206 and "content-range" in r.headers:
                resumable = True
                t = r.headers["content-range"].rsplit("/", 1)[-1]
                size = int(t) if t.isdigit() else -1
            elif "content-length" in r.headers:
                size = int(r.headers["content-length"])
            return RemoteInfo(str(r.url), filename_from_response(str(r.url), r.headers), size, resumable,
                              r.headers.get("content-type", ""))
