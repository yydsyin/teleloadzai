"""The app's theme (the user, 2026-12-23): same as Windows, light, dark, or a
picture -- one of ours (web/pictures/) or the user's own.

The user's own picture is COPIED into data/ and never leaves this PC: it is
served by an /api/ route (token required), never by a plain address as ours.
Its colours are worked out by the page, which can read a picture (the
standard library cannot), and checked here before they are kept.
"""
from __future__ import annotations

import re
import secrets
import shutil
from pathlib import Path

from .paths import DATA_DIR
from .texts import tr

THEMES = ("auto", "light", "dark", "picture")
PICTURES = ("lights", "lake", "clover", "own")

# web/pictures/: an allow-list of exact names, as the programs' logos.
FILES = {
    "lights.jpg": "image/jpeg", "lights-small.jpg": "image/jpeg",
    "lake.jpg": "image/jpeg", "lake-small.jpg": "image/jpeg",
    "clover.jpg": "image/jpeg", "clover-small.jpg": "image/jpeg",
}

# The colours a picture gives, by the name of the page's own variables.
COLOURS = ("bg", "card", "ink", "soft", "line", "line-strong", "accent",
           "accent-fill", "on-fill", "go", "go-hover", "go-ink")
_COLOUR = re.compile(r"#[0-9a-f]{6}")
_OWN = re.compile(r"my-picture-[0-9a-f]{8}\.(jpg|png|webp|bmp)")
MOST_BYTES = 40 * 1024 * 1024


class PictureError(Exception):
    """The picture could not be taken; the text is for the user."""


def _kind(start: bytes) -> str:
    """What the file really is, by its first bytes: its name can lie."""
    if start.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if start.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if start[:4] == b"RIFF" and start[8:12] == b"WEBP":
        return "webp"
    return "bmp" if start.startswith(b"BM") else ""


def clean_own(value: object) -> dict | None:
    """The own picture as kept in the settings, or None when a part is wrong:
    its colours go into the page's style, so only plain colours pass."""
    if not isinstance(value, dict) or not isinstance(value.get("file"), str) \
            or not _OWN.fullmatch(value["file"]) or not isinstance(value.get("colours"), dict):
        return None
    colours = {name: value["colours"].get(name) for name in COLOURS}
    if not all(isinstance(c, str) and _COLOUR.fullmatch(c) for c in colours.values()):
        return None
    return {"file": value["file"], "dark": bool(value.get("dark")), "colours": colours}


def take(source: Path) -> str:
    """Copy the user's picture into data/ under a new name, and return it."""
    try:
        size = source.stat().st_size
        with open(source, "rb") as file:
            kind = _kind(file.read(16))
        if not kind:
            raise PictureError(tr("This file is not a picture {app} can show. Choose a JPG, PNG, WebP or BMP file."))
        if size > MOST_BYTES:
            raise PictureError(tr("This picture is too big ({size} MB). Choose one under {most} MB.",
                                  size=round(size / 1024 / 1024), most=MOST_BYTES // 1024 // 1024))
        name = f"my-picture-{secrets.token_hex(4)}.{kind}"
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        try:
            shutil.copyfile(source, DATA_DIR / name)
        except OSError:
            drop(name)              # never half a picture left behind
            raise
    except OSError as problem:
        raise PictureError(tr("The picture could not be copied ({why}).", why=problem.strerror or problem)) from problem
    return name


def read(name: str) -> tuple[bytes, str] | None:
    """The own picture and its type, or None when it is not there."""
    if not _OWN.fullmatch(name):
        return None
    try:
        data = (DATA_DIR / name).read_bytes()
    except OSError:
        return None
    return data, {"jpg": "image/jpeg"}.get(name.rsplit(".", 1)[1], "image/" + name.rsplit(".", 1)[1])


def drop(name: str) -> None:
    """Remove one copy of ours; never another file."""
    if _OWN.fullmatch(name):
        try:
            (DATA_DIR / name).unlink(missing_ok=True)
        except OSError:
            pass                    # held for a moment: the next picture's keep_only takes it


def keep_only(name: str) -> None:
    """The copies of the pictures before this one go."""
    try:
        others = [f.name for f in DATA_DIR.glob("my-picture-*") if f.name != name]
    except OSError:
        return
    for other in others:
        drop(other)


def at_start(settings: dict) -> dict:
    """What the page needs before it draws anything."""
    return {"theme": settings["theme"], "picture": settings["picture"], "own": settings["own_picture"]}
