"""Torrents and magnet links, via libtorrent. Same interface as the other downloaders:
``await run()``, ``pause()``, ``on_progress``, ``files``."""
from __future__ import annotations

import asyncio
import threading
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qs, unquote, urlparse

from ..engine.downloader import Progress
from ..engine.models import Status

try:
    import libtorrent as lt
except ImportError:  # pragma: no cover - optional dependency
    lt = None


class TorrentError(Exception):
    pass


def is_torrent(url: str) -> bool:
    u = url.strip().lower()
    return u.startswith("magnet:?") or u.split("?")[0].endswith(".torrent")


def magnet_name(uri: str) -> str:
    """The display name in a magnet link (dn=...), if any."""
    try:
        return unquote(parse_qs(urlparse(uri).query).get("dn", [""])[0])
    except ValueError:
        return ""


_session = None
_session_lock = threading.Lock()


def session():
    """One libtorrent session for the whole app (it handles many torrents)."""
    global _session
    with _session_lock:
        if _session is None:
            if lt is None:
                raise TorrentError("Torrent support isn't installed")
            _session = lt.session({
                "listen_interfaces": "0.0.0.0:6881,[::]:6881",
                "enable_dht": True, "enable_lsd": True, "enable_upnp": True, "enable_natpmp": True,
                "alert_mask": int(lt.alert.category_t.status_notification | lt.alert.category_t.storage_notification),
                "user_agent": "Barq/1.0 libtorrent/" + lt.__version__,
                "peer_fingerprint": lt.generate_fingerprint("BQ", 1, 0, 0, 0),
            })
        return _session


_events: dict[str, set] = {}  # infohash -> alert kinds seen ("saved", "removed")
_events_lock = threading.Lock()


def _pump_alerts() -> None:
    """Read libtorrent's alerts once for all downloads and remember the ones we wait for."""
    ses = session()
    with _events_lock:
        for a in ses.pop_alerts():
            kind = {"save_resume_data_alert": "saved", "save_resume_data_failed_alert": "saved",
                    "torrent_removed_alert": "removed"}.get(type(a).__name__)
            if not kind:
                continue
            try:
                ih = str(a.info_hashes.get_best()) if hasattr(a, "info_hashes") else str(a.handle.info_hashes().get_best())
            except Exception:  # noqa: BLE001
                continue
            _events.setdefault(ih, set()).add(kind)


async def _wait_event(ih: str, kind: str, timeout: float = 30) -> bool:
    for _ in range(int(timeout * 10)):
        _pump_alerts()
        with _events_lock:
            if kind in _events.get(ih, set()):
                _events[ih].discard(kind)
                return True
        await asyncio.sleep(0.1)
    return False


