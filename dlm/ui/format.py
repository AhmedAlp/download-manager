"""Human-friendly sizes, speeds and times."""
from __future__ import annotations

import time


def size(n: float) -> str:
    if n is None or n < 0:
        return "Unknown"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{int(n)} B" if unit == "B" else f"{n:.1f} {unit}" if n < 100 else f"{n:.0f} {unit}"
        n /= 1024
    return ""


def speed(bps: float) -> str:
    return "" if not bps or bps <= 0 else f"{size(bps)}/s"


def duration(sec: float | None) -> str:
    if sec is None or sec < 0:
        return ""
    sec = int(sec)
    if sec < 60:
        return f"{sec}s"
    if sec < 3600:
        return f"{sec // 60}m {sec % 60:02d}s"
    if sec < 86400:
        return f"{sec // 3600}h {sec % 3600 // 60:02d}m"
    return f"{sec // 86400}d {sec % 86400 // 3600}h"


def when(ts: float) -> str:
    if not ts:
        return ""
    lt = time.localtime(ts)
    now = time.localtime()
    if lt.tm_yday == now.tm_yday and lt.tm_year == now.tm_year:
        return time.strftime("Today %H:%M", lt)
    return time.strftime("%d %b %Y %H:%M", lt)


def parse_speed(text: str) -> int:
    """'500K' -> 512000, '2M' -> 2097152, '' or '0' -> 0 (unlimited)."""
    t = text.strip().upper().replace("/S", "").replace("B", "").strip()
    if not t:
        return 0
    mult = {"K": 1024, "M": 1024**2, "G": 1024**3}
    try:
        if t[-1] in mult:
            return int(float(t[:-1]) * mult[t[-1]])
        return int(float(t))
    except ValueError:
        return 0
