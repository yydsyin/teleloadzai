"""The formats a download can be saved in, and the one place that makes them.

Two things are kept apart (the user's model C, 2026-12-28):
  * the KIND, `mode` everywhere in the code: "mp4" = a video, "mp3" = its
    sound. The names are old: until that day there was one format of each;
  * the FORMAT, `fmt`: "mkv", "flac"… or "" for the kind's usual one (MP4,
    MP3), so the rows saved before that day still read.

A video other than an MP4 is made from the MP4 the program gives, by our own
FFmpeg, the same way for every program (`make_video`). The picture and the
sound are copied as they are where the new format can hold them -- the same
picture, frame for frame (MD5, 2026-12-28) -- and converted where it cannot.
"""

from __future__ import annotations

import json
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Callable

from . import children
from .texts import tr

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# In the order the card lists them; the first is the usual one.
VIDEO = ("mp4", "mkv", "webm", "mov", "avi")
SOUND = ("mp3", "m4a", "opus", "ogg", "flac", "wav")
KINDS = {"mp4": VIDEO, "mp3": SOUND}
NAMES = {"mp4": "MP4", "mkv": "MKV", "webm": "WebM", "mov": "MOV", "avi": "AVI",
         "mp3": "MP3", "m4a": "M4A", "opus": "Opus", "ogg": "OGG", "flac": "FLAC", "wav": "WAV"}

# What each one can hold, seen on real files with FFmpeg 9.1, 2026-12-28.
# A cover: FFmpeg refuses one in WebM and AVI, drops it from a MOV with no
# word, and yt-dlp fails on a WAV. An artist: all of them.
COVER = frozenset({"mp4", "mkv", "mp3", "m4a", "opus", "ogg", "flac"})
SUBS_INSIDE = frozenset({"mp4", "mkv", "webm", "mov"})
# Nothing is thrown away in these: a kbps asked would mean nothing.
NO_RATE = frozenset({"flac", "wav"})

# FFmpeg's name of each file type.
MUXER = {"mp4": "mp4", "mkv": "matroska", "webm": "webm", "mov": "mov", "avi": "avi",
         "mp3": "mp3", "m4a": "ipod", "opus": "opus", "ogg": "ogg", "flac": "flac", "wav": "wav"}


class FormatError(RuntimeError):
    """The new file could not be made; the old one is still there."""


def ending(mode: str, fmt: str = "") -> str:
    """The file's ending, with no dot: "mkv", "mp3"."""
    return fmt or mode


def name(mode: str, fmt: str = "") -> str:
    """The name shown to the user: "MKV", "MP3"."""
    return NAMES.get(ending(mode, fmt), ending(mode, fmt).upper())


def clean(mode: str, fmt: object) -> str | None:
    """What the page sent, as a job keeps it: "" for the usual one, None for
    a format this kind does not have."""
    text = str(fmt or "").strip().lower()
    if text in ("", mode):
        return ""
    return text if text in KINDS.get(mode, ()) else None


def for_page() -> dict[str, list[dict]]:
    """The card's two lists, and what each format can take."""
    return {mode: [{"id": f, "name": NAMES[f], "cover": f in COVER, "embed": f in SUBS_INSIDE,
                    "rate": f not in NO_RATE} for f in names] for mode, names in KINDS.items()}


# --------------------------------------------------------------------------
# a sound file
# --------------------------------------------------------------------------

# "Best" for the formats whose own "best" is wrong: seen 2026-12-28, FFmpeg's
# usual Opus is about 96 kbps, and its best OGG 500 kbps, three times the site's.
BEST_RATE = {"m4a": "256", "opus": "192", "ogg": "256"}


def sound_arguments(target: str, quality: str) -> list[str]:
    """FFmpeg's options for the sound of a file of this format."""
    if target == "wav":
        return ["-c:a", "pcm_s16le"]
    if target == "flac":
        # 16 bits: from a compressed sound FFmpeg chose 24, and the FLAC was
        # bigger than the WAV (79 MB / 70 MB). Blocks of one size: a first
        # block of 8 samples made FFmpeg fail, "invalid block size".
        return ["-af", "asetnsamples=n=4096:p=0", "-c:a", "flac", "-sample_fmt", "s16"]
    if target == "mp3":
        rate = ["-q:a", "0"] if quality == "best" else ["-b:a", f"{int(quality)}k"]
        return ["-c:a", "libmp3lame", *rate, "-id3v2_version", "3"]
    kbps = BEST_RATE[target] if quality == "best" else str(int(quality))
    codec = {"m4a": "aac", "opus": "libopus", "ogg": "libvorbis"}[target]
    return ["-c:a", codec, "-b:a", f"{kbps}k", *(["-movflags", "+faststart"] if target == "m4a" else [])]


# --------------------------------------------------------------------------
# a video file
# --------------------------------------------------------------------------

