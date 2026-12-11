"""Human-friendly sizes, speeds and times."""
from __future__ import annotations

import time


def _tr(text: str, **kw) -> str:
    from .i18n import tr
    return tr(text, **kw)


def _ltr(text: str) -> str:
    """Keep "40.0 MB" in one piece inside Arabic (right-to-left) text."""
    from .i18n import is_rtl
    return f"\u2066{text}\u2069" if text and is_rtl() else text


def _size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{int(n)} B" if unit == "B" else f"{n:.1f} {unit}" if n < 100 else f"{n:.0f} {unit}"
        n /= 1024
    return ""


def size(n: float) -> str:
    if n is None or n < 0:
        return _tr("Unknown")
    return _ltr(_size(n))


def speed(bps: float) -> str:
    return "" if not bps or bps <= 0 else _ltr(f"{_size(bps)}/s")


def duration(sec: float | None) -> str:
    if sec is None or sec < 0:
        return ""
    sec = int(sec)
    if sec < 60:
        return _tr("{s}s", s=sec)
    if sec < 3600:
        return _tr("{m}m {s}s", m=sec // 60, s=f"{sec % 60:02d}")
    if sec < 86400:
        return _tr("{h}h {m}m", h=sec // 3600, m=f"{sec % 3600 // 60:02d}")
    return _tr("{d}d {h}h", d=sec // 86400, h=sec % 86400 // 3600)


def when(ts: float) -> str:
    if not ts:
        return ""
    lt = time.localtime(ts)
    now = time.localtime()
    if lt.tm_yday == now.tm_yday and lt.tm_year == now.tm_year:
        return _tr("Today {time}", time=time.strftime("%H:%M", lt))
    from .i18n import language
    return time.strftime("%d %b %Y %H:%M" if language() == "en" else "%d.%m.%Y %H:%M", lt)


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
