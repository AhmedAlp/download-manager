"""Picking safe Windows file names for downloads."""
from __future__ import annotations

import re
from email.message import Message
from pathlib import Path
from urllib.parse import unquote, urlparse

_INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def sanitize(name: str, fallback: str = "download") -> str:
    name = _INVALID.sub("_", name).strip(" .")
    if not name:
        name = fallback
    stem = name.split(".")[0].upper()
    if stem in _RESERVED:
        name = "_" + name
    if len(name) > 200:
        p = Path(name)
        name = p.stem[: 200 - len(p.suffix)] + p.suffix
    return name


def filename_from_response(url: str, headers) -> str:
    cd = headers.get("content-disposition")
    if cd:
        msg = Message()
        msg["content-disposition"] = cd
        name = msg.get_filename()  # handles filename*=UTF-8''... too
        if name:
            return sanitize(unquote(name))
    path = urlparse(url).path
    name = unquote(path.rsplit("/", 1)[-1])
    return sanitize(name)


def unique_path(path: Path) -> Path:
    """``file.zip`` -> ``file (1).zip`` if it (or its partial download) already exists."""
    path = Path(path)

    def taken(p: Path) -> bool:
        return p.exists() or Path(str(p) + ".part").exists()

    if not taken(path):
        return path
    i = 1
    while True:
        cand = path.with_name(f"{path.stem} ({i}){path.suffix}")
        if not taken(cand):
            return cand
        i += 1
