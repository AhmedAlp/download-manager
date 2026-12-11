"""Download queues. Each queue has its own "how many at once", speed limit and time window,
e.g. a "Night" queue that only downloads from 02:00 to 08:00 at full speed."""
from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime

MAIN = "main"


@dataclass
class Queue:
    name: str
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    max_active: int = 0  # 0 = no limit of its own (the app-wide limit still applies)
    speed_limit: int = 0  # bytes/sec for the whole queue, 0 = unlimited
    schedule_enabled: bool = False  # only download inside the time window
    start: str = "02:00"
    stop: str = "08:00"
    days: list[int] = field(default_factory=lambda: list(range(7)))  # 0 = Monday

    def is_open(self, now: datetime | None = None) -> bool:
        """May this queue download right now?"""
        if not self.schedule_enabled:
            return True
        now = now or datetime.now()
        t = now.strftime("%H:%M")
        if self.start == self.stop:
            return now.weekday() in self.days
        if self.start < self.stop:  # e.g. 09:00-17:00, same day
            return now.weekday() in self.days and self.start <= t < self.stop
        # Overnight window, e.g. 23:00-07:00: the morning part belongs to the previous day's window.
        if t >= self.start:
            return now.weekday() in self.days
        if t < self.stop:
            return (now.weekday() - 1) % 7 in self.days
        return False

    def to_json(self) -> dict:
        return asdict(self)

    @classmethod
    def from_json(cls, d: dict) -> "Queue":
        known = set(cls.__dataclass_fields__)
        return cls(**{k: v for k, v in d.items() if k in known})


def main_queue(settings) -> Queue:
    """The default queue lives in the main settings (Scheduler tab, app-wide limits)."""
    return Queue("Main queue", MAIN, 0, 0, settings.schedule_enabled, settings.schedule_start,
                 settings.schedule_stop, list(settings.schedule_days))


def all_queues(settings) -> list[Queue]:
    return [main_queue(settings), *(Queue.from_json(d) for d in settings.queues)]
