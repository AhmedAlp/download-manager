"""Download history (kept even after an item is removed from the list) and duplicate detection."""
from __future__ import annotations

import json
import os
import re
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse

from .settings import app_dir

_YT = re.compile(r"(?:youtube\.com/(?:watch\?.*?v=|shorts/|embed/|live/)|youtu\.be/)([\w-]{11})")
_TRACKING = re.compile(r"^(utm_|fbclid$|gclid$|igshid$|si$|feature$|ref$|ref_src$|t$|pp$)")


def normalize_url(url: str) -> str:
    """Same video/file, same key: drops tracking parameters, fragments and letter case of the host."""
    m = _YT.search(url)
    if m:
        return f"youtube:{m.group(1)}"
    try:
        u = urlparse(url.strip())
    except ValueError:
        return url.strip()
    q = [(k, v) for k, v in parse_qsl(u.query, keep_blank_values=True) if not _TRACKING.match(k)]
    return f"{u.scheme.lower()}://{u.netloc.lower()}{u.path.rstrip('/')}" + (f"?{urlencode(sorted(q))}" if q else "")


@dataclass
class HistoryEntry:
    url: str
    filename: str
    dest: str
    size: int
    completed_at: float
    key: str = ""

    @property
    def exists(self) -> bool:
        return bool(self.dest) and Path(self.dest).exists()


class History:
    def __init__(self, path: Path | None = None):
        self.path = path or app_dir() / "history.jsonl"
        self._lock = threading.Lock()
        self.entries: list[HistoryEntry] = []
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        known = set(HistoryEntry.__dataclass_fields__)
        for line in self.path.read_text(encoding="utf-8").splitlines():
            try:
                d = json.loads(line)
                self.entries.append(HistoryEntry(**{k: v for k, v in d.items() if k in known}))
            except (ValueError, TypeError):
                continue

    def add(self, url: str, filename: str, dest: str, size: int, completed_at: float | None = None) -> None:
        e = HistoryEntry(url, filename, dest, size, completed_at or time.time(), normalize_url(url))
        with self._lock:
            self.entries.append(e)
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps(asdict(e)) + "\n")

    def find(self, url: str) -> HistoryEntry | None:
        key = normalize_url(url)
        for e in reversed(self.entries):
            if (e.key or normalize_url(e.url)) == key:
                return e
        return None

    def search(self, text: str = "") -> list[HistoryEntry]:
        t = text.lower()
        out = [e for e in reversed(self.entries) if not t or t in e.filename.lower() or t in e.url.lower()]
        return out

    def clear(self) -> None:
        with self._lock:
            self.entries = []
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text("", encoding="utf-8")
            os.replace(tmp, self.path)