# Copied as they are; anything else is converted. None = anything is copied.
_PICTURES = {"mkv": None, "webm": {"vp8", "vp9", "av1"},
             # "vp9 only supported in MP4" said FFmpeg of a MOV; AV1 the same.
             "mov": {"h264", "hevc", "mpeg4", "prores", "mjpeg"},
             "avi": {"h264", "mpeg4", "mjpeg"}}
_SOUNDS = {"mkv": None, "webm": {"opus", "vorbis"},
           "mov": {"aac", "alac", "mp3", "ac3", "eac3"}, "avi": {"mp3", "ac3"}}
_SOUND_CODEC = {"webm": ["libopus", "-b:a", "192k"], "mov": ["aac", "-b:a", "256k"],
                "avi": ["libmp3lame", "-q:a", "0"]}
_TEXTS = {"mkv": "srt", "webm": "webvtt", "mov": "mov_text"}
_TEXT_CODECS = {"mov_text", "subrip", "webvtt", "ass", "ssa", "text"}
_EVEN = ["-vf", "crop=trunc(iw/2)*2:trunc(ih/2)*2", "-pix_fmt", "yuv420p"]
# Measured 2026-12-28 on 10 s of 1080p: H.264 1.4 s; VP9 2.3 s this way, 23 s
# with FFmpeg's "good" one, for the same picture (SSIM 0.971 / 0.970).
_H264 = ["libx264", "-preset", "veryfast", "-crf", "18", *_EVEN]
_VP9 = ["libvpx-vp9", "-crf", "32", "-b:v", "0", "-deadline", "realtime", "-cpu-used", "6",
        "-row-mt", "1", "-tile-columns", "2", *_EVEN]


def _ffmpeg() -> Path:
    from . import tools
    found = tools.installed_path("ffmpeg")
    if found is None:
        raise FormatError(tr("FFmpeg is not installed."))
    return found


def look(path: Path) -> dict:
    """A file's length and tracks, asked to the file (ffprobe)."""
    try:
        found = subprocess.run(
            [str(_ffmpeg().with_name("ffprobe.exe")), "-v", "error", "-show_entries",
             "format=duration:stream=index,codec_name,codec_type,r_frame_rate:stream_disposition=attached_pic",
             "-of", "json", str(path)],
            capture_output=True, stdin=subprocess.DEVNULL, timeout=60, creationflags=_NO_WINDOW)
        answer = json.loads(found.stdout.decode("utf-8", "replace") or "{}")
    except (OSError, ValueError, subprocess.SubprocessError) as problem:
        raise FormatError(getattr(problem, "strerror", "") or type(problem).__name__) from problem
    streams = [s for s in answer.get("streams") or [] if isinstance(s, dict)]
    cover = lambda s: bool((s.get("disposition") or {}).get("attached_pic"))
    try:
        length = float((answer.get("format") or {}).get("duration") or 0)
    except ValueError:
        length = 0.0                    # "N/A"
    return {"length": length,
            "films": [s for s in streams if s.get("codec_type") == "video" and not cover(s)],
            "covers": [s for s in streams if s.get("codec_type") == "video" and cover(s)],
            "sounds": [s for s in streams if s.get("codec_type") == "audio"],
            "texts": [s for s in streams if s.get("codec_type") == "subtitle"]}


def avi_rate(film: dict) -> list[str]:
    """An AVI has ONE number of pictures a second. Left to FFmpeg it came out
    "600 a second" (a copied H.264, 2026-12-28); given, 30000/1001 as the video."""
    try:
        up, down = (int(n) for n in str(film.get("r_frame_rate")).split("/"))
        return ["-r", f"{up}/{down}"] if 0 < up / down <= 120 else []
    except (ValueError, ZeroDivisionError):
        return []


def film_arguments(target: str, has: dict) -> list[str]:
    """FFmpeg's options for a video of this format, from what the file has."""
    command: list[str] = []
    for n, film in enumerate(has["films"]):
        command += ["-map", f"0:{film['index']}"]
        codec = film.get("codec_name")
        keeps = _PICTURES[target]
        if keeps is None or codec in keeps:
            command += [f"-c:v:{n}", "copy"]
            if target == "mov" and codec == "hevc":
                command += [f"-tag:v:{n}", "hvc1"]      # the name Apple's programs read
        else:
            first, *options = _VP9 if target == "webm" else _H264
            command += [f"-c:v:{n}", first, *options]
    if target == "avi" and has["films"]:
        command += avi_rate(has["films"][0])
    for n, sound in enumerate(has["sounds"]):
        keeps = _SOUNDS[target]
        command += ["-map", f"0:{sound['index']}"]
        if keeps is None or sound.get("codec_name") in keeps:
            command += [f"-c:a:{n}", "copy"]
        else:
            codec, option, rate = _SOUND_CODEC[target]
            command += [f"-c:a:{n}", codec, f"{option}:{n}", rate]
    if target in _TEXTS:
        kept = [t for t in has["texts"] if target == "mkv" or t.get("codec_name") in _TEXT_CODECS]
        for n, text in enumerate(kept):
            command += ["-map", f"0:{text['index']}", f"-c:s:{n}",
                        _TEXTS[target] if text.get("codec_name") in _TEXT_CODECS else "copy"]
    if target == "mov":
        command += ["-movflags", "+faststart"]
    return [*command, "-strict", "unofficial", "-f", MUXER[target]]


