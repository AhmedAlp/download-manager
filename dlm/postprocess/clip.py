"""Clip cutter: save part of a video or song as its own file, or turn it into a GIF.

Two ways to cut a video:

* **Fast** copies the streams untouched (no quality loss, takes a second). Video can only start on a
  keyframe, so the clip may begin up to a couple of seconds before the chosen time.
* **Exact** re-encodes the clip (H.264 + AAC), so it starts and ends on the exact frame.

Audio files are always cut exactly (audio frames are tiny). The original file is never changed.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Callable

from ..engine.naming import unique_path
from .video import _NO_WINDOW, MP4_EXTS, VideoFixError, _duration, find_tool, probe

AUDIO_EXTS = {".mp3", ".m4a", ".aac", ".flac", ".wav", ".ogg", ".opus", ".wma"}


class ClipError(Exception):
    pass


def parse_time(text: str | float | int) -> float:
    """'75', '1:15', '1:02:03.5', '1m15s' -> seconds. Raises ValueError on nonsense."""
    if isinstance(text, (int, float)):
        if text < 0:
            raise ValueError("negative time")
        return float(text)
    t = str(text).strip().replace(",", ".")
    if not t:
        raise ValueError("empty time")
    m = re.fullmatch(r"(?:(\d+(?:\.\d+)?)h)?\s*(?:(\d+(?:\.\d+)?)m)?\s*(?:(\d+(?:\.\d+)?)s?)?", t)
    if m and any(m.groups()) and not re.fullmatch(r"\d+(?:\.\d+)?", t):
        h, mi, s = (float(x or 0) for x in m.groups())
        return h * 3600 + mi * 60 + s
    parts = t.split(":")
    if len(parts) > 3 or not all(re.fullmatch(r"\d+(?:\.\d+)?", p) for p in parts):
        raise ValueError(f"not a time: {text!r}")
    total = 0.0
    for p in parts:
        total = total * 60 + float(p)
    return total


def fmt_time(sec: float, decimals: bool = True) -> str:
    """Seconds -> '1:02:03.5' / '2:03.25' (no hours when not needed)."""
    sec = max(0.0, float(sec))
    whole = int(sec)
    frac = sec - whole
    h, m, s = whole // 3600, whole // 60 % 60, whole % 60
    out = f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"
    if decimals and frac >= 0.005:
        out += f"{frac:.2f}"[1:].rstrip("0")
    return out


def _stamp(sec: float) -> str:
    """File-name friendly time (Windows forbids ':'), e.g. 1m05s, 1h02m03s, 12.5s."""
    whole = int(sec)
    h, m, s = whole // 3600, whole // 60 % 60, sec - whole // 60 * 60
    s_txt = f"{s:04.1f}".rstrip("0").rstrip(".") if s != int(s) else f"{int(s):02d}"
    if h:
        return f"{h}h{m:02d}m{s_txt}s"
    if m:
        return f"{m}m{s_txt}s"
    return f"{s_txt.lstrip('0') or '0'}s"


def clip_path(src: str | Path, start: float, end: float, ext: str | None = None) -> Path:
    src = Path(src)
    return unique_path(src.with_name(f"{src.stem} (clip {_stamp(start)}-{_stamp(end)}){ext or src.suffix}"))


def _check_range(start: float, end: float, total: float) -> tuple[float, float]:
    if total and start >= total:
        raise ClipError("The start is after the end of the file")
    if end <= 0 or (total and end > total):
        end = total or end
    if end <= start:
        raise ClipError("The end must be after the start")
    return start, end


def _run(cmd: list[str], out: Path, length: float, on_progress: Callable[[float], None] | None,
         cancel: Callable[[], bool] | None) -> Path:
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            creationflags=_NO_WINDOW)
    try:
        for line in proc.stdout:
            if cancel and cancel():
                proc.kill()
                break
            if line.startswith("out_time_us=") and length and on_progress:
                try:
                    on_progress(min(100.0, int(line.split("=")[1]) / 1e6 / length * 100))
                except ValueError:
                    pass
        err = proc.stderr.read()
        proc.wait()
    finally:
        if proc.poll() is None:
            proc.kill()
    if proc.returncode != 0 or not out.exists() or out.stat().st_size == 0:
        out.unlink(missing_ok=True)
        if cancel and cancel():
            raise ClipError("Cancelled")
        raise ClipError(f"ffmpeg failed: {err.strip()[-300:]}")
    if on_progress:
        on_progress(100.0)
    return out


def _info(src: Path) -> dict:
    if not src.exists():
        raise ClipError("The file is gone")
    try:
        return probe(src)
    except VideoFixError as e:
        raise ClipError(str(e)) from e


def _ffmpeg() -> str:
    ff = find_tool("ffmpeg")
    if not ff:
        raise ClipError("ffmpeg not found")
    return ff


def cut(path: str | Path, start: float, end: float, exact: bool = False, out: str | Path | None = None,
        on_progress: Callable[[float], None] | None = None, cancel: Callable[[], bool] | None = None) -> Path:
    """Save [start, end] seconds of a video or audio file as a new file next to it."""
    src = Path(path)
    info = _info(src)
    start, end = _check_range(float(start), float(end), _duration(info))
    streams = info.get("streams", [])
    has_video = any(s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic")
                    for s in streams)
    ext = src.suffix.lower()
    if has_video and exact and ext not in MP4_EXTS | {".mkv"}:
        ext = ".mp4"  # re-encoded clips are H.264, which WebM can't hold
    dest = Path(out) if out else clip_path(src, start, end, ext)
    length = end - start
    cmd = [_ffmpeg(), "-hide_banner", "-loglevel", "error", "-nostats", "-progress", "pipe:1", "-y"]
    if has_video and not exact:
        # Fast: jump to the keyframe before the start and copy everything untouched.
        cmd += ["-ss", f"{start:.3f}", "-i", str(src), "-t", f"{length:.3f}", "-map", "0", "-c", "copy",
                "-avoid_negative_ts", "make_zero", "-ignore_unknown"]
        if ext in MP4_EXTS:
            cmd += ["-map", "-0:d?", "-map", "-0:s?"]
    elif has_video:
        cmd += ["-ss", f"{start:.3f}", "-i", str(src), "-t", f"{length:.3f}", "-map", "0:v:0", "-map", "0:a?",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "192k"]
    else:
        # Audio: re-encode with the container's usual codec, so the cut is exact.
        cmd += ["-ss", f"{start:.3f}", "-i", str(src), "-t", f"{length:.3f}", "-map", "0:a:0", "-vn"]
        if ext == ".mp3":
            cmd += ["-c:a", "libmp3lame", "-q:a", "2"]
        elif ext in (".m4a", ".aac"):
            cmd += ["-c:a", "aac", "-b:a", "192k"]
    if dest.suffix.lower() in MP4_EXTS:
        cmd += ["-movflags", "+faststart"]
    cmd += ["-map_metadata", "0", str(dest)]
    return _run(cmd, dest, length, on_progress, cancel)


def make_gif(path: str | Path, start: float, end: float, width: int = 480, fps: int = 12,
             out: str | Path | None = None, on_progress: Callable[[float], None] | None = None,
             cancel: Callable[[], bool] | None = None) -> Path:
    """Turn [start, end] of a video into an animated GIF with a palette made for the clip (good colours,
    small file)."""
    src = Path(path)
    info = _info(src)
    if not any(s.get("codec_type") == "video" for s in info.get("streams", [])):
        raise ClipError("Only videos can be made into a GIF")
    start, end = _check_range(float(start), float(end), _duration(info))
    if end - start > 120:
        raise ClipError("A GIF can be at most 2 minutes long")
    dest = Path(out) if out else clip_path(src, start, end, ".gif")
    width = max(64, min(int(width), 1920))
    fps = max(1, min(int(fps), 50))
    graph = (f"fps={fps},scale={width}:-2:flags=lanczos,split[a][b];"
             "[a]palettegen=stats_mode=diff[p];[b][p]paletteuse=dither=bayer:bayer_scale=5:diff_mode=rectangle")
    cmd = [_ffmpeg(), "-hide_banner", "-loglevel", "error", "-nostats", "-progress", "pipe:1", "-y",
           "-ss", f"{start:.3f}", "-t", f"{end - start:.3f}", "-i", str(src),
           "-filter_complex", graph, "-loop", "0", str(dest)]
    return _run(cmd, dest, end - start, on_progress, cancel)


def media_duration(path: str | Path) -> float:
    try:
        return _duration(probe(path))
    except VideoFixError:
        return 0.0
