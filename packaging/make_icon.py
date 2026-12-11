"""Render the Barq logo into the files the Windows build needs (run on the build machine):

* packaging/barq.ico           app + installer icon (16-256 px)
* packaging/wizard-large.bmp   installer side banner
* packaging/wizard-small.bmp   installer header logo
"""
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from PIL import Image, ImageDraw  # noqa: E402
from PySide6.QtCore import QByteArray, QRectF, Qt  # noqa: E402
from PySide6.QtGui import QGuiApplication, QImage, QPainter  # noqa: E402
from PySide6.QtSvg import QSvgRenderer  # noqa: E402

from dlm.brand import ICON_SVG  # noqa: E402

app = QGuiApplication([])
OUT = ROOT / "packaging"


def render(size: int) -> Image.Image:
    img = QImage(size, size, QImage.Format_RGBA8888)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    QSvgRenderer(QByteArray(ICON_SVG.encode())).render(p, QRectF(0, 0, size, size))
    p.end()
    tmp = OUT / f"_icon{size}.png"
    img.save(str(tmp))
    im = Image.open(tmp).convert("RGBA")
    im.load()
    tmp.unlink()
    return im


# Multi-size .ico: each size rendered separately so small sizes stay crisp.
sizes = [16, 20, 24, 32, 40, 48, 64, 128, 256]
imgs = [render(s) for s in sizes]
imgs[-1].save(OUT / "barq.ico", sizes=[(s, s) for s in sizes], append_images=imgs[:-1])
imgs[-1].save(OUT / "icon-256.png")

# Installer side banner (164x314 shown at 100% DPI; we render at 2x for sharpness).
W, H = 328, 628
banner = Image.new("RGB", (W, H))
top, bottom = (79, 140, 255), (124, 77, 255)
d = ImageDraw.Draw(banner)
for y in range(H):
    t = y / (H - 1)
    d.line([(0, y), (W, y)], fill=tuple(int(a + (b - a) * t) for a, b in zip(top, bottom)))
logo = render(180)
banner.paste(logo, ((W - 180) // 2, 150), logo)


def font(size: int, bold: bool = True):
    from PIL import ImageFont
    names = ["segoeuib.ttf", "DejaVuSans-Bold.ttf"] if bold else ["segoeui.ttf", "DejaVuSans.ttf"]
    for n in names:
        try:
            return ImageFont.truetype(n, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


for text, size, y, bold in (("Barq", 64, 360, True), ("Download Manager", 26, 440, False)):
    f = font(size, bold)
    w = d.textlength(text, font=f)
    d.text(((W - w) / 2, y), text, font=f, fill=(255, 255, 255))
banner.save(OUT / "wizard-large.bmp")

small = Image.new("RGB", (110, 110), (255, 255, 255))
s_logo = render(96)
small.paste(s_logo, (7, 7), s_logo)
small.save(OUT / "wizard-small.bmp")
print("wrote barq.ico, wizard-large.bmp, wizard-small.bmp")