def only_copies(path: Path, target: str) -> bool:
    """Can this format hold the file's picture as it is: seconds, not hours?"""
    keeps = _PICTURES[target]
    return keeps is None or all(film.get("codec_name") in keeps for film in look(path)["films"])


def picture_in(path: Path, has: dict) -> bytes | None:
    """The cover a file holds, as it is; None when it cannot be read."""
    if not has["covers"]:
        return None
    try:
        found = subprocess.run(
            [str(_ffmpeg()), "-v", "error", "-i", str(path), "-map", f"0:{has['covers'][0]['index']}",
             "-c", "copy", "-frames:v", "1", "-f", "image2pipe", "pipe:1"],
            capture_output=True, stdin=subprocess.DEVNULL, timeout=120, creationflags=_NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return None
    return found.stdout if found.returncode == 0 and found.stdout else None


def mkv_cover(picture: bytes, folder: Path) -> tuple[list[str], Path]:
    """An MKV's cover is a file attached to it; copied as a track, FFmpeg made
    a second video of it. (its options, the file to delete after)."""
    with tempfile.NamedTemporaryFile(dir=folder, prefix="teleloadzai-", suffix=".tmp", delete=False) as held:
        held.write(picture)
    kind = "png" if picture.startswith(b"\x89PNG") else "jpeg"
    return (["-attach", held.name, "-metadata:s:t:0", f"mimetype=image/{kind}",
             "-metadata:s:t:0", f"filename=cover.{'png' if kind == 'png' else 'jpg'}"], Path(held.name))


def same_length(old: float, new: float) -> bool:
    return not old or abs(new - old) <= max(1.0, old * 0.02)


def make_video(source: Path, target: Path, on_start: Callable[[subprocess.Popen], None] | None = None,
               on_percent: Callable[[int], None] | None = None,
               stopped: Callable[[], bool] = lambda: False) -> Path:
    """`source` made again as `target`, whose ending says the format. The
    source stays: its owner removes it. Written as `<target>.tmp`, renamed
    once it is whole. Raises FormatError, the reason in it."""
    kind = target.suffix.lstrip(".").lower()
    has = look(source)
    if not has["films"]:
        raise FormatError(tr("the file has no picture"))
    partial = target.with_name(target.name + ".tmp")
    attached: Path | None = None
    process = None
    try:
        extra: list[str] = []
        cover = picture_in(source, has) if kind == "mkv" else None
        if cover:
            extra, attached = mkv_cover(cover, target.parent)
        # The options of a track before the file type, which comes last.
        *options, dash_f, muxer = film_arguments(kind, has)
        if stopped():
            raise FormatError("stopped")
        process = subprocess.Popen(
            [str(_ffmpeg()), "-v", "error", "-nostats", "-progress", "pipe:1", "-y", "-i", str(source),
             *options, *extra, dash_f, muxer, str(partial)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW)
        (on_start or children.bind)(process)
        # Its complaints read beside its progress: a full pipe would stop it.
        said: list[str] = []
        listener = threading.Thread(target=lambda: said.extend(
            line.decode("utf-8", "replace").strip() for line in process.stderr), daemon=True)
        listener.start()
        told = -1
        for line in process.stdout:
            word, _, value = line.decode("utf-8", "replace").strip().partition("=")
            if word == "out_time_us" and value.isdigit() and has["length"] and on_percent:
                percent = min(99, int(int(value) / 10_000 / has["length"]))
                if percent > told:
                    told = percent
                    on_percent(percent)
        code = process.wait()
        listener.join(5)
        if code != 0 or not partial.is_file() or not partial.stat().st_size:
            why = next((line for line in reversed(said) if line), f"FFmpeg {code}")
            raise FormatError(why[:160])
        # Exit code 0 is not proof: as long as the old one, with its tracks.
        new = look(partial)
        if (not same_length(has["length"], new["length"])
                or len(new["films"]) != len(has["films"]) or len(new["sounds"]) != len(has["sounds"])):
            raise FormatError(tr("the new file was not complete"))
        put(partial, target)
        return target
    except OSError as problem:
        raise FormatError(problem.strerror or str(problem)) from problem
    finally:
        if process is not None and process.poll() is None:
            children.stop_tree(process)
        for piece in (partial, attached):
            if piece is not None:
                try:
                    piece.unlink(missing_ok=True)
                except OSError:
                    pass            # held a moment: a ".tmp", never taken for a download


def put(partial: Path, target: Path) -> None:
    """The finished file takes its name; an antivirus may read it a moment."""
    for wait in (0.3, 1.0, 2.0, None):
        try:
            partial.replace(target)
            return
        except PermissionError:
            if wait is None:
                raise
            time.sleep(wait)
