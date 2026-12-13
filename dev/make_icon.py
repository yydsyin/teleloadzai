"""Make Teleloadzai's icon files from its drawing (the user's choice C, 2026-12-13).

The drawing: a dark circle, a yellow arrow pointing down onto a yellow line
(the colours of DESIGN.md: ink #24221e, Download yellow #f5c400).
It is drawn big (1024 px), then made smaller for each size Windows asks for,
so the edges stay smooth. Writes into teleloadzai/icon/:
  teleloadzai.ico  every size Windows uses (16 -> 256 px), for the exe and the installer
  teleloadzai.png  256 px
  teleloadzai.svg  the same drawing, as the source
Each file is written to a .tmp first and replaces the old one only when complete.

Run:  python dev/make_icon.py   (needs Pillow; a tool for us, not for the app)
"""
from __future__ import annotations

import os
from pathlib import Path

from PIL import Image, ImageDraw

INK = "#24221e"
YELLOW = "#f5c400"
OUT = Path(__file__).resolve().parent.parent / "teleloadzai" / "icon"
SIZES = [16, 20, 24, 32, 40, 48, 64, 128, 256]

# The drawing on a 64 x 64 grid: (points, stroke width). Round ends everywhere.
CIRCLE = (32, 32, 30)
STROKES = [
    ([(32, 13), (32, 37)], 6),                 # the arrow's stem
    ([(22, 28), (32, 38), (42, 28)], 6),       # its head
    ([(18, 48), (46, 48)], 6),                 # the line it lands on
]

SVG = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
<circle cx="32" cy="32" r="30" fill="{INK}"/>
<g fill="none" stroke="{YELLOW}" stroke-width="6" stroke-linecap="round" stroke-linejoin="round">
<line x1="32" y1="13" x2="32" y2="37"/>
<polyline points="22,28 32,38 42,28"/>
<line x1="18" y1="48" x2="46" y2="48"/>
</g>
</svg>
"""


def draw(size: int = 1024) -> Image.Image:
    scale = size / 64
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    pen = ImageDraw.Draw(image)
    cx, cy, r = (v * scale for v in CIRCLE)
    pen.ellipse((cx - r, cy - r, cx + r, cy + r), fill=INK)
    for points, width in STROKES:
        pts = [(x * scale, y * scale) for x, y in points]
        w = width * scale
        pen.line(pts, fill=YELLOW, width=round(w))
        for x, y in pts:                      # round ends and joins
            pen.ellipse((x - w / 2, y - w / 2, x + w / 2, y + w / 2), fill=YELLOW)
    return image


def save(path: Path, write) -> None:
    tmp = path.with_name(path.name + ".tmp")
    write(tmp)
    os.replace(tmp, path)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    big = draw()
    images = [big.resize((s, s), Image.LANCZOS) for s in SIZES]
    largest = images[-1]
    save(OUT / "teleloadzai.ico",
         lambda p: largest.save(p, format="ICO", sizes=[(s, s) for s in SIZES],
                                append_images=images[:-1]))
    save(OUT / "teleloadzai.png", lambda p: largest.save(p, format="PNG"))
    save(OUT / "teleloadzai.svg", lambda p: p.write_text(SVG, encoding="utf-8"))
    for name in ("teleloadzai.ico", "teleloadzai.png", "teleloadzai.svg"):
        print(name, (OUT / name).stat().st_size, "bytes")


if __name__ == "__main__":
    main()
