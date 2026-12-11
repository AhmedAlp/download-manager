"""Keeps Barq and its YouTube support (yt-dlp) up to date.

* **yt-dlp** changes every few weeks because video sites change. The newest yt-dlp wheel is
  downloaded from PyPI into ``%APPDATA%\\Barq\\lib`` and put first on ``sys.path`` at startup, so the
  installed app always uses the newest one (a wheel of pure Python can be imported directly).
* **Barq itself**: the newest build is published on GitHub as the ``latest`` release. If its commit
  differs from the running build, Barq downloads the installer and runs it silently, then restarts.
"""
from __future__ import annotations

import hashlib
import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

import httpx

from .settings import app_dir

REPO = "AhmedAlp/download-manager"
UA = {"User-Agent": "Barq-Updater"}


def lib_dir() -> Path:
    d = app_dir() / "lib"
    d.mkdir(parents=True, exist_ok=True)
    return d


# ----------------------------------------------------------------------- yt-dlp
class _WheelFinder:
    """Import ``yt_dlp`` from a downloaded wheel, ahead of the copy bundled inside Barq.exe.

    A plain sys.path entry isn't enough in the packaged app: its bundled modules are found
    first, so this finder sits at the front of sys.meta_path and only answers for yt_dlp.
    """

    def __init__(self, wheel: str):
        self.wheel = wheel

    def find_spec(self, name, path=None, target=None):
        if name == "yt_dlp":
            return importlib.machinery.PathFinder.find_spec(name, [self.wheel])
        if name.startswith("yt_dlp."):
            return importlib.machinery.PathFinder.find_spec(name, path)
        return None


def bootstrap_ytdlp() -> str | None:
    """Call before anything imports yt_dlp: use the newest downloaded wheel if it's newer."""
    wheels = sorted(lib_dir().glob("yt_dlp-*.whl"), key=lambda p: _vkey(p.name.split("-")[1]))
    if not wheels or "yt_dlp" in sys.modules:
        return None
    newest = wheels[-1]
    bundled = _bundled_version()
    if bundled and _vkey(newest.name.split("-")[1]) <= _vkey(bundled):
        return None
    sys.meta_path.insert(0, _WheelFinder(str(newest)))
    return str(newest)


def _bundled_version() -> str:
    """Version of the yt_dlp shipped with Barq, found without importing the package."""
    try:
        from .. import _build
        return getattr(_build, "YTDLP", "")
    except ImportError:
        pass
    try:
        spec = importlib.util.find_spec("yt_dlp")  # top-level lookup doesn't import it
        for loc in (spec.submodule_search_locations or []) if spec else []:
            vf = Path(loc) / "version.py"
            if vf.exists():
                for line in vf.read_text(encoding="utf-8").splitlines():
                    if line.startswith("__version__"):
                        return line.split("=", 1)[1].strip().strip("'\"")
    except Exception:  # noqa: BLE001
        pass
    return ""


def _vkey(v: str) -> tuple:
    return tuple(int(x) if x.isdigit() else 0 for x in v.replace("-", ".").split("."))


def current_ytdlp_version() -> str:
    try:
        from yt_dlp.version import __version__
        return __version__
    except ImportError:
        return "0"


@dataclass
class UpdateResult:
    updated: bool
    message: str
    version: str = ""


