"""Shut down or sleep on a timer: after a while, or at a set date and time.

The "when all downloads finish" choice is ``Settings.when_queue_done``; the timer lives in
``Settings.power_timer_action`` / ``power_timer_at`` (a Unix time), so it survives a restart of Barq
(an auto-update, for example). A timer whose time passed while Barq was closed is dropped, never run
late, so the PC can't switch off right after it starts.
"""
from __future__ import annotations

import time
from datetime import datetime

ACTIONS = ("shutdown", "sleep", "restart")
LATE_GRACE = 120  # seconds: a timer found this far past its time on start is dropped


def due_after(hours: int, minutes: int, now: float | None = None) -> float:
    """The Unix time ``hours``:``minutes`` from now."""
    return (time.time() if now is None else now) + max(0, int(hours)) * 3600 + max(0, int(minutes)) * 60


def due_at(when: datetime) -> float:
    return when.timestamp()


def seconds_left(at: float, now: float | None = None) -> int:
    return max(0, int(round(at - (time.time() if now is None else now))))


def fmt_left(seconds: int) -> str:
    """1:05:09 / 4:30 — hours only when needed."""
    seconds = max(0, int(seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def is_stale(at: float, now: float | None = None) -> bool:
    """True when a saved timer is too far in the past to run (Barq was closed at that time)."""
    return bool(at) and (time.time() if now is None else now) - at > LATE_GRACE
