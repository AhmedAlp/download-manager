"""Build the browser extension for Chromium browsers (Chrome, Brave, Edge) and Firefox.

    python tools/build_extension.py

Output: dist/extension-chromium/ (load unpacked) and dist/barq-firefox.xpi / dist/barq-extension-chromium.zip.
"""
from __future__ import annotations

import os
import shutil
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "extension" / "src"
DIST = ROOT / "dist"


def make_icons(dest: Path) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    sys.path.insert(0, str(ROOT))
    from PySide6.QtGui import QGuiApplication
    app = QGuiApplication.instance() or QGuiApplication([])  # noqa: F841
    from dlm.ui.theme import app_icon
    ic = app_icon()
    dest.mkdir(parents=True, exist_ok=True)
    for s in (16, 32, 48, 128):
        ic.pixmap(s, s).save(str(dest / f"icon-{s}.png"))


def build(flavor: str) -> Path:
    out = DIST / f"extension-{flavor}"
    shutil.rmtree(out, ignore_errors=True)
    shutil.copytree(SRC, out)
    shutil.copy(ROOT / "extension" / f"manifest.{flavor}.json", out / "manifest.json")
    make_icons(out / "icons")
    archive = DIST / ("barq-firefox.xpi" if flavor == "firefox" else "barq-extension-chromium.zip")
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(out.rglob("*")):
            if f.is_file():
                z.write(f, f.relative_to(out).as_posix())
    return out


if __name__ == "__main__":
    for flavor in ("chromium", "firefox"):
        print("built", build(flavor))
