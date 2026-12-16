"""Make Teleloadzai's icon files from its drawing (the user's choice C, 2026-12-13;
colour 3 with a margin, 2026-12-14).

The drawing: a dark ochre circle (DESIGN.md's ochre #7d5d00) with room around
it, a light yellow arrow (#ffe27a) pointing down onto a light yellow line.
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

CIRCLE_COLOUR = "#7d5d00"     # DESIGN.md ochre
ARROW_COLOUR = "#ffe27a"      # a light yellow, readable on the ochre
OUT = Path(__file__).resolve().parent.parent / "teleloadzai" / "icon"
SIZES = [16, 20, 24, 32, 40, 48, 64, 96, 128, 256]

# The drawing on a 64 x 64 grid: (points, stroke width). Round ends everywhere.
CIRCLE = (32, 32, 28)        # 4 units of room on each side (the user: "not enough margin")
STROKES = [
    ([(32, 18), (32, 37)], 5),                 # the arrow's stem
    ([(24, 30), (32, 38), (40, 30)], 5),       # its head
    ([(22, 45), (42, 45)], 5),                 # the line it lands on
]
# Every size: the circle fills the square. With the margin it looked smaller
# than every other app in the taskbar (the user's screenshots, 2026-12-14,
# three times). Windows' shell builds the taskbar's 56 px icon (175 %) from
# the BIG pictures: an .ico with the margin only at 128 and 256 px still gave
# a 49 px circle of 56, the same file full at every size 56 of 56 (asked to
# Windows with SHGetFileInfo, 2026-12-14). Windows adds the space around
# each icon itself, as for Chrome and Excel. CIRCLE/STROKES stay as the
# drawing with room, unused by the icon files.
FULL_UP_TO = 10_000
FULL_CIRCLE = (32, 32, 31.5)
FULL_STROKES = [
    ([(32, 15), (32, 38)], 5.6),
    ([(23, 30), (32, 39), (41, 30)], 5.6),
    ([(20, 47), (44, 47)], 5.6),
]

SVG = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
<circle cx="32" cy="32" r="31.5" fill="{CIRCLE_COLOUR}"/>
<g fill="none" stroke="{ARROW_COLOUR}" stroke-width="5.6" stroke-linecap="round" stroke-linejoin="round">
<line x1="32" y1="15" x2="32" y2="38"/>
<polyline points="23,30 32,39 41,30"/>
<line x1="20" y1="47" x2="44" y2="47"/>
</g>
</svg>
"""


def draw(size: int = 1024, circle=CIRCLE, strokes=STROKES) -> Image.Image:
    scale = size / 64
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    pen = ImageDraw.Draw(image)
    cx, cy, r = (v * scale for v in circle)
    pen.ellipse((cx - r, cy - r, cx + r, cy + r), fill=CIRCLE_COLOUR)
    for points, width in strokes:
        pts = [(x * scale, y * scale) for x, y in points]
        w = width * scale
        pen.line(pts, fill=ARROW_COLOUR, width=round(w))
        for x, y in pts:                      # round ends and joins
            pen.ellipse((x - w / 2, y - w / 2, x + w / 2, y + w / 2), fill=ARROW_COLOUR)
    return image


def save(path: Path, write) -> None:
    tmp = path.with_name(path.name + ".tmp")
    write(tmp)
    os.replace(tmp, path)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    big, full = draw(), draw(circle=FULL_CIRCLE, strokes=FULL_STROKES)
    images = [(full if s <= FULL_UP_TO else big).resize((s, s), Image.LANCZOS) for s in SIZES]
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