def update_ytdlp(timeout: float = 60) -> UpdateResult:
    """Download the newest yt-dlp wheel if it's newer than the one in use. Takes effect on restart."""
    with httpx.Client(timeout=timeout, headers=UA, follow_redirects=True) as c:
        info = c.get("https://pypi.org/pypi/yt-dlp/json").raise_for_status().json()
        latest = info["info"]["version"]
        if _vkey(latest) <= _vkey(current_ytdlp_version()):
            return UpdateResult(False, "YouTube support is up to date", latest)
        wheel = next((f for f in info["urls"] if f["packagetype"] == "bdist_wheel"
                      and f["filename"].endswith("py3-none-any.whl")), None)
        if not wheel:
            return UpdateResult(False, "No wheel found for the newest yt-dlp", latest)
        data = c.get(wheel["url"]).raise_for_status().content
    if hashlib.sha256(data).hexdigest() != wheel["digests"]["sha256"]:
        return UpdateResult(False, "Downloaded yt-dlp failed its checksum; not installed", latest)
    dest = lib_dir() / wheel["filename"]
    tmp = dest.with_suffix(".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, dest)
    for old in lib_dir().glob("yt_dlp-*.whl"):  # keep only the newest two
        if old != dest and _vkey(old.name.split("-")[1]) < _vkey(latest):
            try:
                old.unlink()
            except OSError:
                pass
    return UpdateResult(True, f"YouTube support updated to {latest} (applies after restart)", latest)


# ------------------------------------------------------------------------ Barq
def build_info() -> dict:
    try:
        from .. import _build  # written by the GitHub build
        return {"version": _build.VERSION, "commit": _build.COMMIT}
    except ImportError:
        return {"version": "dev", "commit": ""}


@dataclass
class AppUpdate:
    available: bool
    version: str = ""
    commit: str = ""
    asset_url: str = ""
    asset_name: str = ""
    notes: str = ""
    error: str = ""


def check_app(token: str = "", timeout: float = 20) -> AppUpdate:
    me = build_info()
    if not me["commit"]:
        return AppUpdate(False, error="Running from source: update with git pull")
    headers = {**UA, "Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    with httpx.Client(timeout=timeout, headers=headers, follow_redirects=True) as c:
        r = c.get(f"https://api.github.com/repos/{REPO}/releases/tags/latest")
        if r.status_code in (401, 403, 404):
            return AppUpdate(False, error="Can't see updates: the repository is private. "
                                          "Add a GitHub token in Settings → Updates.")
        r.raise_for_status()
        rel = r.json()
    commit = rel.get("target_commitish", "")
    asset = next((a for a in rel.get("assets", []) if a["name"].startswith("Barq-Setup-")
                  and a["name"].endswith(".exe")), None)
    if not asset or not commit or commit.startswith(me["commit"]) or me["commit"].startswith(commit):
        return AppUpdate(False, version=me["version"])
    version = asset["name"][len("Barq-Setup-"):-4]
    return AppUpdate(True, version, commit, asset["url"], asset["name"], rel.get("body", ""))


def download_and_install(upd: AppUpdate, token: str = "", on_progress=None) -> None:
    """Download the installer and run it silently; it closes Barq, updates, and starts it again."""
    headers = {**UA, "Accept": "application/octet-stream"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    dest = Path(tempfile.gettempdir()) / upd.asset_name
    with httpx.Client(timeout=120, headers=headers, follow_redirects=True) as c:
        with c.stream("GET", upd.asset_url) as r:
            r.raise_for_status()
            total = int(r.headers.get("content-length", 0))
            done = 0
            with open(dest, "wb") as f:
                for chunk in r.iter_bytes(1 << 20):
                    f.write(chunk)
                    done += len(chunk)
                    if on_progress:
                        on_progress(done, total)
    if sys.platform == "win32":
        # The installer waits until Barq has fully exited, replaces it, then starts it again.
        log = Path(tempfile.gettempdir()) / "Barq-update.log"
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        subprocess.Popen([str(dest), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS",
                          *install_target_args(), f"/LOG={log}"], close_fds=True, creationflags=flags)


def install_target_args(exe: str | None = None) -> list[str]:
    """Update the copy that is running, wherever it was installed. Without this, an update started
    by a normal user installs a second copy in the user's folder and the old one stays in
    Program Files (and keeps opening from the old shortcut)."""
    import ntpath
    import os
    app = ntpath.dirname(exe or sys.executable)
    machine = [os.environ.get(k) for k in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432")]
    for_all = any(m and app.lower().startswith(m.lower().rstrip("\\") + "\\") for m in machine)
    return ["/ALLUSERS" if for_all else "/CURRENTUSER", f"/DIR={app}"]


def save_check_time(kind: str) -> None:
    p = app_dir() / "update-state.json"
    import time
    state = json.loads(p.read_text()) if p.exists() else {}
    state[kind] = time.time()
    p.write_text(json.dumps(state))


def due(kind: str, every_hours: float) -> bool:
    import time
    p = app_dir() / "update-state.json"
    try:
        state = json.loads(p.read_text())
    except (OSError, ValueError):
        return True
    return time.time() - state.get(kind, 0) > every_hours * 3600
