"""Convert downloaded media with the bundled ffmpeg: to MP3, smaller for WhatsApp, and more."""
from __future__ import annotations

import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from ..engine.naming import unique_path
from .video import _NO_WINDOW, VideoFixError, find_tool, probe


@dataclass(frozen=True)
class Preset:
    key: str
    label: str
    ext: str
    suffix: str  # added to the file name, e.g. "song (MP3).mp3"
    audio_only: bool = False
    description: str = ""


PRESETS: dict[str, Preset] = {p.key: p for p in (
    Preset("mp3", "MP3 audio", ".mp3", "MP3", True, "Audio only, 192 kbps, plays everywhere"),
    Preset("m4a", "M4A audio (AAC)", ".m4a", "M4A", True, "Audio only, smaller than MP3 at the same quality"),
    Preset("mp4", "MP4 (plays everywhere)", ".mp4", "MP4", False, "H.264 + AAC, works on phones, TVs and browsers"),
    Preset("whatsapp", "Small for WhatsApp", ".mp4", "WhatsApp", False, "Up to 720p and about 15 MB, ready to send"),
    Preset("smaller", "Smaller file", ".mp4", "small", False, "Same size on screen, roughly half the file size"),
    Preset("mkv", "MKV (no quality loss)", ".mkv", "MKV", False, "Same audio and video, MKV container"),
)}


class ConvertError(Exception):
    pass


def _duration(info: dict) -> float:
    try:
        return float(info["format"]["duration"])
    except (KeyError, ValueError, TypeError):
        return 0.0


def build_command(src: Path, out: Path, preset: Preset, info: dict) -> list[str]:
    ff = find_tool("ffmpeg")
    if not ff:
        raise ConvertError("ffmpeg not found")
    streams = info.get("streams", [])
    vcodec = next((s.get("codec_name") for s in streams if s.get("codec_type") == "video"), None)
    acodec = next((s.get("codec_name") for s in streams if s.get("codec_type") == "audio"), None)
    has_audio = acodec is not None
    if preset.audio_only and not has_audio:
        raise ConvertError("This file has no sound to convert")
    cmd = [ff, "-hide_banner", "-loglevel", "error", "-y", "-i", str(src), "-progress", "pipe:1", "-nostats"]
    k = preset.key
    if k == "mp3":
        cmd += ["-vn", "-map", "0:a:0", "-c:a", "libmp3lame", "-b:a", "192k", "-map_metadata", "0"]
    elif k == "m4a":
        cmd += ["-vn", "-map", "0:a:0"] + (["-c:a", "copy"] if acodec == "aac" else ["-c:a", "aac", "-b:a", "160k"])
    elif k == "mp4":
        v = ["-c:v", "copy"] if vcodec == "h264" else ["-c:v", "libx264", "-preset", "veryfast", "-crf", "21"]
        a = ["-c:a", "copy"] if acodec == "aac" else ["-c:a", "aac", "-b:a", "160k"]
        cmd += ["-map", "0:v:0"] + (["-map", "0:a:0"] if has_audio else []) + v + (a if has_audio else [])
        cmd += ["-pix_fmt", "yuv420p"] if vcodec != "h264" else []
        cmd += ["-movflags", "+faststart"]
    elif k == "whatsapp":
        dur = max(_duration(info), 1.0)
        audio_kbps = 96
        video_kbps = int(15 * 8 * 1024 / dur) - audio_kbps  # fit in ~15 MB
        vf = "scale=-2:'min(720,ih)'"
        cmd += ["-map", "0:v:0"] + (["-map", "0:a:0"] if has_audio else [])
        cmd += ["-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-profile:v", "main"]
        if video_kbps >= 300:
            cmd += ["-b:v", f"{video_kbps}k", "-maxrate", f"{int(video_kbps * 1.3)}k", "-bufsize", f"{video_kbps * 2}k"]
        else:
            cmd += ["-crf", "30"]  # long video: can't fit 15 MB, just make it as small as reasonable
        cmd += (["-c:a", "aac", "-b:a", f"{audio_kbps}k", "-ac", "2"] if has_audio else []) + ["-movflags", "+faststart"]
    elif k == "smaller":
        cmd += ["-map", "0:v:0"] + (["-map", "0:a:0"] if has_audio else [])
        cmd += ["-c:v", "libx264", "-preset", "medium", "-crf", "27", "-pix_fmt", "yuv420p"]
        cmd += (["-c:a", "aac", "-b:a", "128k"] if has_audio else []) + ["-movflags", "+faststart"]
    elif k == "mkv":
        cmd += ["-map", "0", "-c", "copy"]
    else:
        raise ConvertError(f"Unknown preset {k}")
    cmd.append(str(out))
    return cmd


def convert(path: str | Path, preset_key: str, on_progress: Callable[[float], None] | None = None,
            cancel: Callable[[], bool] | None = None) -> Path:
    """Convert a file and return the new file's path. The original is kept."""
    src = Path(path)
    preset = PRESETS[preset_key]
    try:
        info = probe(src)
    except VideoFixError as e:
        raise ConvertError(str(e)) from e
    out = unique_path(src.with_name(f"{src.stem} ({preset.suffix}){preset.ext}"))
    cmd = build_command(src, out, preset, info)
    total = _duration(info)
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            creationflags=_NO_WINDOW)
    try:
        for line in proc.stdout:
            if cancel and cancel():
                proc.kill()
                break
            if line.startswith("out_time_us=") and total and on_progress:
                try:
                    on_progress(min(100.0, int(line.split("=")[1]) / 1e6 / total * 100))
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
            raise ConvertError("Cancelled")
        raise ConvertError(f"Conversion failed: {err.strip()[:300]}")
    if on_progress:
        on_progress(100.0)
    return out


def available_for(path: str | Path) -> list[Preset]:
    ext = Path(path).suffix.lower()
    audio_exts = {".mp3", ".m4a", ".aac", ".flac", ".wav", ".ogg", ".opus", ".wma"}
    if ext in audio_exts:
        return [p for p in PRESETS.values() if p.audio_only and p.ext != ext]
    return [p for p in PRESETS.values() if not (p.key == "mkv" and ext == ".mkv")]


if __name__ == "__main__":  # python -m dlm.postprocess.convert FILE PRESET
    print(convert(sys.argv[1], sys.argv[2], lambda p: print(f"{p:.0f}%", end="\r")))
