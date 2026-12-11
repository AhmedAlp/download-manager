"""Data models for downloads and their persisted state."""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path


class Status(str, Enum):
    QUEUED = "queued"
    PROBING = "probing"
    DOWNLOADING = "downloading"
    PAUSED = "paused"
    VERIFYING = "verifying"
    COMPLETED = "completed"
    FAILED = "failed"


@dataclass
class Segment:
    """A byte range [start, end] (inclusive) and how much of it is done."""

    start: int
    end: int  # inclusive; -1 means unknown length (single stream)
    done: int = 0

    @property
    def length(self) -> int:
        return -1 if self.end < 0 else self.end - self.start + 1

    @property
    def position(self) -> int:
        return self.start + self.done

    @property
    def finished(self) -> bool:
        return self.end >= 0 and self.done >= self.length


@dataclass
class DownloadState:
    """Everything needed to resume a download after pause, crash or reboot."""

    url: str
    dest: str
    total_size: int = -1
    accepts_ranges: bool = False
    etag: str | None = None
    last_modified: str | None = None
    segments: list[Segment] = field(default_factory=list)
    status: Status = Status.QUEUED
    error: str | None = None
    checksum: str | None = None  # "sha256:abcd..." expected by the user, optional

    @property
    def part_path(self) -> Path:
        return Path(self.dest + ".part")

    @property
    def state_path(self) -> Path:
        return Path(self.dest + ".dlm.json")

    @property
    def downloaded(self) -> int:
        return sum(s.done for s in self.segments)

    def save(self) -> None:
        data = asdict(self)
        data["status"] = self.status.value
        tmp = str(self.state_path) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.state_path)  # atomic: state file is never half-written

    @classmethod
    def load(cls, path: str | Path) -> "DownloadState":
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        data["segments"] = [Segment(**s) for s in data.get("segments", [])]
        data["status"] = Status(data.get("status", "queued"))
        return cls(**data)
