"""Virus check of finished downloads with Microsoft Defender (built into Windows), and checksums."""
from __future__ import annotations

import glob
import hashlib
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

CLEAN, THREAT, UNAVAILABLE, ERROR = "clean", "threat", "unavailable", "error"


@dataclass
class ScanResult:
    status: str
    detail: str = ""


def find_defender() -> str | None:
    """MpCmdRun.exe: the newest platform copy first, then the classic location."""
    if sys.platform != "win32":
        return None
    pd = os.environ.get("ProgramData", r"C:\ProgramData")
    found = sorted(glob.glob(os.path.join(pd, "Microsoft", "Windows Defender", "Platform", "*", "MpCmdRun.exe")))
    if found:
        return found[-1]
    classic = os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Windows Defender", "MpCmdRun.exe")
    return classic if os.path.exists(classic) else None


def parse_result(code: int, output: str) -> ScanResult:
    """MpCmdRun: 0 = no threats, 2 = threat found (Defender quarantines it by itself)."""
    if code == 0:
        return ScanResult(CLEAN)
    if code == 2:
        names = [line.split(":", 1)[1].strip() for line in output.splitlines()
                 if line.strip().lower().startswith("threat ") and ":" in line]
        return ScanResult(THREAT, names[0] if names else "")
    return ScanResult(ERROR, (output.strip().splitlines() or [f"exit code {code}"])[-1][:160])


def scan(path: str | Path, timeout: float = 600) -> ScanResult:
    exe = find_defender()
    if not exe:
        return ScanResult(UNAVAILABLE)
    try:
        r = subprocess.run([exe, "-Scan", "-ScanType", "3", "-File", str(path)], capture_output=True, text=True,
                           timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as e:
        return ScanResult(ERROR, str(e)[:160])
    return parse_result(r.returncode, r.stdout + r.stderr)


def hashes(path: str | Path, on_progress=None) -> dict[str, str]:
    """MD5, SHA-1 and SHA-256 of a file in one pass."""
    hs = {"md5": hashlib.md5(), "sha1": hashlib.sha1(), "sha256": hashlib.sha256()}
    total = os.path.getsize(path) or 1
    done = 0
    with open(path, "rb") as f:
        while chunk := f.read(4 << 20):
            for h in hs.values():
                h.update(chunk)
            done += len(chunk)
            if on_progress:
                on_progress(done / total)
    return {k: h.hexdigest() for k, h in hs.items()}


def matches(expected: str, got: dict[str, str]) -> bool | None:
    """True/False when ``expected`` (plain hex or "sha256:...") matches one of the hashes; None if empty."""
    e = expected.strip().lower()
    if not e:
        return None
    if ":" in e:
        algo, e = e.split(":", 1)
        algo = algo.replace("-", "")
        return got.get(algo, "") == e.strip()
    return e in got.values()