class TorrentDownloader:
    def __init__(self, source: str, dest_dir: str | Path, on_progress: Callable[[Progress], None] | None = None,
                 speed_limit: int | None = None, cache_dir: str | Path | None = None,
                 headers: dict | None = None, peers: list[tuple[str, int]] | None = None):
        if lt is None:
            raise TorrentError("Torrent support isn't installed")
        self.source = source.strip()
        self.dest_dir = Path(dest_dir)
        self.on_progress = on_progress
        self.speed_limit = speed_limit
        self.cache_dir = Path(cache_dir) if cache_dir else None  # keeps .torrent metadata for magnets
        self.headers = headers or {}
        self.peers = peers or []  # extra peers to try directly (besides trackers/DHT)
        self.status = Status.QUEUED
        self.files: list[Path] = []
        self.name = ""
        self.note = ""
        self.error: str | None = None
        self._pause = threading.Event()
        self._handle = None

    def pause(self) -> None:
        self._pause.set()

    def set_speed_limit(self, bps: int | None) -> None:
        self.speed_limit = bps
        if self._handle is not None:
            self._handle.set_download_limit(bps or -1)

    # ----------------------------------------------------------------- loading
    async def _params(self):
        src = self.source
        if src.lower().startswith("magnet:"):
            try:
                atp = lt.parse_magnet_uri(src)
            except RuntimeError as e:
                raise TorrentError(f"That magnet link isn't valid: {e}") from e
            cached = self._cached(str(atp.info_hashes.get_best()))
            if cached:  # file list already known from last time: no need to ask peers again
                atp.ti = lt.torrent_info(str(cached))
            return atp
        if src.lower().startswith(("http://", "https://")):
            import httpx
            async with httpx.AsyncClient(follow_redirects=True, timeout=30, headers=self.headers) as c:
                r = await c.get(src)
                if r.status_code >= 400:
                    raise TorrentError(f"Couldn't get the .torrent file (HTTP {r.status_code})")
                data = r.content
        else:
            p = Path(src[7:] if src.startswith("file://") else src)
            if not p.exists():
                raise TorrentError(f"File not found: {p}")
            data = p.read_bytes()
        try:
            ti = lt.torrent_info(lt.bdecode(data))
        except (RuntimeError, TypeError) as e:
            raise TorrentError("That isn't a valid .torrent file") from e
        atp = lt.add_torrent_params()
        atp.ti = ti
        return atp

    def _cached(self, infohash: str) -> Path | None:
        if not self.cache_dir:
            return None
        p = self.cache_dir / f"{infohash}.torrent"
        return p if p.exists() else None

    def _save_metadata(self, h) -> None:
        if not self.cache_dir:
            return
        try:
            ti = h.torrent_file()
            if ti is None:
                return
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            p = self.cache_dir / f"{h.info_hashes().get_best()}.torrent"
            if not p.exists():
                import warnings
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", DeprecationWarning)
                    p.write_bytes(lt.bencode(lt.create_torrent(ti).generate()))
        except Exception as e:  # noqa: BLE001 - only a cache
            import logging
            logging.getLogger(__name__).debug("couldn't cache torrent metadata: %s", e)

    # --------------------------------------------------------------------- run
    async def run(self) -> Status:
        self._pause.clear()
        self.status = Status.DOWNLOADING
        atp = await self._params()
        self.dest_dir.mkdir(parents=True, exist_ok=True)
        atp.save_path = str(self.dest_dir)
        ses = session()
        h = ses.add_torrent(atp)  # existing data is checked and kept, so this also resumes
        self._handle = h
        h.set_download_limit(self.speed_limit or -1)
        for peer in self.peers:
            h.connect_peer(peer)
        saved_meta = False
        try:
            while True:
                if self._pause.is_set():
                    self.status = Status.PAUSED
                    return self.status
                st = h.status()
                if st.errc.value() != 0:
                    raise TorrentError(st.errc.message())
                if st.has_metadata:
                    self.name = st.name
                    if not saved_meta:
                        self._save_metadata(h)
                        saved_meta = True
                if not st.has_metadata:
                    self.note = f"Getting file list from peers ({st.num_peers} connected)"
                elif st.state == lt.torrent_status.checking_files:
                    self.note = f"Checking what's already downloaded ({st.progress * 100:.0f}%)"
                elif st.num_peers == 0:
                    self.note = "Looking for peers…"
                else:
                    self.note = f"{st.num_peers} peers ({st.num_seeds} with the whole file)"
                if self.on_progress:
                    total = st.total_wanted if st.has_metadata else -1
                    self.on_progress(Progress(int(st.total_wanted_done), int(total),
                                              float(st.download_rate), int(st.num_peers)))
                if st.has_metadata and st.total_wanted > 0 and st.total_wanted_done >= st.total_wanted \
                        and st.state != lt.torrent_status.checking_files:
                    break
                await asyncio.sleep(0.5)
            ti = h.torrent_file()
            self.files = [self.dest_dir / ti.name()]  # the torrent's folder, or its one file
            self.status = Status.COMPLETED
            self.note = ""
            return self.status
        finally:
            ih = str(h.info_hashes().get_best())
            with _events_lock:
                _events.pop(ih, None)
            # Make sure every piece is written to the files before saying "done" (on Windows the
            # disk writes can trail behind), then stop sharing; the files stay.
            try:
                h.save_resume_data(lt.save_resume_flags_t.flush_disk_cache)
                await _wait_event(ih, "saved")
            except Exception:  # noqa: BLE001
                pass
            ses.remove_torrent(h)
            self._handle = None
            await _wait_event(ih, "removed")
