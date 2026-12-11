"""Render the app icon to packaging/dlm.ico (run on the build machine)."""
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from PySide6.QtGui import QGuiApplication, QImage  # noqa: E402

app = QGuiApplication([])
from dlm.ui.theme import app_icon  # noqa: E402

out = ROOT / "packaging"
ic = app_icon()
# Pillow writes a proper multi-size .ico from the largest image.
ic.pixmap(256, 256).toImage().convertToFormat(QImage.Format_RGBA8888).save(str(out / "icon-256.png"))
from PIL import Image  # noqa: E402

Image.open(out / "icon-256.png").save(out / "dlm.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
print("wrote", out / "dlm.ico")
