"""Command line interface: ``python -m dlm get URL`` / ``python -m dlm resume FILE.dlm.json``."""
from __future__ import annotations

import argparse
import asyncio
import signal
import sys
from pathlib import Path

from .engine import Downloader, DownloadError, Progress, Status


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


async def _run(d: Downloader) -> int:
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
    a = ap.parse_args(argv)

    kw = dict(connections=a.connections, speed_limit=parse_speed(a.limit), on_progress=_printer)
    if a.cmd == "get":
        d = Downloader(a.url, a.output_dir, a.name, checksum=a.checksum, **kw)
    else:
        if not Path(a.state_file).exists():
            print(f"No such file: {a.state_file}")
            return 1
        d = Downloader.from_state_file(a.state_file, **kw)
    return asyncio.run(_run(d))
