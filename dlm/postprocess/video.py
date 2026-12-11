"""Make downloaded videos seek instantly in any media player.

Why videos freeze when you skip forward:

* **MP4/MOV/M4V** keep their seek index in a box called ``moov``. Many servers
  (and many recorders) put it at the *end* of the file, or split the file into
  fragments (``moof``) with no overall index. Players then have to scan the
  whole file to find where "+10 seconds" is, which looks like endless loading.
* **MKV/WebM** files streamed from the web often have no ``Cues`` (seek index)
  at all, so the player has to guess and re-read.
* **TS/FLV** stream formats have no index by design.

The fix is a *remux*: ffmpeg copies the audio and video streams untouched (no
re-encoding, no quality loss, takes seconds) into a clean file with a proper
index at the front. The result is checked against the original before it
replaces it, so the fix can never make a file worse.
"""
from __future__ import annotations

import json
import os
import shutil
import struct
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

MP4_EXTS = {".mp4", ".m4v", ".mov", ".m4a", ".3gp"}
MKV_EXTS = {".mkv", ".webm"}
STREAM_EXTS = {".ts", ".m2ts", ".mts", ".flv"}
VIDEO_EXTS = MP4_EXTS | MKV_EXTS | STREAM_EXTS | {".avi", ".wmv"}

_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0  # don't flash a console on Windows


class VideoFixError(Exception):
    pass


@dataclass
class FixResult:
    path: Path
    changed: bool
    reason: str


def find_tool(name: str) -> str | None:
    """Look next to the app first (bundled ffmpeg), then on PATH."""
    exe = name + (".exe" if sys.platform == "win32" else "")
    bases = [Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))]
    if getattr(sys, "frozen", False):
        bases.insert(0, Path(sys.executable).parent)  # installed app: <install dir>\ffmpeg\ffmpeg.exe
    for cand in [b / "ffmpeg" / exe for b in bases] + [b / exe for b in bases]:
        if cand.exists():
            return str(cand)
    return shutil.which(name)


def is_video(path: str | Path) -> bool:
    return Path(path).suffix.lower() in VIDEO_EXTS


# --------------------------------------------------------------- MP4 inspection
def mp4_top_level_boxes(path: str | Path) -> list[str]:
    """Return the top-level box types in order, e.g. ['ftyp', 'mdat', 'moov']."""
    boxes = []
    size_total = os.path.getsize(path)
    with open(path, "rb") as f:
        pos = 0
        while pos + 8 <= size_total and len(boxes) < 10000:
            f.seek(pos)
            hdr = f.read(8)
            size, typ = struct.unpack(">I4s", hdr)
            header_len = 8
            if size == 1:
                size = struct.unpack(">Q", f.read(8))[0]
                header_len = 16
            elif size == 0:
                size = size_total - pos
            boxes.append(typ.decode("latin-1"))
            if size < header_len:
                boxes.append("!corrupt")
                break
            pos += size
        if pos > size_total:
            boxes.append("!truncated")
    return boxes


def diagnose(path: str | Path) -> str | None:
    """Return why the file seeks badly, or None if it is already fine."""
    p = Path(path)
    ext = p.suffix.lower()
    if ext in MP4_EXTS:
        boxes = mp4_top_level_boxes(p)
        if "!truncated" in boxes or "!corrupt" in boxes:
            return "file is incomplete or damaged"
        if "moov" not in boxes:
            return "seek index (moov) is missing"
        if "moof" in boxes:
            return "file is fragmented, with no single seek index"
        if "mdat" in boxes and boxes.index("moov") > boxes.index("mdat"):
            return "seek index (moov) is at the end of the file"
        return None
    if ext in MKV_EXTS:
        return None if _mkv_has_cues(p) else "seek index (Cues) is missing"
    if ext in STREAM_EXTS:
        return f"{ext[1:].upper()} streams have no seek index"
    return None


def _mkv_has_cues(path: Path) -> bool:
    """Cues element id 0x1C53BB6B. It's referenced in the SeekHead near the start
    and the element itself is usually at the end, so look in both places."""
    marker = b"\x1c\x53\xbb\x6b"
    size = path.stat().st_size
    with open(path, "rb") as f:
        head = f.read(min(size, 256 * 1024))
        f.seek(max(0, size - 4 * 1024 * 1024))
        tail = f.read()
    # The SeekHead entry for Cues is SeekID(0x53AB) + len(0x84) + Cues id.
    return b"\x53\xab\x84" + marker in head or marker in tail


