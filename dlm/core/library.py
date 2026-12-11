"""Media library: every video and song you downloaded, and where you stopped watching each one.

The list is built from the download list, the download history and the Video/Music folders. Only the
playback positions are stored (``library.json`` in the app folder), so nothing has to be imported.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path

from .settings import CATEGORIES, app_dir

VIDEO_EXTS = CATEGORIES["Video"]
AUDIO_EXTS = CATEGORIES["Music"]
MEDIA_EXTS = VIDEO_EXTS | AUDIO_EXTS
FINISHED_MARGIN = 0.95  # past 95% (or the last 15 seconds) counts as watched to the end
MAX_SCAN = 4000


def _key(path: str | Path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def media_kind(path: str | Path) -> str:
    ext = Path(path).suffix.lower()
    return "video" if ext in VIDEO_EXTS else "audio" if ext in AUDIO_EXTS else ""


@dataclass
class MediaEntry:
    path: str
    title: str
    kind: str  # video | audio
    size: int
    added: float
    position: float = 0.0  # seconds
    duration: float = 0.0
    last_played: float = 0.0
    finished: bool = False

    @property
    def progress(self) -> float:
        """0..1 watched, for the little bar under each title."""
        if self.finished:
            return 1.0
        return min(1.0, self.position / self.duration) if self.duration > 0 else 0.0

    @property
    def started(self) -> bool:
        return self.position > 5 and not self.finished


class Library:
    def __init__(self, path: Path | None = None):
        self.path = path or app_dir() / "library.json"
        self.positions: dict[str, dict] = {}
        self.folders: list[str] = []  # extra folders to show besides downloads
        self._load()

    # ------------------------------------------------------------ persistence
    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        self.positions = data.get("positions", {}) if isinstance(data.get("positions"), dict) else {}
        self.folders = [f for f in data.get("folders", []) if isinstance(f, str)]

    def save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"positions": self.positions, "folders": self.folders}), encoding="utf-8")
        os.replace(tmp, self.path)

    # -------------------------------------------------------------- positions
    def position(self, path: str | Path) -> float:
        """Where to start playing: the saved spot, or 0 if never played or watched to the end."""
        p = self.positions.get(_key(path))
        if not p or p.get("finished"):
            return 0.0
        return float(p.get("pos", 0.0))

    def remember(self, path: str | Path, position: float, duration: float, save: bool = True) -> None:
        if duration <= 0 and position <= 0:
            return
        finished = duration > 0 and (position >= duration * FINISHED_MARGIN or (duration > 300 and position >= duration - 15))
        self.positions[_key(path)] = {"pos": round(0.0 if finished else max(0.0, position), 2),
                                      "dur": round(max(0.0, duration), 2), "at": time.time(),
                                      "finished": finished}
        if save:
            self.save()

    def forget(self, path: str | Path) -> None:
        if self.positions.pop(_key(path), None) is not None:
            self.save()

    def add_folder(self, folder: str) -> None:
        if folder and folder not in self.folders:
            self.folders.append(folder)
            self.save()

    def remove_folder(self, folder: str) -> None:
        if folder in self.folders:
            self.folders.remove(folder)
            self.save()

    # ----------------------------------------------------------------- listing
    def entries(self, manager=None, scan_dirs: list[str] | None = None) -> list[MediaEntry]:
        """Every video and song that still exists, newest first."""
        found: dict[str, tuple[str, float, str]] = {}  # key -> (path, added, title)

        def add(path: str, added: float = 0.0, title: str = ""):
            if not path or not media_kind(path):
                return
            k = _key(path)
            if k in found:
                return
            found[k] = (path, added, title)

        if manager is not None:
            for it in list(manager.items.values()):
                if it.status == "completed" and it.dest:
                    add(it.dest, it.completed_at)
            hist = getattr(manager, "history", None)
            for e in reversed(hist.entries if hist else []):
                add(e.dest, e.completed_at)
        dirs = list(scan_dirs or []) + self.folders
        budget = MAX_SCAN
        for d in dirs:
            if budget <= 0 or not d or not os.path.isdir(d):
                continue
            for root, subdirs, files in os.walk(d):
                subdirs[:] = [s for s in subdirs if not s.startswith(".")]
                if root[len(d):].count(os.sep) >= 3:
                    subdirs[:] = []
                for f in files:
                    if Path(f).suffix.lower() in MEDIA_EXTS and not f.endswith((".part", ".remux.mp4")):
                        add(os.path.join(root, f))
                        budget -= 1
                if budget <= 0:
                    break

        out = []
        for k, (path, added, title) in found.items():
            try:
                st = os.stat(path)
            except OSError:
                continue  # moved or deleted
            p = self.positions.get(k, {})
            out.append(MediaEntry(path=path, title=title or Path(path).stem, kind=media_kind(path),
                                  size=st.st_size, added=added or st.st_mtime,
                                  position=float(p.get("pos", 0.0)), duration=float(p.get("dur", 0.0)),
                                  last_played=float(p.get("at", 0.0)), finished=bool(p.get("finished"))))
        out.sort(key=lambda e: -e.added)
        return out

    @staticmethod
    def continue_watching(entries: list[MediaEntry], limit: int = 12) -> list[MediaEntry]:
        return sorted((e for e in entries if e.started), key=lambda e: -e.last_played)[:limit]
