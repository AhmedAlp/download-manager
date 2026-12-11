"""Command line interface: ``python -m dlm get URL`` / ``python -m dlm resume FILE.dlm.json``."""
from __future__ import annotations

import argparse
import asyncio
import signal
import sys
from pathlib import Path

from .engine import Downloader, DownloadError, Progress, Status
from .postprocess import VideoFixError, diagnose, fix_video, is_video


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024
    return str(n)


def parse_speed(s: str | None) -> int | None:
    if not s:
        return None
    s = s.strip().upper().rstrip("/S")
    mult = {"K": 1024, "M": 1024**2, "G": 1024**3}
    if s and s[-1] == "B":
        s = s[:-1]
    if s and s[-1] in mult:
        return int(float(s[:-1]) * mult[s[-1]])
    return int(s)


def _printer(p: Progress) -> None:
    total = human(p.total) if p.total > 0 else "?"
    eta = f"{int(p.eta)}s" if p.eta is not None else "--"
    sys.stdout.write(
        f"\r{p.percent:5.1f}%  {human(p.downloaded)} / {total}  "
        f"{human(p.speed)}/s  {p.connections} conn  ETA {eta}    "
    )
    sys.stdout.flush()


async def _run(d: Downloader, fix: bool = True) -> int:
    loop = asyncio.get_running_loop()
    try:
        loop.add_signal_handler(signal.SIGINT, d.pause)
    except (NotImplementedError, RuntimeError):  # Windows
        signal.signal(signal.SIGINT, lambda *_: loop.call_soon_threadsafe(d.pause))
    try:
        st = await d.run()
    except DownloadError as e:
        print(f"\nFailed: {e}")
        return 1
    print()
    if st.status == Status.PAUSED:
        print(f"Paused. Resume with:  python -m dlm resume \"{st.state_path}\"")
        return 2
    print(f"Saved to {st.dest}")
    if fix and is_video(st.dest):
        _fix(st.dest)
    return 0


def _fix(path: str) -> int:
    try:
        r = fix_video(path)
    except VideoFixError as e:
        print(f"Video check: {e}")
        return 1
    if r.changed:
        print(f"Video fixed so skipping forward is instant ({r.reason}): {r.path}")
    else:
        print("Video check: OK, it already seeks correctly")
    return 0


async def _run_site(url: str, a) -> int:
    from .sites import SiteDownloader, SiteError
    d = SiteDownloader(url, a.output_dir, max_height=a.quality, audio_only=a.audio_only,
                       sub_langs=[x.strip() for x in a.subs.split(',') if x.strip()] if a.subs else None, playlist=a.playlist, connections=a.connections,
                       speed_limit=parse_speed(a.limit), on_progress=_printer,
                       cookies_from_browser=a.cookies_from)
    loop = asyncio.get_running_loop()
    try:
        loop.add_signal_handler(signal.SIGINT, d.pause)
    except (NotImplementedError, RuntimeError):
        signal.signal(signal.SIGINT, lambda *_: d.pause())
    try:
        status = await d.run()
    except SiteError as e:
        print(f"\nFailed: {e}")
        return 1
    print()
    if status == Status.PAUSED:
        print("Paused. Run the same command again to resume.")
        return 2
    for f in d.files:
        print(f"Saved to {f}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="dlm", description="Fast, resumable download manager")
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("get", help="download a URL")
    g.add_argument("url")
    g.add_argument("-o", "--output-dir", default=".")
    g.add_argument("-n", "--name", help="file name to save as")
    r = sub.add_parser("resume", help="resume a paused download from its .dlm.json file")
    r.add_argument("state_file")
    for p in (g, r):
        p.add_argument("-c", "--connections", type=int, default=8)
        p.add_argument("-l", "--limit", help="speed limit, e.g. 500K or 2M (per second)")
    g.add_argument("--checksum", help="verify, e.g. sha256:abc123...")
    g.add_argument("--no-fix", action="store_true", help="don't fix video seeking after download")
    g.add_argument("-q", "--quality", type=int, help="video sites: max height, e.g. 1080")
    g.add_argument("-a", "--audio-only", action="store_true", help="video sites: save audio as mp3")
    g.add_argument("--subs", default="", metavar="LANGS", help="video sites: subtitle languages, e.g. en,ar")
    g.add_argument("--playlist", action="store_true", help="video sites: download the whole playlist")
    g.add_argument("--cookies-from", help="video sites: use login cookies from chrome/firefox/brave/edge")
    g.add_argument("--direct", action="store_true", help="never use video-site mode")
    f = sub.add_parser("fix", help="fix a video so skipping forward/back is instant")
    f.add_argument("files", nargs="+")
    f.add_argument("--check", action="store_true", help="only report, don't change anything")
    a = ap.parse_args(argv)

    if a.cmd == "fix":
        rc = 0
        for path in a.files:
            if a.check:
                reason = diagnose(path)
                print(f"{path}: {reason or 'OK'}")
            else:
                print(f"{path}:")
                rc |= _fix(path)
        return rc

    kw = dict(connections=a.connections, speed_limit=parse_speed(a.limit), on_progress=_printer)
    if a.cmd == "get" and not a.direct:
        from .sites import is_supported_site
        if is_supported_site(a.url):
            return asyncio.run(_run_site(a.url, a))
    if a.cmd == "get":
        d = Downloader(a.url, a.output_dir, a.name, checksum=a.checksum, **kw)
    else:
        if not Path(a.state_file).exists():
            print(f"No such file: {a.state_file}")
            return 1
        d = Downloader.from_state_file(a.state_file, **kw)
    return asyncio.run(_run(d, fix=not getattr(a, "no_fix", False)))