# --------------------------------------------------------------------- probing
def probe(path: str | Path) -> dict:
    ffprobe = find_tool("ffprobe")
    if not ffprobe:
        raise VideoFixError("ffprobe not found")
    r = subprocess.run(
        [ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
        capture_output=True, text=True, creationflags=_NO_WINDOW, timeout=120,
    )
    if r.returncode != 0:
        raise VideoFixError(f"ffprobe could not read the file: {r.stderr.strip()[:300]}")
    return json.loads(r.stdout)


def _duration(info: dict) -> float:
    try:
        return float(info["format"]["duration"])
    except (KeyError, ValueError):
        return max((float(s.get("duration", 0) or 0) for s in info.get("streams", [])), default=0.0)


# ------------------------------------------------------------------------- fix
def fix_video(path: str | Path, convert_streams_to_mp4: bool = True, force: bool = False) -> FixResult:
    """Remux the file in place if (and only if) it would seek badly."""
    src = Path(path)
    reason = diagnose(src) if not force else "forced"
    if reason is None:
        return FixResult(src, False, "already seeks correctly")
    if reason == "file is incomplete or damaged":
        raise VideoFixError("The file is incomplete or damaged; download it again")

    ffmpeg = find_tool("ffmpeg")
    if not ffmpeg:
        raise VideoFixError("ffmpeg not found")

    ext = src.suffix.lower()
    out_ext = ".mp4" if (ext in STREAM_EXTS and convert_streams_to_mp4) else ext
    if ext in {".m4a"}:
        out_ext = ".m4a"
    tmp = src.with_name(src.stem + ".remux" + out_ext)

    before = probe(src)
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
           "-fflags", "+genpts", "-i", str(src), "-map", "0", "-c", "copy",
           "-ignore_unknown", "-map_metadata", "0"]
    if out_ext in MP4_EXTS:
        cmd += ["-movflags", "+faststart"]
        # Subtitle/data tracks that MP4 can't hold would make ffmpeg fail; drop them.
        cmd += ["-map", "-0:d?"]
        if ext not in MP4_EXTS:
            cmd += ["-map", "-0:s?"]
        if any(s.get("codec_name") == "aac" for s in before.get("streams", [])) and ext in STREAM_EXTS:
            cmd += ["-bsf:a", "aac_adtstoasc"]
    elif out_ext in MKV_EXTS:
        cmd += ["-reserve_index_space", "512k"]  # put Cues near the start
    cmd.append(str(tmp))

    r = subprocess.run(cmd, capture_output=True, text=True, creationflags=_NO_WINDOW)
    if r.returncode != 0 or not tmp.exists():
        tmp.unlink(missing_ok=True)
        raise VideoFixError(f"ffmpeg failed: {r.stderr.strip()[:500]}")

    # Safety check: same streams, same length (within 1s), and it now seeks well.
    after = probe(tmp)
    n_before = sum(1 for s in before["streams"] if s.get("codec_type") in ("video", "audio"))
    n_after = sum(1 for s in after["streams"] if s.get("codec_type") in ("video", "audio"))
    d_before, d_after = _duration(before), _duration(after)
    if n_after < n_before or (d_before and abs(d_before - d_after) > max(1.0, d_before * 0.01)):
        tmp.unlink(missing_ok=True)
        raise VideoFixError(
            f"Fixed copy didn't match the original (streams {n_before}->{n_after}, "
            f"duration {d_before:.1f}s->{d_after:.1f}s); original kept"
        )
    if diagnose(tmp) is not None:
        tmp.unlink(missing_ok=True)
        raise VideoFixError("Fixed copy still has no proper seek index; original kept")

    final = src if out_ext == ext else src.with_suffix(out_ext)
    if final != src and final.exists():
        from ..engine.naming import unique_path
        final = unique_path(final)
    shutil.copystat(src, tmp)
    os.replace(tmp, final)
    if final != src:
        src.unlink()
    return FixResult(final, True, reason)
