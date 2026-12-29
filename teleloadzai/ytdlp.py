"""Run yt-dlp: read what is behind a link, or download it.

This is the only place that knows the yt-dlp command line. The MP3 and MP4
options are chosen for quality first: best audio for MP3, best video plus
best audio merged for MP4.

Nothing here assumes a tool is installed (CLAUDE.md, hard rule 3): the
functions raise ``ToolMissing`` and the caller decides what to tell the user.
"""

from __future__ import annotations

import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable

from . import children, cookies, explain, formats
from .config import APP_NAME
from .dialogs import MEDIA_ENDING, NAME_ENDING, NAME_TOO_LONG, PATH_LIMIT, PathTooLong, name_room, units
from .paths import BIN_DIR, make_writable_folder
from .texts import N, tr, tr_n

# Keeps the black console window from flashing when the GUI runs a tool.
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# yt-dlp prints one line per progress update, in our own format so that
# parsing never depends on the human-readable output.
_PROGRESS_TAG = "TLZ_P"
_FILE_TAG = "TLZ_F"
# The two codecs say WHICH part is coming down. An MP4 is fetched as two
# files, picture then sound, each counting from 0 to 100% -- the bar went
# from 86% back to 41% with nothing to say why (seen 2026-09-25). Probed the
# same day: the picture part reports `vcodec=av01 acodec=none`, the sound
# part `vcodec=none acodec=opus`.
# The numbers are yt-dlp's RAW ones (bytes, bytes per second, seconds), so
# every tool's row speaks one unit: its own strings said "MiB". Seen
# 2026-09-26: a plain download gives the exact total (Bilibili's picture,
# 15,317,730 bytes); a stream cut in pieces gives only an estimate, "NA" for
# the total -- 16.6 MB after its first piece, 22.4 MB at the end.
_PROGRESS_TEMPLATE = (
    f"download:{_PROGRESS_TAG}\t%(progress._percent_str)s"
    "\t%(progress.speed)s\t%(progress.eta)s"
    "\t%(info.vcodec)s\t%(info.acodec)s"
    "\t%(progress.downloaded_bytes)s\t%(progress.total_bytes)s"
    "\t%(progress.total_bytes_estimate)s\t%(info.format_id)s"
)
# The size of both parts of an MP4, said before the first one starts: with
# them the bar counts the whole download, once, instead of reaching 99.6% on
# the picture and falling to 27% on the sound (seen 2026-11-05). Probed the
# same day: "395, 223779, 223778, 140, 309288, 309287" for a file of 533,931
# bytes, the same ids as `info.format_id` above; all "NA" for one file (an
# MP3), which then counts alone as before.
_SIZES_TAG = "TLZ_S"
_SIZES_TEMPLATE = (
    f"before_dl:{_SIZES_TAG}"
    "\t%(requested_formats.0.format_id)s\t%(requested_formats.0.filesize)s"
    "\t%(requested_formats.0.filesize_approx)s"
    "\t%(requested_formats.1.format_id)s\t%(requested_formats.1.filesize)s"
    "\t%(requested_formats.1.filesize_approx)s"
)

# The steps after the download, as yt-dlp announces them (both seen
# 2026-09-25): joining picture and sound for an MP4, converting for an MP3.
_STEPS = (
    ("[Merger]", N("joining picture and sound")),
    ("[ExtractAudio]", N("making the {format}")),
    # After the join, a 342 MB lecture took seconds here, and the row still
    # said "joining picture and sound" (seen 2026-11-01).
    ("[EmbedSubtitle]", N("adding the subtitles")),
    # yt-dlp's other post-processors (the tags `_STEP_LINE` already knows):
    # a big HLS file's [FixupM3u8] left the row on "800 MB / 800 MB" with no
    # moving seconds (round 62, decision 33). Named plainly: what each one
    # does to a given file is yt-dlp's business, not a claim of ours.
    ("[Fixup", N("finishing the file")),
    ("[VideoRemuxer]", N("finishing the file")),
    ("[VideoConvertor]", N("finishing the file")),
    # Not [ThumbnailsConvertor]: an MP3's `--convert-thumbnails` runs it
    # BEFORE the download, and the row said "Finishing the file…" over a
    # download not begun (round 63).
    ("[EmbedThumbnail]", N("finishing the file")),
    ("[Metadata]", N("finishing the file")),
)
_FILE_TEMPLATE = f"after_move:{_FILE_TAG}\t%(filepath)s"
# Said before the download starts: is this a live stream? Stop is how a live
# recording ENDS, and Stop's clean-up deleted it as a leftover -- 40 s of a
# YouTube live, 2,097,152 bytes, gone, the row "stopped" (round 6 of the
# hunt, 2026-10-18, with the real yt-dlp on @LofiGirl/live).
_LIVE_TAG = "TLZ_L"
_LIVE_TEMPLATE = f"before_dl:{_LIVE_TAG}\t%(is_live)s"
# The video's title, said as the download starts: several links pasted at
# once are added with no title read first (a read takes 3-10 s a link), and
# their rows showed nothing to recognise (several links, 2026-10-24).
_TITLE_TAG = "TLZ_T"
# As JSON (`j`): one line whatever the title holds. Printed as it is, a title
# with line breaks gave lines of its own -- a website's "TLZ_F\t<path>" was
# taken as our finished file, its "[download] Destination: <path>" as a piece
# a Stop deletes (final hunt, 2026-12-02, seen with yt-dlp 2026.11.24).
_TITLE_TEMPLATE = f"before_dl:{_TITLE_TAG}\t%(title)j"
# The artist (by yt-dlp's own rule, `_artist`) and the video's pictures, for
# an MP4's cover and artist (2026-12-22). Seen that day, yt-dlp 2026.12.18:
# '"jawed"\t["https://i.ytimg.com/vi/…", …]', and 'NA\t[]' for a bare file.
_ABOUT_TAG = "TLZ_I"
_ABOUT_TEMPLATE = (f"before_dl:{_ABOUT_TAG}"
                   "\t%(artist,artists,creator,creators,uploader,uploader_id)j"
                   "\t%(thumbnails.:.url)j")
_DESTINATION = "[download] Destination: "


def _printed_about(fields: list[str]) -> About:
    """`_ABOUT_TEMPLATE`'s line; what cannot be read is left empty."""
    def read(n: int):
        try:
            return json.loads(fields[n])
        except (IndexError, ValueError):
            return None
    artist, pictures = read(1), read(2)
    return About(_artist({"artist": artist}),
                 [p for p in pictures if isinstance(p, str)] if isinstance(pictures, list) else [])


def _printed_title(printed: str) -> str:
    """The title from `_TITLE_TEMPLATE`'s JSON, on one line; "" for none."""
    try:
        title = json.loads(printed)
    except ValueError:
        title = printed                 # not JSON: an older yt-dlp's plain text
    if not isinstance(title, str) or title == "NA":
        return ""
    return " ".join(title.split())
# The files yt-dlp writes AFTER the download, under their final names. A Stop
# during these steps left a half MP3 that the next try called "already
# there" (silent-failure hunt, 2026-10-18). The two lines, as yt-dlp prints
# them: `[ExtractAudio] Destination: <path>`, and `[Merger] Merging formats
# into "<path>"`, which writes `<name>.temp.<ext>` first.
_CONVERTING = "[ExtractAudio] Destination: "
_THERE = re.compile(r"^\[download\] (.+) has already been downloaded$")
_RESUMING = re.compile(r"^\[download\] Resuming download at byte (\d+)")
_MERGING = re.compile(r'^\[Merger\] Merging formats into "(.+)"$')
# yt-dlp's repairs after a download ("[FixupM3u8] Fixing MPEG-TS in MP4
# container of "<path>"") write `<name>.temp.<ext>` the same way.
_FIXING = re.compile(r'^\[Fixup\w*\] .* of "(.+)"$')
# An MP3's tags and cover are written the same way, after the MP3 exists:
# `[Metadata] Adding metadata to "<path>"`, `[EmbedThumbnail] ffmpeg: Adding
# thumbnail to "<path>"` (seen 2026-10-24).
_TAGGING = re.compile(r'^\[(?:Metadata|EmbedThumbnail)\] .*Adding \w+ to "(.+)"$')
# Subtitles put into the finished video, the same way (seen 2026-11-01, yt-dlp
# 2026.10.29): `[EmbedSubtitle] Embedding subtitles in "<path>"`.
_EMBEDDING = re.compile(r'^\[EmbedSubtitle\] Embedding subtitles in "(.+)"$')
# The cover is fetched BEFORE the download, as its own file beside it, then
# turned into a .jpg: `[info] Writing video thumbnail 38 to: <name>.webp`.
# A Stop before the end left it in the user's folder.
_THUMBNAIL = re.compile(r"^\[info\] Writing video thumbnail .* to: (.+)$")


class ToolMissing(RuntimeError):
    """A needed program is not installed yet."""


class DownloadFailed(RuntimeError):
    """yt-dlp ran but did not succeed."""


@dataclass(frozen=True)
class Progress:
    percent: str            # "  42.1%"
    speed: float = 0.0      # bytes per second, 0 when unknown
    eta: int | None = None  # seconds left, None when unknown
    part: str = ""          # "picture", "sound", or "" when it cannot be told
    done: int = 0           # bytes of this part so far
    total: int = 0          # its size, 0 when unknown
    estimated: bool = False  # the size is yt-dlp's estimate, not the file's
    format_id: str = ""     # which of yt-dlp's formats is coming down


def _number(text: str) -> float | None:
    """yt-dlp's raw value, or None for its "NA"."""
    try:
        return float(text)
    except ValueError:
        return None


def _progress(parts: list[str]) -> Progress:
    """One progress line, split on tabs, as numbers."""
    parts = parts + [""] * (10 - len(parts))
    speed, eta = _number(parts[2]), _number(parts[3])
    done, total, guess = _number(parts[6]), _number(parts[7]), _number(parts[8])
    # "N/A%" or "Unknown %" when there is no total: a word shown as if it
    # were a measure (round 62). No digit, no percent: the row says "so far".
    percent = parts[1].strip()
    if not any(ch.isdigit() for ch in percent):
        percent = ""
    return Progress(
        percent=percent, speed=speed or 0.0,
        eta=int(eta) if eta is not None else None, part=_part(parts[4], parts[5]),
        done=int(done or 0), total=int(total or guess or 0),
        estimated=not total and bool(guess), format_id=parts[9].strip(),
    )


def _part_sizes(parts: list[str]) -> list[tuple[str, int, bool]]:
    """The sizes line as (format id, bytes, is an estimate), or [] unless both
    parts have a size: a total without one of them would be a false total."""
    parts = parts + [""] * (7 - len(parts))
    sizes = []
    for format_id, exact, guess in (parts[1:4], parts[4:7]):
        size = _number(exact) or _number(guess)
        if not size or format_id.strip() in ("", "NA"):
            return []
        sizes.append((format_id.strip(), int(size), not _number(exact)))
    return sizes


def _whole(progress: Progress, sizes: list[tuple[str, int, bool]]) -> Progress:
    """One part's progress as the whole download's, when both sizes are known.
    Anything else coming down (a subtitle, one file alone) stays as it is."""
    ids = [format_id for format_id, _, _ in sizes]
    if progress.format_id not in ids:
        return progress
    at = ids.index(progress.format_id)
    before = sum(size for _, size, _ in sizes[:at])
    after = sum(size for _, size, _ in sizes[at + 1:])
    # The part's own running total when it has one: truer than the size
    # announced before it started.
    total = before + (progress.total or sizes[at][1]) + after
    done = min(before + progress.done, total)
    return replace(
        progress, percent=f"{100 * done / total:.1f}%", done=done, total=total,
        # yt-dlp's time left is for this part only; the same sum, for both.
        eta=int((total - done) / progress.speed) if progress.speed > 0 else None,
        estimated=progress.estimated or any(guessed for _, _, guessed in sizes),
    )


def _part(vcodec: str, acodec: str) -> str:
    """Which part a download is, from its two codecs -- or "" if unsure.

    Named only when exactly one side is "none". A file carrying both, or a
    codec yt-dlp does not know ("NA"), gets no name: never a guess.
    """
    v, a = vcodec.strip().lower(), acodec.strip().lower()
    unknown = ("", "na", "n/a")
    if v in unknown or a in unknown:
        return ""
    if a == "none" and v != "none":
        return "picture"
    if v == "none" and a != "none":
        return "sound"
    return ""


@dataclass(frozen=True)
class MediaInfo:
    title: str
    uploader: str
    duration: int | None       # seconds
    thumbnail: str | None
    extractor: str
    webpage_url: str
    is_playlist: bool
    entries: int               # 1 for a single video
    # The tallest picture the site offers, or None. The Quality list shows
    # nothing above it: "Me at the zoo" (240p at most) was offered 1080p
    # (the user's decision, 2026-09-26: a list from each video's real sizes).
    max_height: int | None = None
    # The artist yt-dlp writes in an MP3 (FFmpegMetadataPP, read 2026-12-20):
    # a song's artist before the channel. "" for a post of several items.
    artist: str = ""
    # Every picture height the site really has, up to max_height. A smaller
    # choice is offered only if it exists: TikTok's "480p" gave 576p.
    heights: tuple[int, ...] = ()
    # A playlist's videos, each (link, title, seconds) -- only when EVERY
    # item is a link to its own page. Read 2026-10-24: a YouTube playlist's
    # 29 items are `_type: url` with "watch?v=…" links; an Instagram post's
    # 3 items have no page, only a passing file address, and stay one post.
    items: tuple[tuple[str, str, int | None], ...] = ()
    # The video's subtitles (Phase 2 item 7), each (code, name, automatic):
    # the site's real ones, then at most ONE automatic track -- the one in
    # the video's own language (YouTube's "-orig"), never the hundred
    # machine translations listed beside it (read 2026-10-24, the app's own
    # read command). Empty: the card says nothing about subtitles at all.
    subtitles: tuple[tuple[str, str, bool], ...] = ()
    language: str = ""          # the video's own language, when the site says
    # A link to ONE part of a Bilibili video in several parts (`?p=3`):
    # (3, 16), said under the card's title. None for anything else.
    part_of: tuple[int, int] | None = None
    # The parts list could not be read: said on the card, never swallowed
    # (decision 34); the part read stays downloadable.
    parts_problem: str = ""
    # The names the download gives its files, before the ending: the title, or
    # "title 1", "title 2"… for a post of several items (_output_arguments).
    names: tuple[str, ...] = ()
    # Live now, as yt-dlp says: the card then shows how long it records
    # (the user, 2026-12-23).
    live: bool = False


# Not subtitles: YouTube lists a live's chat replay among them (json only).
_NOT_SUBTITLES = ("live_chat",)


def _subtitle_tracks(data: dict) -> tuple[tuple[str, str, bool], ...]:
    def name(code: str, formats: list) -> str:
        named = next((f.get("name") for f in formats or [] if isinstance(f, dict) and f.get("name")), "")
        return named or code
    real = [(code, name(code, formats), False) for code, formats in (data.get("subtitles") or {}).items()
            if code not in _NOT_SUBTITLES and formats]
    auto = [(code, name(code, formats), True) for code, formats in (data.get("automatic_captions") or {}).items()
            if code.endswith("-orig") and formats][:1]
    return tuple(real + auto)


@dataclass(frozen=True)
class About:
    """What a program knows of one file it made: the artist, and the
    addresses of the video's picture, the best one last (as yt-dlp lists
    them). An MP4 gets them only from us (`runners.own_tags`)."""
    artist: str = ""
    pictures: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class DownloadResult:
    files: list[Path]
    log_tail: list[str]
    # Files that were already there and that yt-dlp did NOT rewrite. Without
    # this we would report a success that never happened (bug of 2026-09-20,
    # found again on 2026-09-21 on the path where the user is not asked).
    skipped: list[Path] = field(default_factory=list)
    # Why, when "nothing downloaded" needs more words (as runners.RunResult).
    skip_reason: str = ""
    skip_kind: str = ""         # jobs.Job.skip_kind: what the reason says, in a code word
    about: dict = field(default_factory=dict)      # {file: About}
    note: str = ""              # said on the finished row

    @property
    def nothing_downloaded(self) -> bool:
        return bool(self.skipped) and not (set(self.files) - set(self.skipped))


def find_tool(name: str) -> Path | None:
    """Look in our own `bin/` first, then in the system PATH."""
    for candidate in (BIN_DIR / f"{name}.exe", BIN_DIR / name):
        if candidate.is_file():
            return candidate
    found = shutil.which(name)
    return Path(found) if found else None


def require_ytdlp() -> Path:
    tool = find_tool("yt-dlp")
    if tool is None:
        raise ToolMissing(tr("{tool} is not installed", tool="yt-dlp"))
    return tool


def has_video(path: Path) -> bool | None:
    """Does this file hold a real video track -- not only sound, nor a cover
    picture (ffprobe's `attached_pic`)? An MP4 asked on an audio-only site
    (Bandcamp, Mixcloud) came as sound only and the row said done (round 27
    of the hunt). None when ffprobe cannot answer: then nothing is said."""
    ffmpeg = find_tool("ffmpeg")
    probe = ffmpeg.with_name("ffprobe.exe") if ffmpeg else None
    if probe is None or not probe.is_file() or not path.is_file():
        return None
    try:
        found = subprocess.run(
            [str(probe), "-v", "error", "-select_streams", "v",
             "-show_entries", "stream_disposition=attached_pic", "-of", "csv=p=0", str(path)],
            capture_output=True, text=True, stdin=subprocess.DEVNULL,
            timeout=60, creationflags=_NO_WINDOW)
    except Exception:
        return None
    if found.returncode != 0:
        return None
    return any(line.strip().split(",")[-1] == "0" for line in found.stdout.splitlines() if line.strip())


def _artist(data: dict) -> str:
    """The artist yt-dlp will write, by its own rule: the first of these the
    site gives, several names joined by a comma."""
    for key in ("artist", "artists", "creator", "creators", "uploader", "uploader_id"):
        value = data.get(key)
        if value is not None:
            return ", ".join(map(str, value)) if isinstance(value, (list, tuple)) else str(value)
    return ""


def has_cover(path: Path, kind: str = "v") -> bool | None:
    """Does this MP3 hold a cover picture? Asked to the file itself, with
    ffprobe: yt-dlp runs with --no-warnings, so its log cannot be trusted to
    say a cover failed. None when ffprobe cannot answer -- then nothing is
    said, rather than a guess. On a picture file it says whether ffprobe can
    read it as one (`runners._cover`). ``kind`` "s" asks for a subtitle
    track instead (`subs_note`)."""
    ffmpeg = find_tool("ffmpeg")
    probe = ffmpeg.with_name("ffprobe.exe") if ffmpeg else None
    if probe is None or not probe.is_file() or not path.is_file():
        return None
    try:
        found = subprocess.run(
            [str(probe), "-v", "error", "-select_streams", kind,
             "-show_entries", "stream=index", "-of", "csv=p=0", str(path)],
            capture_output=True, text=True, stdin=subprocess.DEVNULL,
            timeout=60, creationflags=_NO_WINDOW)
    except Exception:
        return None
    if found.returncode != 0:
        return None
    return bool(found.stdout.strip())


def cover_note(files: list[Path]) -> str:
    """The row's sentence when a sound came without its cover (decision 34)."""
    # A WAV holds none: never a word about it (formats.COVER).
    sounds = [f for f in files if f.suffix.lower().lstrip(".") in formats.COVER.intersection(formats.SOUND)]
    bare = [f for f in sounds if has_cover(f) is False]
    if not bare:
        return ""
    if len(sounds) == 1:
        return tr("Saved without a cover picture.")
    return tr_n(len(bare), "{n} of {total} files was saved without a cover picture.",
                "{n} of {total} files were saved without a cover picture.", total=len(sounds))


def subs_note(files: list[Path], subs: str) -> str:
    """The row's sentence when subtitles were asked and did not come (Phase 2
    item 7, decision 34) -- asked to the files, never to yt-dlp's quiet log.
    No cause is given: none is known (decision 38)."""
    videos = [f for f in files if f.suffix.lower().lstrip(".") in formats.VIDEO]
    if subs == "embed":
        bare = [f for f in videos if has_cover(f, "s") is False]
    elif subs == "file":
        # Per video, as "embed" is: a playlist of 5 with 2 subtitle files said
        # nothing of the other 3 (round 34 of the hunt). yt-dlp names each
        # one after its video: "<name>.<language>.srt".
        texts = [f.name for f in files if f.suffix.lower() == ".srt"]
        bare = [f for f in videos if not any(t.startswith(f.stem + ".") for t in texts)]
    else:
        return ""
    if not bare:
        return ""
    # Whole sentences, not one with "without subtitles" slotted in: a
    # translation needs each whole.
    if len(videos) > 1 and len(bare) < len(videos):
        if subs == "embed":
            return tr_n(len(bare), "{n} of {total} videos was saved without subtitles.",
                        "{n} of {total} videos were saved without subtitles.", total=len(videos))
        return tr_n(len(bare), "{n} of {total} videos was saved without the subtitle file.",
                    "{n} of {total} videos were saved without the subtitle file.", total=len(videos))
    return tr("Saved without subtitles.") if subs == "embed" else tr("Saved without the subtitle file.")


def _kbps(path: Path) -> int | None:
    """The sound's bitrate in kbps, read with ffprobe; None when unknown. An
    Opus or an OGG says it for the whole file only (its cover in it)."""
    ffmpeg = find_tool("ffmpeg")
    probe = ffmpeg.with_name("ffprobe.exe") if ffmpeg else None
    if probe is None or not probe.is_file() or not path.is_file():
        return None
    try:
        found = subprocess.run(
            [str(probe), "-v", "error", "-select_streams", "a:0",
             "-show_entries", "stream=bit_rate" if path.suffix.lower() in (".mp3", ".m4a") else "format=bit_rate",
             "-of", "csv=p=0", str(path)],
            capture_output=True, text=True, stdin=subprocess.DEVNULL,
            timeout=60, creationflags=_NO_WINDOW)
        return round(int(found.stdout.strip()) / 1000)
    except Exception:
        return None


def kbps_note(files: list[Path], asked: str) -> str:
    """yt-dlp keeps a site's ready MP3 as it is ("Not converting audio …
    already in target format mp3", seen 2026-10-24 on TikTok and SoundCloud),
    so a kbps asked above it is not what the file holds. Said from the file
    itself, only when it is clearly lower (decision 34)."""
    if not str(asked).isdigit():
        return ""
    for f in files:
        kind = f.suffix.lower().lstrip(".")
        real = _kbps(f) if kind in formats.SOUND and kind not in formats.NO_RATE else None
        if real and real < int(asked) * 0.9:
            if kind == "mp3":
                return tr("Saved at {real} kbps, not {asked}: the site's own MP3, kept as it is.",
                          real=real, asked=asked)
            # The site's own, or a quiet song that needs less: not known which.
            return tr("Saved at {real} kbps, not {asked}.", real=real, asked=asked)
    return ""


def _ffmpeg_arguments() -> list[str]:
    """Tell yt-dlp where ffmpeg is, when it is not beside it."""
    ffmpeg = find_tool("ffmpeg")
    if ffmpeg is None:
        raise ToolMissing(tr("{tool} is not installed", tool="ffmpeg"))
    return ["--ffmpeg-location", str(ffmpeg.parent)]


def _run(command: list[str], timeout: float,
         on_start: Callable[[subprocess.Popen], None] | None = None) -> subprocess.CompletedProcess[str]:
    """Run yt-dlp for a title read: tied to the app, and ended whole.

    Started loose, a read still running when the app closed outlived it and
    wrote its cookie jar back AFTER "Forget when I close" had wiped them; a
    read that timed out ended only the yt-dlp.exe launcher, and the real
    yt-dlp went on (round 5 of the hunt, 2026-10-18). The timeout also
    reached the card as Python's own words, the whole command line with it.
    """
    process = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        stdin=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=children.ytdlp_environment(),
        creationflags=_NO_WINDOW,
    )
    children.bind(process)
    if on_start:
        on_start(process)
    try:
        out, err = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        children.stop_tree(process)
        process.communicate()
        raise DownloadFailed(tr("yt-dlp did not answer within {seconds} seconds.", seconds=int(timeout)))
    return subprocess.CompletedProcess(command, process.returncode, out, err)


def _cookie_arguments(cookie_file: Path | None) -> list[str]:
    """``--cookies FILE``, or nothing at all.

    The path is always the copy Teleloadzai keeps, never the file the user
    picked: yt-dlp writes the cookie jar back into whatever file it is given
    (measured 2026-09-22 -- a 2-line probe file came back with 12 lines), and
    growing somebody's own export behind his back is not ours to do.
    """
    if cookie_file is None:
        return []
    return ["--cookies", str(cookie_file)]


# ---- The card's reading, reused by its download (the user, 2026-11-21) ----
# Measured that day: from pressing Download to the bar moving, 5 s on YouTube
# and 6-7 s on Bilibili, because yt-dlp read the link a second time; from the
# card's own reading (--load-info-json) 0.9-1 s. The reading names the files
# yt-dlp downloads from, and those links expire (YouTube's after hours), so
# it is kept READ_KEEP only, used once, and a download it starts that fails
# on an expired link reads the link again by itself (_EXPIRED). It may hold
# the user's cookies (not seen on YouTube or Bilibili, 2026-11-21 -- kept
# carefully anyway, docs/BELIEFS.md): memory only,
# written for one run into the private cookie folder (cookies.RUN_DIR,
# emptied at every start and close) and deleted after -- never logged.
READ_KEEP = 20 * 60
_READS_KEPT = 10
_reads: dict[str, tuple[float, tuple, str]] = {}
_reads_lock = threading.Lock()
_EXPIRED = re.compile(r"HTTP Error (403|404|410)")


def _keep_read(url: str, key: tuple, raw: str) -> None:
    with _reads_lock:
        _reads[url] = (time.monotonic(), key, raw)
        for old in sorted(_reads, key=lambda u: _reads[u][0])[:-_READS_KEPT]:
            del _reads[old]


def _take_read(url: str, key: tuple) -> str | None:
    """The card's reading of this link, if fresh and read with the same
    cookies and log-in (another log-in can offer other sizes); used once."""
    with _reads_lock:
        kept = _reads.pop(url, None)
    if kept and kept[1] == key and time.monotonic() - kept[0] < READ_KEEP:
        return kept[2]
    return None


def kept_name(url: str, key: tuple) -> tuple[str, str]:
    """(yt-dlp's own title, the video's id on its site) in the reading the
    download will reuse; "" when there is none (a Bilibili language part taken
    out, as `download` does). The id tells one video behind two links (a new
    "Share" link each time). None for a page yt-dlp has no reader for: its id
    is only the file's name there, "video" for many."""
    from .detect import for_program
    with _reads_lock:
        kept = _reads.get(for_program(url, "yt-dlp"))
    if not kept or kept[1] != key or time.monotonic() - kept[0] >= READ_KEEP:
        return "", ""
    try:
        data = json.loads(kept[2])
        reader, number = str(data.get("extractor_key") or ""), str(data.get("id") or "")
        known = reader and number and not reader.lower().startswith(("generic", "html5"))
        return str(data.get("title") or ""), f"{reader}:{number}" if known else ""
    except (ValueError, AttributeError):
        return "", ""


def file_stem(title: str, room: int | None = None) -> str:
    """The name yt-dlp will give the file of this title (its own rule for
    Windows, `sanitize_filename`): "Intro: part 1?" -> "Intro： part 1". Ours
    ("_", dialogs.safe_filename) named a file that never existed, and "Download
    again" on a second video of the title replaced the first (audit of
    2026-12-22). ``room``: where the title is cut (%(title).NB), before."""
    title = re.sub(MEDIA_ENDING, "", title or "")
    if room is not None:
        title = title.encode("utf-8")[:room].decode("utf-8", "ignore")

    def allowed(char: str) -> str:
        if char == "\n":
            return "\0 "
        if char in '"*:<>?|/\\':
            return {"/": "\u29f8", "\\": "\u29f9"}.get(char, chr(ord(char) + 0xFEE0))
        return "" if ord(char) < 32 or ord(char) == 127 else char

    title = re.sub(r"[0-9]+(?::[0-9]+)+", lambda time_: time_.group(0).replace(":", "_"), title)
    name = "".join(map(allowed, title))
    name = re.sub(r"(\0.)(?:(?=\1)..)+", r"\1", name)
    strip = r"(?:\0.|[ _-])*"
    return re.sub(f"^\0.{strip}|{strip}\0.$", "", name).replace("\0", "") or "_"


def probe(url: str, timeout: float = 60.0, cookie_file: Path | None = None,
          keep_key: tuple | None = None, list_parts: bool = True,
          on_start: Callable[[subprocess.Popen], None] | None = None) -> MediaInfo:
    """Read the title, duration and thumbnail of a link. Downloads nothing.

    The cookies matter here too: without them a private post has no title to
    read, and the user would see "(no title)" with no idea why. With
    ``keep_key`` a one-video answer is kept for its download (_keep_read).
    """
    from .detect import for_program
    url = for_program(url, "yt-dlp")        # a Bilibili language part (decision 41)
    tool = require_ytdlp()
    command = [
        str(tool),
        "--dump-single-json",
        "--flat-playlist",       # do not open every video of a playlist
        # The same as the download, so "N items" means what the download
        # gets: a YouTube video opened from a list is one video, while an
        # Instagram post with 3 videos stays 3 -- yt-dlp ignores this there
        # and downloads all 3 (seen 2026-09-27, "Downloading 3 items of 3").
        "--no-playlist",
        # yt-dlp writes in the code page Windows gives old programs. On this
        # PC that is GBK (Chinese) while Windows itself speaks French, so a
        # French error came through as "n¡¯a pu ¨ºtre"
        # and we showed "n??a pu ??tre". Proven 2026-09-23: PYTHONUTF8 and
        # PYTHONIOENCODING change nothing; yt-dlp's own option does.
        "--encoding", "utf-8",
        "--no-warnings",
        "--no-colors",
        # The download's own MP4 rule: the answer's "height" is then what
        # "Best" will really give (see _MP4_BEST) -- its sort too.
        "-f", _MP4_BEST, "-S", f"res,{MP4_SORT}",
        *_cookie_arguments(cookie_file),
        url,
    ]
    finished = _run(command, timeout, on_start)
    if finished.returncode != 0:
        raise _tool_said(finished.stderr)

    data = json.loads(finished.stdout)
    entries = data.get("entries")
    is_playlist = isinstance(entries, list)
    # A Bilibili video in several parts read with --no-playlist is its part 1
    # ALONE -- the other 15 were never offered (seen 2026-11-21,
    # BV1ys411472E, 16 parts). yt-dlp marks such a video "<id>_p<n>"; a
    # single one has no "_p" (BV1Gsnj6XE9M). Its parts, then: one quick list.
    part = _PART_ID.search(str(data.get("id") or ""))
    part_of, parts_problem = None, ""
    # Not for a row of the card, already one part: 16 parts read 16 lists.
    if part and list_parts and not is_playlist and data.get("extractor_key") == "BiliBili":
        try:
            title, links = _parts(tool, url, cookie_file, timeout)
        except Exception as exc:        # the part read stays downloadable
            parts_problem = tr("This video has several parts, but their list could not be read: {why}", why=exc)
        else:
            if not _asks_one_part(url) and len(links) > 1:
                # The series itself: the several-videos card, one row per
                # part. Names come later, as a playlist's titles do.
                return MediaInfo(
                    title=title or data.get("title") or tr("(no title)"),
                    uploader=data.get("uploader") or "", duration=None,
                    thumbnail=data.get("thumbnail"),
                    extractor=data.get("extractor_key") or "",
                    webpage_url=data.get("webpage_url") or url,
                    is_playlist=True, entries=len(links),
                    items=tuple((link, "", None) for link in links))
            part_of = (int(part.group(1)), len(links))
    # Not a live's: yt-dlp adds the date to a live's title at each reading,
    # so a reused one gave the date twice in the file's name (2026-12-22).
    if keep_key is not None and not is_playlist and not data.get("is_live"):
        _keep_read(url, keep_key, finished.stdout)
    # Heights of the formats that carry a picture (seen 2026-09-26: YouTube
    # "Me at the zoo" 144/240, TikTok 576/720, Bilibili up to 1080).
    heights = sorted({f.get("height") for f in data.get("formats") or []
                      if isinstance(f.get("height"), int) and f.get("vcodec") != "none"})
    # What "Best" delivers: the height of the format the rule picked. Not the
    # tallest listed -- TikTok lists 720p, the rule gives 576p.
    picked = data.get("height") if isinstance(data.get("height"), int) else None
    items: tuple[tuple[str, str, int | None], ...] = ()
    if is_playlist and entries and all(
            isinstance(e, dict) and e.get("_type") == "url"
            and str(e.get("url") or "").startswith("http") for e in entries):
        items = tuple((e["url"], e.get("title") or "", e.get("duration")) for e in entries)

    return MediaInfo(
        title=data.get("title") or tr("(no title)"),
        uploader=data.get("uploader") or data.get("channel") or "",
        artist="" if is_playlist else _artist(data),
        duration=data.get("duration"),
        thumbnail=data.get("thumbnail"),
        extractor=data.get("extractor_key") or data.get("extractor") or "",
        webpage_url=data.get("webpage_url") or url,
        is_playlist=is_playlist,
        entries=len(entries) if is_playlist else 1,
        max_height=picked,
        heights=tuple(h for h in heights if picked is None or h <= picked),
        items=items,
        subtitles=() if is_playlist else _subtitle_tracks(data),
        language=data.get("language") or "",
        part_of=part_of,
        parts_problem=parts_problem,
        names=tuple(f"{e['title']} {n}" for n, e in enumerate(entries, 1)
                    if isinstance(e, dict) and e.get("title")) if is_playlist
        else (data["title"],) if data.get("title") else (),
        live=not is_playlist and data.get("is_live") is True,
    )


_PART_ID = re.compile(r"_p(\d+)$")


def _asks_one_part(url: str) -> bool:
    """A link naming its part (`?p=3`): that part alone, as yt-dlp gives it."""
    from urllib.parse import parse_qs, urlsplit
    return bool(parse_qs(urlsplit(url).query).get("p"))


def _parts(tool: Path, url: str, cookie_file: Path | None,
           timeout: float) -> tuple[str, list[str]]:
    """A Bilibili video's parts: the series' name and each part's own link
    (`…?p=3`). The quick list carries no names (read 2026-11-21: each entry
    is only `_type`, `url`, `ie_key`); the card reads them after. Asked
    without `p=`: with it, yt-dlp listed 0 parts (seen 2026-11-21)."""
    from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
    split = urlsplit(url)
    url = urlunsplit(split._replace(query=urlencode(
        [(k, v) for k, v in parse_qsl(split.query) if k != "p"])))
    finished = _run([str(tool), "--dump-single-json", "--flat-playlist", "--yes-playlist",
                     "--encoding", "utf-8", "--no-warnings", "--no-colors",
                     *_cookie_arguments(cookie_file), url], timeout)
    if finished.returncode != 0:
        raise _tool_said(finished.stderr)
    data = json.loads(finished.stdout)
    links = [str(e.get("url")) for e in data.get("entries") or []
             if isinstance(e, dict) and str(e.get("url") or "").startswith("http")]
    return data.get("title") or "", links


# What the quality dropdown offers. "best" is always first and is the default.
AUDIO_QUALITIES = ("best", "320", "192", "128")     # kbps
VIDEO_QUALITIES = ("best", "1080", "720", "480", "360")   # max height


# The MP4 rule for "Best" -- shared by the download AND the title read, so
# the Quality list names what the download will really pick. They differed:
# TikTok lists a 720p version, this rule (a real .mp4 first) picks 576p, and
# the list said "Best (720p)" over a 1024x576 file; "480p" gave the same
# 576p file (both measured 2026-09-27, ffprobe, 18,277,961 bytes).
#
# The HEIGHT comes first, and .mp4 only between files of the same height
# (`MP4_SORT`): with the user's cookies YouTube offers its 4K as .webm only,
# and the old rule ("a .mp4 picture first") gave H.264 1080p instead of VP9
# 2160p (seen 2026-11-17 by the quality check). The picture and sound are
# joined into an .mp4 either way (--merge-output-format). A READY file (one
# with its sound, Archive.org) must still be a real .mp4: `best[ext=mp4]`.
# Probed the same day on the 20 test sites without cookies: every pick the
# same as before, for "Best" and for 1440p; with cookies, YouTube 137 -> 313.
_REAL = "[ext!=jpg][ext!=png][ext!=webp][ext!=mhtml]"
_MP4_BEST = (f"bestvideo{_REAL}+bestaudio[ext=m4a]/bestvideo{_REAL}+bestaudio/"
             f"best[ext=mp4]{_REAL}/best{_REAL}")
MP4_SORT = "ext:mp4:m4a"         # after the height, in every MP4 -S


# In MP3 mode, yt-dlp first fetches a step file named like the final one,
# "Title.mp4", then makes "Title.mp3" from it and deletes it. When the user
# already had "Title.mp4" -- the MP4 of the same video -- yt-dlp took HIS file
# as the step, and deleted it; the row said "already there" (round 9 of the
# hunt, real yt-dlp: clip.mp4 47,317 B, gone after the MP3 run). So the run's
# names carry a tag of their own, ".tlz<6 hex>", removed once the MP3 exists.
# The same for a video in another format than MP4 (2026-12-28): its MP4 is only
# a step, made into the format asked (`_converted`).
_TAG = re.compile(r"\.tlz[0-9a-f]{6}")


def untagged(name: str, tag: str = "") -> str:
    """A file name without this run's MP3 tag -- the LAST one, which is the
    run's: a title of its own containing ".tlz" + 6 hex keeps it (round 10)."""
    if tag:
        head, found, rest = name.rpartition(tag)
        return head + rest if found else name
    found = list(_TAG.finditer(name))
    return name[:found[-1].start()] + name[found[-1].end():] if found else name


def _output_arguments(
    mode: str, out_dir: Path, quality: str = "best", out_path: Path | None = None,
    tag: str = "", prefer: str = "", copy: int = 1, fmt: str = "",
) -> list[str]:
    """Build the yt-dlp options for the chosen format and quality.

    ``out_path`` is an exact file the user picked in the "Save as" window.
    Its extension is dropped and left to yt-dlp, so extracting audio cannot
    produce ``name.mp3.mp3``.
    """
    # A post of several items (an Instagram post of 3 videos) is downloaded
    # whole, even with --no-playlist: each item gets its number, " 1", " 2"…,
    # and a single video none. Without it the 3 videos shared ONE name: with
    # "Save as" each overwrote the last (the user got video 3), without it
    # videos 2 and 3 were skipped as already there (he got video 1) -- and
    # the row said "done" (seen 2026-09-27).
    number = "%(playlist_index& {}|)s"
    # In -o, yt-dlp puts Windows' own values in place of "$PATH" or "${OS}":
    # "${OS} guide" was saved as "Windows_NT guide" (seen 2026-12-23). "$$"
    # does not stop it, and a "%" of ours broke "100%" at the end of a name:
    # so each "$" is itself a value, set here for yt-dlp alone to read. And
    # so is each "'": after one, Windows' rule leaves the rest as it is, and
    # "Here's how I made $1" kept our own "${TLZ_D}" (hunt of 2026-12-23).
    os.environ["TLZ_D"], os.environ["TLZ_Q"] = "$", "'"
    as_text = lambda text: str(text).replace("%", "%%").replace("$", "${TLZ_D}").replace("'", "${TLZ_Q}")
    if out_path is not None:
        # The user's name is never cut (Windows asked about that one); one
        # that leaves no room for yt-dlp's endings is said in words.
        if units(str(out_path.with_suffix(""))) + NAME_ENDING > PATH_LIMIT:
            raise PathTooLong(tr(NAME_TOO_LONG))
        # The user's name is text, not a template: a "%" in it is doubled.
        target = as_text(out_path.with_suffix("")) + number + tag + ".%(ext)s"
        tidy: list[str] = []
    else:
        folder = as_text(out_dir)
        # The title is cut to what the folder leaves under Windows' 260
        # characters, in BYTES (`.NB`): a character never takes more UTF-16
        # units than UTF-8 bytes, and whole characters only (probed
        # 2026-10-24: "源世纪…" at 10 -> 9 bytes, "abc😍" at 5 -> "abc").
        # Not yt-dlp's --trim-filenames: with a dot in the title ("Mr. Smith
        # v1.2 …") it left a 54-character name whole.
        room = name_room(out_dir)
        # "name (2)": another link's video already has the name (jobs).
        again = f" ({copy})" if copy > 1 else ""
        target = str(Path(folder) / f"%(title).{room}B{number}{again}{tag}.%(ext)s")
        # yt-dlp names the file from the title: "… VIDEO.mp4" came out
        # "… VIDEO.mp4.mp4". Its own option drops that ending first.
        tidy = ["--replace-in-metadata", "title", MEDIA_ENDING, ""]

    if mode == "mp3":
        # yt-dlp: 0 = best variable bitrate, or a fixed rate like "192K".
        kind = formats.ending(mode, fmt)
        audio_quality = (formats.BEST_RATE.get(kind, "") + "K" if kind in formats.BEST_RATE else "0"
                         ) if quality == "best" or kind in formats.NO_RATE else f"{quality}K"
        # The site's sound already in this format first: it is then kept as it
        # is, where another one would be compressed a second time.
        own = {"m4a": "bestaudio[ext=m4a][format_id!=audio]/", "opus": "bestaudio[acodec=opus][format_id!=audio]/",
               "ogg": "bestaudio[acodec=vorbis][format_id!=audio]/"}.get(kind, "")
        return [
            *tidy,
            # Never TikTok's "audio" format: it is the post's MUSIC, not its
            # sound. Seen 2026-10-24 on a "Believer" post: "audio" = 30 s of
            # the song, the video's own sound = 204 s -- the MP3 was the song
            # clip, and the row said done. Its only mark is that id; where
            # another site's sound-only format has it, the video's own sound
            # is taken instead (right, only bigger).
            "-f", f"{own}bestaudio[format_id!=audio]/best",
            "-x",
            "--audio-format", "vorbis" if kind == "ogg" else kind,
            "--audio-quality", audio_quality,
            # 24 bits of a compressed sound made a FLAC bigger than the WAV
            # (79 / 70 MB, 2026-12-28).
            *(["--postprocessor-args", "ExtractAudio:-sample_fmt s16"] if kind == "flac" else []),
            # The title, artist and date, and the video's picture as the
            # cover (Phase 2 item 5). Probed 2026-10-24, yt-dlp 2026.10.21,
            # "Me at the zoo": title / artist "jawed" / date 2005 and a
            # 480x360 cover, written as ID3v2.3, the version Windows reads;
            # without these, no tag at all. JPG, not yt-dlp's PNG: the
            # cover cost 25 KB instead of 205 KB. A link with no picture
            # still ends well, with its tags and no cover.
            "--embed-metadata",
            # Not in a WAV: yt-dlp ends in an error there (2026-12-28).
            *(["--embed-thumbnail", "--convert-thumbnails", "jpg"] if kind in formats.COVER else []),
            "-o", target,
        ]

    if mode == "mp4":
        # Never a picture. Weibo lists a 320x180 preview strip (`scrubber_hd`,
        # ext jpg, no codec) among its videos; asked for 360p, the old rule
        # downloaded that .jpg and the job said "done" (seen 2026-09-26).
        # Filtered by extension, not by codec: Archive.org's real videos
        # have no known codec either.
        real = "[ext!=jpg][ext!=png][ext!=webp][ext!=mhtml]"
        # "MP4" means an .mp4 file. Picture + sound fetched apart are joined
        # into one (--merge-output-format); but a site that serves READY
        # files (Archive.org) was answered with whatever file fit the height:
        # MP4 at 360p gave Cops1922's 300p .ogv (seen 2026-09-26). A ready
        # file must be a real .mp4; a picture joined to its sound may come in
        # any container, the height first (see _MP4_BEST, 2026-11-17).
        # What the format asked can hold as it is comes first AT THE SAME
        # HEIGHT, so nothing is converted when the site has it: a WebM takes
        # VP9 or AV1 with Opus, a MOV or an AVI takes H.264 -- and no HDR,
        # which an 8-bit copy would spoil. An MKV holds all, as the MP4.
        rest = {"webm": "hdr,vcodec,ext:webm:webm", "mov": f"hdr:sdr,vcodec:h264,{MP4_SORT}",
                "avi": f"hdr:sdr,vcodec:h264,{MP4_SORT}"}.get(fmt, MP4_SORT)
        if quality == "best":
            selector = _MP4_BEST
            sort = ["-S", f"res,{rest}"]
        else:
            # The best not taller than the chosen height; when there is none,
            # `-S res:N` makes the last "best" the CLOSEST above -- Weibo at
            # 360 now gives its 720p video, not its 1080p. Measured the same
            # day: YouTube picks exactly the formats it picked before.
            selector = (
                f"bestvideo[height<={quality}]{real}+bestaudio[ext=m4a]/"
                f"bestvideo[height<={quality}]{real}+bestaudio/"
                f"best[height<={quality}][ext=mp4]{real}/best[ext=mp4]{real}/"
                f"best[height<={quality}]{real}/best{real}"
            )
            sort = ["-S", f"res:{quality},{rest}"]
        if fmt == "webm":
            selector = selector.replace("[ext=m4a]", "[ext=webm]").replace("[ext=mp4]", "[ext=webm]")
        if prefer:
            # A codec to prefer AT THE SAME HEIGHT (the sign list signs.json, the
            # reviewed download test): the height is sorted first, so it is
            # never lowered. Probed 2026-11-16 on Bilibili BV1Gsnj6XE9M, yt-dlp
            # 2026.11.14: "res,vcodec" -> AV1 100026, ":h265" -> HEVC 30077,
            # ":h264" -> H.264 30080, all 1080p; "res:720,vcodec:h264" -> 720p.
            height, rest = sort[1].split(",", 1)
            sort = ["-S", f"{height},vcodec:{prefer},{rest}"]
        return [
            *tidy,
            "-f", selector,
            *sort,
            "--merge-output-format", "mp4",
            "-o", target,
        ]

    raise ValueError(f"unknown mode: {mode!r}")


# A subtitle track's code as yt-dlp lists it ("en", "pt-BR", "zh-Hans",
# "en-orig"): anything else is refused, never handed to yt-dlp.
SUB_LANG = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,31}")


def _subtitle_arguments(mode: str, subs: str, lang: str) -> list[str]:
    """yt-dlp's options for the Subtitles row (Phase 2 item 7). Probed
    2026-10-25 on "Me at the zoo", yt-dlp 2026.10.21: "--embed-subs" alone
    writes `<name>.en.vtt`, puts it in the MP4 as a mov_text track (ffprobe:
    "2,mov_text,subtitle,eng") and deletes the .vtt -- only the MP4 is left.
    With --write-subs as well it would KEEP the file (seen 2026-10-24), so
    "In the video" never gets it. "--sub-langs" is a pattern, matched whole:
    the code goes in escaped. An automatic track ("-orig") needs
    --write-auto-subs, or yt-dlp asks for it and writes nothing."""
    if mode != "mp4" or subs not in ("embed", "file") or not SUB_LANG.fullmatch(lang or ""):
        return []
    auto = ["--write-auto-subs"] if lang.endswith("-orig") else []
    if subs == "embed":
        return ["--embed-subs", "--sub-langs", re.escape(lang), *auto]
    return ["--write-subs", *auto, "--sub-langs", re.escape(lang), "--convert-subs", "srt"]


# "[info] Writing video subtitles to: C:\...\name.en.vtt" -- written BEFORE
# the video (probed 2026-10-25): a Stop then must know its name to remove it.
_SUBTITLE_FILE = "[info] Writing video subtitles to: "
_SUBTITLES = (".vtt", ".srt", ".ass", ".ssa", ".ttml", ".dfxp", ".srv1", ".srv2", ".srv3", ".json3", ".lrc")


def _only_chosen_name(out_path: Path | None) -> bool:
    """May this run replace files? Only the one Windows asked about.

    "Save as" asked about "name.mp4"; the items of a post are written as
    "name 1.mp4", "name 2.mp4"…, which nobody asked about. yt-dlp's
    --force-overwrites is all or nothing, so it is given only when no such
    numbered file is there: then it can only ever replace the chosen one.
    Otherwise nothing is replaced and the row says "already there", with
    "Download again" (decision 24).
    """
    if out_path is None:
        return False
    stem = out_path.with_suffix("").name
    numbered = re.compile(re.escape(stem) + r" \d+\.[^.]+", re.IGNORECASE)
    try:
        return not any(numbered.fullmatch(p.name) for p in out_path.parent.iterdir())
    except OSError:
        return True             # no folder yet: nothing there to replace


def aside_name(path: Path) -> Path:
    return path.with_name(f"{path.stem}.tlzold{path.suffix}")


def _set_aside(paths: list[Path]) -> list[Path]:
    """Keep the files a run will replace until the new ones are here. yt-dlp's
    --force-overwrites deletes them BEFORE it downloads: "Download again",
    then Stop or a lost connection, and the user's video was gone with nothing
    in its place (hunt of 2026-12-23)."""
    moved: list[Path] = []
    for path in dict.fromkeys(paths):
        try:
            if not path.is_file():
                continue
            if not os.access(path, os.W_OK):
                raise PermissionError
            # Over an older copy Windows kept us from removing: a crash's own
            # is given back at the start, before any run (jobs.load).
            os.replace(path, aside_name(path))
            moved.append(path)
        except PermissionError:
            give_back(moved)
            raise DownloadFailed(held_sentence(path)) from None
        except OSError:
            continue                    # as before: yt-dlp replaces it itself
    return moved


def give_back(paths: list[Path], made: list[Path] = ()) -> list[Path]:
    """The run has ended: the old file goes where its new one came (``made``),
    and takes its name back everywhere else. Returns those Windows refused:
    the next start tries again (jobs.load)."""
    for path in paths:
        old = aside_name(path)
        for attempt in range(5):
            try:
                if not old.is_file():
                    break
                if path in made and path.is_file():
                    old.unlink()
                else:
                    os.replace(old, path)
                break
            except OSError:             # an antivirus reading it: a moment
                time.sleep(0.4)
    return [path for path in paths if aside_name(path).is_file()]


def _made_by_this_run(path: Path, started_at: float) -> bool:
    """Not there yet (yt-dlp is about to write it), or written since the run
    began. A file older than the run is the user's: a Stop never takes it."""
    try:
        return path.stat().st_mtime >= started_at
    except FileNotFoundError:
        return True
    except OSError:
        return False


def download(
    url: str,
    mode: str,
    out_dir: Path,
    on_progress: Callable[[Progress], None] | None = None,
    playlist: bool = False,
    quality: str = "best",
    on_start: Callable[[subprocess.Popen], None] | None = None,
    out_path: Path | None = None,
    force: bool = False,
    cookie_file: Path | None = None,
    on_step: Callable[[str], None] | None = None,
    on_destination: Callable[[Path], None] | None = None,
    on_writing: Callable[[Path], None] | None = None,
    on_final: Callable[[Path], None] | None = None,
    on_live: Callable[[], None] | None = None,
    on_title: Callable[[str], None] | None = None,
    subs: str = "",
    sub_lang: str = "",
    on_line: Callable[[str], None] | None = None,
    job_id: str = "",
    prefer_codec: str = "",
    reuse_key: tuple | None = None,
    copy: int = 1,
    on_made: Callable[[Path], None] | None = None,
    on_total: Callable[[str, int], None] | None = None,
    totals: dict[str, int] | None = None,
    restarted: bool = False,
    replaces: list[Path] | None = (),
    fmt: str = "",
    stopped: Callable[[], bool] = lambda: False,
) -> DownloadResult:
    """Download one link as a sound or a video, reporting progress line by line.

    ``fmt``: the format asked ("mkv", "flac"…), "" for MP3 / MP4 (formats.py).

    ``on_start`` receives the running process, so the caller can stop it
    when the user cancels the job.

    ``out_path`` is the exact file chosen in the "Save as" window. Windows
    already asked the user about replacing it, so we force the overwrite --
    otherwise yt-dlp would silently skip and we would report a success that
    did not happen.

    ``replaces``: the files "Download again" was pressed on.

    ``totals``: the size each file announced at an earlier try. Another size
    now is another file: half of one would be glued to half of the other.
    """
    asked = dict(locals())                  # to start again from the link (_EXPIRED)
    from .detect import for_program
    fixed = for_program(url, "yt-dlp")      # a Bilibili language part (decision 41)
    if fixed != url:
        if on_line:
            on_line(tr("{app}: link given to yt-dlp without its language part, "
                       "which yt-dlp cannot read yet: {url}", url=fixed))
        url = fixed
    tool = require_ytdlp()
    # Written in, not only made: yt-dlp writes straight into it, and a refused
    # folder came back as its own words (round 37 of the hunt).
    make_writable_folder(out_dir)
    # The card's reading instead of a second one (_take_read): never for a
    # playlist, whose reading listed its videos without reading them.
    saved = _take_read(url, reuse_key) if reuse_key is not None and not playlist else None
    # One tag per download, kept by its Retry / Continue (`job_id`, the same
    # row): a new random tag each run never found the old `.part`, so an MP3
    # cut off by closing started from zero and left that piece behind (hunt
    # of 2026-10-31).
    # Its format counts: the same row tried again in another one must not take
    # up pieces chosen for the first.
    seed = hashlib.sha1((job_id + fmt).encode()).hexdigest() if job_id else uuid.uuid4().hex
    tag = f".tlz{seed[:6]}" if mode == "mp3" or fmt else ""
    if mode == "mp3" and job_id:
        _drop_half_sounds(out_dir, tag, formats.ending(mode, fmt))
    # The arguments that can fail (FFmpeg missing, a name too long) come
    # BEFORE the reading is written: after, that file -- cookies maybe --
    # stayed behind (silent-failure hunt, 2026-11-22).
    ffmpeg_arguments = _ffmpeg_arguments()
    output_arguments = _output_arguments(mode, out_dir, quality, out_path, tag, prefer_codec, copy, fmt)
    info_file = None
    if saved:
        info_file = cookies.RUN_DIR / f"{uuid.uuid4().hex}.json"
        try:
            cookies.RUN_DIR.mkdir(parents=True, exist_ok=True)
            info_file.write_text(saved, encoding="utf-8")
        except OSError as problem:          # said; the link is read as before
            if on_line:
                on_line(tr("{app}: the card's reading could not be used ({why}); reading the link again.",
                           why=problem.strerror or problem))
            # A half-written copy (a full disk) stayed until the app closed:
            # it may hold cookies (round 53 of the hunt).
            try:
                info_file.unlink(missing_ok=True)
            except OSError:
                pass                        # swept at close and at start
            info_file = None

    replacing = force or _only_chosen_name(out_path)
    command = [
        str(tool),
        "--newline",
        "--no-colors",
        # yt-dlp writes in the code page Windows gives old programs. On this
        # PC that is GBK (Chinese) while Windows itself speaks French, so a
        # French error came through as "n¡¯a pu ¨ºtre"
        # and we showed "n??a pu ??tre". Proven 2026-09-23: PYTHONUTF8 and
        # PYTHONIOENCODING change nothing; yt-dlp's own option does.
        "--encoding", "utf-8",
        "--no-warnings",
        "--progress", "--progress-template", _PROGRESS_TEMPLATE,
        "--print", _FILE_TEMPLATE,
        "--print", _LIVE_TEMPLATE,
        "--print", _TITLE_TEMPLATE,
        "--print", _SIZES_TEMPLATE,
        *(["--print", _ABOUT_TEMPLATE] if mode == "mp4" else []),
        # `--print` turns quiet mode on, and quiet mode hides "[Merger]" and
        # "[ExtractAudio]" -- the only signs of the step after the download.
        # Probed on this exact command, 2026-09-25: steps seen [] without
        # this flag, ["joining picture and sound"] with it, and the final
        # file still reported either way.
        "--no-quiet",
        *(["--yes-playlist"] if playlist else ["--no-playlist"]),
        *(["--force-overwrites"] if replacing else []),
        *_cookie_arguments(cookie_file),
        *ffmpeg_arguments,
        *output_arguments,
        *_subtitle_arguments(mode, subs, sub_lang),
        # 4 pieces at once on a site that sends its video in pieces (HLS,
        # DASH): Dailymotion 1.5-2.0 -> 3.9 MB/s, TED 2.1-3.5 -> 4.1 MB/s,
        # measured 2026-11-21; YouTube and Bilibili send one file -- no
        # change there (the same run, both ways).
        "--concurrent-fragments", "4",
        # A piece that never comes: yt-dlp's own choice is to go on without it
        # and leave an .mp4 with a hole under its final name; Retry then said
        # "already there" (audit of 2026-12-22, seen). A live stream is not
        # concerned: FFmpeg records it.
        "--abort-on-unavailable-fragments",
        *(["--load-info-json", str(info_file)] if info_file else [url]),
    ]
    aside: list[Path] = []
    made: list[Path] = []
    try:
        # A run with a tag writes under names of its own. None: started again
        # by itself, the first call holds them.
        if replacing and not tag and replaces is not None:
            aside = _set_aside([*replaces, *([out_path.with_suffix(".mp4")] if out_path else [])])
        result = _run_download(command, asked, info_file, mode, tag, out_path, force, subs, sub_lang,
                               on_progress, on_start, on_step, on_destination, on_writing, on_final,
                               on_live, on_title, on_line, on_made, on_total, totals or {})
        made = result.files
        return result
    except DownloadFailed as problem:
        made = getattr(problem, "saved", [])     # those of a list that came whole
        raise
    finally:
        for held in give_back(aside, made):
            if on_line:
                on_line(tr("{app}: another program holds “{new}”, your old copy of “{old}”. "
                           "It is put right at the next start.", new=aside_name(held).name, old=held.name))
        if info_file is not None:
            try:
                info_file.unlink(missing_ok=True)
            except OSError:
                pass                        # cookies.RUN_DIR is emptied at start and close


def _drop_half_sounds(folder: Path, tag: str, kind: str) -> None:
    """The sound this same row was making when it was cut off: yt-dlp takes an
    .mp3 that is there for a finished one, and 440 s of 2400 were "Done"
    (audit of 2026-12-22, round 6). Half made = its source is still beside it
    (yt-dlp removes the source after); only names with this row's own tag."""
    try:
        names = [p for p in folder.glob(f"*{tag}*") if p.is_file()]
        for made in names:
            # Never the source itself: an M4A may be both (kept as it is).
            if made.name.endswith(f"{tag}.{kind}") and any(
                    p != made and p.stem == made.stem and p.suffix.lower() in _SOUND_SOURCES for p in names):
                made.unlink()
    except OSError as problem:
        raise DownloadFailed(tr(
            "The unfinished pieces of the last try could not be removed ({why}): {name}. "
            "Try again in a moment.", why=problem.strerror or problem, name=folder.name)) from problem


_SOUND_SOURCES = (".mp4", ".m4a", ".webm", ".mkv", ".opus", ".ogg", ".aac", ".flac", ".wav", ".flv",
                  ".ts", ".mov", ".3gp", ".mka", ".m4v", ".avi", ".ac3", ".eac3", ".unknown_video")


def drop_cut_pieces(destinations: list[Path]) -> None:
    """Remove what a cut-off run left of a video that comes in PIECES (HLS,
    DASH: yt-dlp keeps "<name>.ytdl" beside the ".part"), so that the next run
    starts it from zero. Only names yt-dlp announced for this same download.

    Seen 2026-12-22, yt-dlp 2026.12.18 alone, on 127.0.0.1: taken up again, 14
    of 40 lost pieces and yt-dlp still ended well (4 pieces at once: the number
    it writes down is of pieces finished, not of pieces in the file); with
    --force-overwrites ("Save as"), 40 of 40 had the new video added after the
    old half. The row said "Done". One-file downloads resume well: not touched."""
    for dest in destinations:
        note = dest.with_name(dest.name + ".ytdl")
        try:
            if not note.is_file():
                continue
            # The note last: refused before it, the next try finds it again.
            for piece in (*dest.parent.glob(glob.escape(dest.name) + ".part-Frag*"),
                          dest.with_name(dest.name + ".part"), note):
                piece.unlink(missing_ok=True)
        except OSError as problem:
            raise DownloadFailed(tr(
                "The unfinished pieces of the last try could not be removed ({why}): {name}. "
                "Try again in a moment.", why=problem.strerror or problem, name=dest.name)) from problem


def _drop_other_file(folder: Path, names: dict[str, int], size: int, since: float) -> None:
    """The half file of an earlier try, once the site gives another file under
    the same address (yt-dlp takes it up without a word): the ".part" whose
    size it announced, among the names this row wrote -- or the file itself,
    ended by this run before it could be stopped (`since`)."""
    for name in names:
        part = folder / f"{name}.part"
        if not part.is_file() and (folder / name).is_file() and (folder / name).stat().st_mtime >= since:
            part = folder / name
        for wait in (0.3, 1.0, 2.0, None):      # the stopped program lets go of it
            try:
                if part.is_file() and part.stat().st_size >= size:
                    part.unlink()
                break
            except OSError as problem:
                if wait is None:
                    raise DownloadFailed(tr(
                        "The unfinished pieces of the last try could not be removed ({why}): {name}. "
                        "Try again in a moment.", why=problem.strerror or problem, name=name)) from problem
                time.sleep(wait)


def _run_download(command, asked, info_file, mode, tag, out_path, force, subs, sub_lang,
                  on_progress, on_start, on_step, on_destination, on_writing, on_final,
                  on_live, on_title, on_line, on_made=None, on_total=None, totals={}) -> DownloadResult:
    files: list[Path] = []
    tail: list[str] = []
    # Anything whose date is older than this was NOT written by this run.
    started_at = time.time() - 2      # a little slack for clock rounding

    process = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        env=children.ytdlp_environment(),
        creationflags=_NO_WINDOW,
    )
    if on_start:
        on_start(process)
    fmt = asked["fmt"]
    named = formats.name(mode, fmt)
    # A video whose MP4 is only a step: nothing is finished before `_converted`.
    step_only = bool(fmt) and mode == "mp4"

    sizes: list[tuple[str, int, bool]] = []   # this video's two parts, if known
    about: dict[Path, About] = {}
    there: dict[Path, float] = {}       # left alone by yt-dlp: its date then
    begun: list[Path] = []              # every file this run started to write
    joined: set[Path] = set()           # made by this run from two files
    resumed, noted, changed = 0, set(), False       # see `totals`
    # Subtitles that did not come are not a failed video: yt-dlp goes on, saves
    # the video whole and ends with code 1 -- the row said "Failed" (audit of
    # 2026-12-22). `lost`: an error while a subtitle file was being written;
    # `open_`: its video is not finished yet; `other`: any other error.
    lost = open_ = other = False
    live = False
    this_video = About()
    assert process.stdout is not None
    for line in process.stdout:
        line = line.rstrip("\n")
        if line.startswith(_PROGRESS_TAG):
            now = _progress(line.split("\t"))
            if begun and now.total and not now.estimated and begun[-1] not in noted:
                noted.add(begun[-1])
                if resumed and now.done >= resumed and (totals.get(begun[-1].name) or now.total) != now.total:
                    changed = True
                    children.stop_tree(process)
                    break
                if on_total:
                    on_total(begun[-1].name, now.total)
            if on_progress:
                on_progress(_whole(now, sizes))
        elif line.startswith(_SIZES_TAG):
            sizes = _part_sizes(line.split("\t"))
        elif line.startswith(_ABOUT_TAG):
            this_video = _printed_about(line.split("\t"))
        elif line.startswith(_LIVE_TAG):
            if line.split("\t", 1)[-1].strip() == "True":
                live = True
                if on_live:
                    on_live()
        elif line.startswith(_TITLE_TAG):
            title = _printed_title(line.split("\t", 1)[-1].strip())
            if on_title and title:
                on_title(title)
        elif line.startswith(_FILE_TAG):
            finished = Path(line.split("\t", 1)[1].strip())
            open_ = False
            files.append(finished)
            about[finished] = this_video
            # Finished: no longer a piece a Stop may remove. Claimed while it
            # was reworked, video 1 of a run stayed claimed, and a Stop during
            # video 2 deleted it (hunt of 2026-11-08).
            if step_only:
                if on_writing:
                    on_writing(finished)
                continue
            if on_final:
                on_final(finished)
            if on_made and finished not in there:
                on_made(finished)
        elif line.strip():
            # The Console page (2026-10-25): every line but our own progress,
            # title and file lines -- the row already shows those.
            if on_line:
                on_line(line)
            old = _THERE.match(line.strip())
            if old:
                try:
                    there[Path(old.group(1))] = Path(old.group(1)).stat().st_mtime
                except OSError:
                    pass                # gone since: judged by its date below
            # "[download] Destination: C:\...\name.f137.mp4" -- the one place
            # yt-dlp names the files it is writing. A stopped job uses these,
            # and only these, to remove what it leaves half-written.
            again = _RESUMING.match(line)
            if again:
                resumed = int(again[1])
            elif line.startswith(_DESTINATION):
                begun.append(Path(line[len(_DESTINATION):].strip()))
            elif line.startswith("ERROR:"):
                if subs and begun and begun[-1].suffix.lower() in _SUBTITLES:
                    lost = open_ = True
                else:
                    other = True
            elif line.startswith("[download] Downloading item ") and open_:
                other = True            # the video before never came
            if on_destination and line.startswith(_DESTINATION):
                on_destination(Path(line[len(_DESTINATION):].strip()))
                # An MP3 run's download is only its step file, tagged as
                # ours: after a Stop it goes too, finished or not.
                if tag and on_writing:
                    on_writing(Path(line[len(_DESTINATION):].strip()))
            made = _MERGING.match(line.strip())
            if made:
                joined.add(Path(made[1]))
            if on_writing:
                merging = (_MERGING.match(line.strip()) or _FIXING.match(line.strip())
                           or _TAGGING.match(line.strip()) or _EMBEDDING.match(line.strip()))
                cover = _THUMBNAIL.match(line.strip())
                if merging:
                    whole = Path(merging.group(1))
                    on_writing(whole.with_name(f"{whole.stem}.temp{whole.suffix}"))
                    # The file itself too, when this run made it: stopped
                    # while its subtitles went in, a 342 MB MP4 without them
                    # stayed, the row "stopped" (2026-11-01). Never a file
                    # that was there before -- yt-dlp may rework the user's.
                    if _made_by_this_run(whole, started_at):
                        on_writing(whole)
                elif line.startswith(_CONVERTING):
                    whole = Path(line[len(_CONVERTING):].strip())
                    on_writing(whole)
                    # The source, when both have one name (an .ogg to an .ogg).
                    on_writing(whole.with_name(f"{whole.stem}.orig{whole.suffix}"))
                elif line.startswith(_SUBTITLE_FILE):
                    # Written before the video: a Stop removes it with the rest.
                    on_writing(Path(line[len(_SUBTITLE_FILE):].strip()))
                elif cover and tag:
                    # Only an MP3 run's cover: its name carries our tag.
                    picture = Path(cover.group(1))
                    on_writing(picture)
                    on_writing(picture.with_suffix(".jpg"))
            if on_step:
                for prefix, step in _STEPS:
                    if line.startswith(prefix):
                        on_step(tr(step, format=named) if "{format}" in step else tr(step))
            tail.append(line)
            del tail[:-40]          # keep only the last 40 lines

    code = process.wait()

    def named_right(files: list[Path]) -> DownloadResult:
        """The run's tagged files, in the format asked, under their real names."""
        texts: list[Path] = []
        came, note = files, ""
        if step_only:
            if subs == "file" and SUB_LANG.fullmatch(sub_lang or ""):
                texts = [srt for srt in (f.with_name(f"{f.stem}.{sub_lang}.srt") for f in files) if srt.is_file()]
            for srt in texts:
                if on_writing:
                    on_writing(srt)
            files, note = _converted(files, fmt, tag, named, on_step, on_start, on_writing,
                                     asked["stopped"], live, texts)
        done = _untag([*files, *texts], tail, out_path, force, tag, named, formats.ending(mode, fmt), len(texts))
        done = replace(done, note=note)
        for path, new in zip(came, done.files):     # one name for each, in order
            if path in about:
                done.about[new] = about[path]
        return done

    # The rest asked of a file now shorter than what we have ("416"): every
    # Retry got the same refusal. The half file is of no use either way.
    # Once only: a site that refuses again gets no third request.
    if changed or (code != 0 and resumed and "HTTP Error 416" in "\n".join(tail) and not asked["restarted"]):
        if on_line:
            on_line(tr("{app}: the site now gives another file than last time: starting again from zero."))
        _drop_other_file(out_path.parent if out_path else asked["out_dir"],
                         {begun[-1].name: 0} if changed else totals, resumed, started_at)
        return download(**{**asked, "reuse_key": None, "totals": {}, "restarted": True, "replaces": None})
    if code != 0 and lost and files and not open_ and not other:
        code = 0
        try:                            # the subtitles' own cut pieces
            drop_cut_pieces([path for path in begun if path.suffix.lower() in _SUBTITLES])
        except DownloadFailed as held:
            if on_line:
                on_line(f"{APP_NAME}: {held}")
    if code != 0:
        # Started from the card's reading and refused by the site before any
        # file: its links had expired -- the link is read again, once. Only
        # on the site's refusal, never after a Stop (no HTTP error then).
        if info_file is not None and not files and _EXPIRED.search("\n".join(tail)):
            if on_line:
                on_line(tr("{app}: the card's reading had expired; reading the link again."))
            drop_cut_pieces(begun)
            return download(**{**asked, "reuse_key": None, "replaces": None})
        problem = _tool_said("\n".join(tail))
        # An MP3 run that failed on its 2nd item had finished the others
        # under tagged names: never renamed, never said, one more set with
        # each Retry (round 10). They get their names, and the row says them.
        if tag and files:
            try:
                done = named_right(files)
                problem.saved = [f for f in done.files if f not in done.skipped]
            except DownloadFailed as naming:
                # Said, not dropped (round 8 of the hunt, 2026-11-22): the
                # finished MP3s keep their tagged names. Our words, so in the
                # Console -- the row's error stays yt-dlp's own. The files
                # really there are listed on the row (round 9).
                problem.saved = getattr(naming, "kept", [])
                if on_line:
                    on_line(f"{APP_NAME}: {naming}")
        elif files:
            # An MP4 playlist whose 1st video failed still downloaded the 2nd
            # (seen 2026-10-31: 5,672,839 bytes on the disk), and the row said
            # only "failed". The files this run finished are said too.
            problem.saved = [f for f in files
                             if f.is_file() and f.stat().st_mtime >= started_at]
        raise problem
    # Ended well and named no file: a playlist with no video in it, an empty
    # channel tab. The row said "done" with nothing behind it (silent-failure
    # hunt, 2026-10-18). Our sentence, so it is not marked as yt-dlp's words.
    if not files:
        last = next((l.strip() for l in reversed(tail) if l.strip()), "")
        raise DownloadFailed(tr("yt-dlp finished without downloading anything.")
                             # washed, then cut (round 20, as _short_error)
                             + (" " + tr("Its last line: {line}", line=cookies.redact(last)[:200])
                                if last else ""))

    if tag:
        return named_right(files)

    # A file yt-dlp left alone: older than this run, or named by yt-dlp as
    # already there and not touched since -- a file finished less than 2 s
    # before the run was taken for its own, and the row said "Done" for a
    # video that never came (audit of 2026-12-22).
    # Not what this run joined or wrote: yt-dlp gives a joined file the date
    # of its older half, from before Continue (round 6 of the same audit).
    skipped = [f for f in files if f.exists() and f not in joined and f not in begun
               and (f.stat().st_mtime < started_at or there.get(f) == f.stat().st_mtime)]
    # "Separate file": the .srt yt-dlp wrote beside each video is one of the
    # job's files -- its row counts it, Show in folder can point at it. Only
    # one written by THIS run (an old one of the user's is not claimed).
    if subs == "file" and SUB_LANG.fullmatch(sub_lang or ""):
        for video in list(files):
            srt = video.with_name(f"{video.stem}.{sub_lang}.srt")
            if srt.is_file() and srt.stat().st_mtime >= started_at:
                files.append(srt)
    return DownloadResult(files, tail, skipped, about=about)


def _converted(files: list[Path], fmt: str, tag: str, named: str,
               on_step: Callable | None, on_start: Callable | None,
               on_writing: Callable | None, stopped: Callable[[], bool],
               live: bool = False, texts: list[Path] = ()) -> tuple[list[Path], str]:
    """The videos yt-dlp gave as an MP4, in the format asked, still under this
    run's tag, in the same order; and what the row must say of them. A
    sound-only one stays as it came (the row says it). When one cannot be
    made, it is kept as the MP4 it is, under its real name, and the run fails
    in words -- never a "Done" on another format.

    A live recording cannot be downloaded again: copied into the format
    (seconds) or kept as its MP4, never converted for hours, and a Stop keeps
    it. So does a Stop with several videos in the run, for those that had
    come whole (tier A, 2026-12-28)."""
    from .dialogs import free_name

    def real_name(left: Path) -> Path:
        """Its own name, free, without the tag; with its subtitle files."""
        spare = left.with_name(free_name(left.parent, untagged(left.stem, tag), left.suffix.lstrip("."))
                               + left.suffix)
        os.rename(left, spare)
        for srt in texts:
            if srt.name.startswith(left.stem + "."):
                try:
                    os.rename(srt, srt.with_name(spare.stem + srt.name[len(left.stem):]))
                except OSError:         # one of his has the name, or it is held
                    pass
        return spare

    made: list[Path] = []
    note = ""
    for at, path in enumerate(files):
        target = path.with_suffix(f".{fmt}")
        if tag not in path.name or path == target or not path.is_file() or has_video(path) is False:
            made.append(path)
            continue
        if live and not formats.only_copies(path, fmt):
            note = tr("The recording was kept as an MP4: making a {format} takes long.", format=named)
            try:
                made.append(real_name(path))
            except OSError:             # held: under this run's name, on the row
                made.append(path)
            continue
        whole = live or len(files) > 1 or stopped()     # kept, even by a Stop
        if on_writing:
            on_writing(target.with_name(target.name + ".tmp"))
            on_writing(target)
        say = (lambda percent=None: on_step(tr("making the {format}", format=named), percent)) if on_step else None
        if say:
            say()
        try:
            formats.make_video(path, target, on_start, say, stopped)
        except formats.FormatError as problem:
            if stopped() and not whole:     # its pieces go as any Stop's (jobs)
                raise DownloadFailed("stopped") from problem
            kept: list[Path] = []
            for left in [*made, *files[at:]]:       # none stays under a tagged name
                try:
                    kept.append(real_name(left) if tag in left.name else left)
                except OSError:
                    if left.is_file():
                        kept.append(left)
            failure = DownloadFailed("stopped" if stopped() else tr(
                "The video was downloaded, but the {format} could not be made ({why}). It is kept as “{name}”.",
                format=named, why=cookies.redact(str(problem))[:160],
                name=next((k.name for k in kept[len(made):]), path.name)))
            failure.saved = failure.kept = kept
            raise failure from problem
        made.append(target)
        for wait in (0.3, 1.0, 2.0, None):          # an antivirus may hold it
            try:
                path.unlink(missing_ok=True)
                break
            except OSError as problem:
                if wait is None:
                    from . import console
                    console.add("app", tr("{app}: the {format} is made, but {name} could not be "
                                          "deleted (Windows still holds it). It is in {folder}.",
                                          format=named, name=path.name, folder=path.parent), "err")
                    break
                time.sleep(wait)
    return made, note


def _untag(files: list[Path], tail: list[str], out_path: Path | None,
           force: bool, tag: str, named: str = "MP3", kind: str = "mp3", texts: int = 0) -> DownloadResult:
    """Give a tagged run's files their real names (decision 24). The last
    ``texts`` of them are subtitle files, named with their video.

    Replaced only when the user asked: "Download again", or the very name
    Windows asked about in "Save as". Otherwise his file of that name stays,
    ours goes, and the row says "already there".
    """
    final: list[Path] = []
    already: list[Path] = []
    stray: list[Path] = []          # our new copy that Windows kept us from removing
    for path in files:
        if tag not in path.name or not path.is_file():
            final.append(path)
            continue
        target = path.with_name(untagged(path.name, tag))
        asked = out_path is not None and (target.name == out_path.with_suffix(f".{kind}").name
                                          or path in files[len(files) - texts:]
                                          and target.name.startswith(out_path.with_suffix("").name + "."))
        try:
            if force or asked:
                os.replace(path, target)
            else:
                os.rename(path, target)         # refuses a name that is taken
        except FileExistsError:
            try:
                path.unlink()
            except OSError:
                # Held (an antivirus): his file is what counts, but ours stays
                # beside it -- said on the row, not left unsaid (round 25).
                stray.append(path)
            already.append(target)
        except OSError as problem:
            if not (force or asked) and target.exists():
                # OUR new copy held at the rename (an antivirus scanning it):
                # nothing was to be replaced, his file stays -- "already
                # there", not "close your player" (round 25, seen).
                try:
                    path.unlink()
                except OSError:
                    stray.append(path)
                already.append(target)
                final.append(target)
                continue
            if isinstance(problem, PermissionError) and target.exists():
                if _opens_for_writing(target):
                    # His file is free: the held one is our new copy (round 25).
                    failure = DownloadFailed(tr(
                        "The new {format} is held by another program, so it could not replace "
                        "“{old}”. It is in the folder as “{new}”. Try again in a moment.",
                        format=named, old=target.name, new=path.name))
                else:
                    # The old MP3 held or read-only (round 7 of the hunt).
                    failure = DownloadFailed(held_sentence(target) + " " + tr(
                        "The new one is in the folder as “{new}”.", new=path.name))
            else:
                failure = DownloadFailed(tr(
                    "“{old}” was made, but could not be given its name: {why}. "
                    "It is in the folder as “{new}”.",
                    old=target.name, why=problem.strerror or problem, new=path.name))
            # What is really in the folder now: those already renamed, this
            # one under its tagged name, those not reached -- the row listed
            # none of them (round 9 of the hunt, 2026-11-22).
            later = files[files.index(path) + 1:]
            failure.kept = final + [path] + [p for p in later if p.is_file()]
            failure.saved = failure.kept        # what the worker lists on a failed row
            raise failure from problem
        final.append(target)
    if stray:
        # "here_but": the page shows a reason only then (skipInFolder, round 26).
        return DownloadResult(final, tail, already, skip_kind="here_but", skip_reason=tr(
            "The {format} was already in this folder and was not replaced, but the new copy could not "
            "be removed (another program holds it): it is in the folder as {names}.",
            format=named, names=", ".join(f"“{p.name}”" for p in stray)))
    return DownloadResult(final, tail, already)


def _opens_for_writing(target: Path) -> bool:
    """Could the user's file be replaced (nothing done to it)? False when it
    is read-only, or another program holds it without letting it be deleted
    -- a player reading it does, and still lets it be opened for writing, so
    Windows is asked for DELETE access, what a replace needs (round 25)."""
    if not os.access(target, os.W_OK):
        return False                    # read-only
    if os.name != "nt":
        return True
    import ctypes
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                     wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    delete, share_all, open_existing = 0x00010000, 0x7, 3
    handle = kernel32.CreateFileW(str(target), delete, share_all, None, open_existing, 0, None)
    if handle is None or handle == wintypes.HANDLE(-1).value:
        return False                    # held
    kernel32.CloseHandle(handle)
    return True


def held_sentence(target: Path) -> str:
    """A file of the user's that Windows will not let us replace: open in a
    player most often, or read-only -- the same refusal (rounds 6-7 of the
    hunt, 2026-11-22). Shared with runners.py."""
    return tr("“{name}” is open in another program (a video or music player?) or is "
              "read-only, so it could not be replaced. Close it, or allow changes to it, then try again.",
              name=target.name)


# yt-dlp's own step lines after a download (its post-processors' tags).
_STEP_LINE = re.compile(r"^\[(?:Merger|ExtractAudio|EmbedSubtitle|EmbedThumbnail|Metadata|"
                        r"ThumbnailsConvertor|VideoConvertor|VideoRemuxer|Fixup\w*)\] ")


def _tool_said(text: str) -> DownloadFailed:
    """yt-dlp's own words as an error, marked as such (decision 38).

    When it printed nothing, the text is our "unknown error" and is NOT
    marked: the page must not present our placeholder as yt-dlp's words.
    """
    said = _short_error(text)
    # No error line, only a progress or "Destination" line last: yt-dlp
    # ended without saying why (killed, crashed). That line was shown as its
    # error, marked as its words (round 29) -- now our sentence, not marked.
    if not any(l.strip().startswith("ERROR:") for l in (text or "").splitlines()):
        last = next((l.strip() for l in reversed((text or "").splitlines()) if l.strip()), "")
        # Only a file started and never finished ("Destination:" last --
        # progress lines never reach the tail). "Finished downloading
        # playlist" after an early error pushed out of the tail is not a
        # stop (round 30): it keeps the old path, its own last line.
        # Also a step after the download, cut off: joining, the MP3, the
        # subtitles, the cover (round 31) -- its line was shown as the error.
        if last.startswith(_DESTINATION) or _STEP_LINE.match(last):
            return DownloadFailed(tr("yt-dlp stopped without saying why."))
    problem = DownloadFailed(said)
    return explain.from_tool(problem) if (text or "").strip() else problem


def _short_error(text: str) -> str:
    """Keep the useful line of a yt-dlp error, not the whole dump.

    Cleaned before it leaves: this line goes on the screen, and a failure that
    happens *because of* a cookie is exactly the one that may quote it. Hard
    rule 1 and decision 34 only hold together if the words are washed first.
    """
    lines = (text or "").splitlines()
    for at in range(len(lines) - 1, -1, -1):
        clean = lines[at].strip()
        if clean.startswith("ERROR:"):
            # yt-dlp can print "ERROR:" alone, its reason on the next lines:
            # the row kept "ERROR:" and nothing else (a Bilibili download
            # with the user's log-in, 2026-10-24). Then the lines after it --
            # not the next file's "Destination:", printed in the same breath.
            if clean == "ERROR:":
                after = [l.strip() for l in lines[at + 1:]
                         if l.strip() and not l.startswith(_DESTINATION)][:3]
                # Washed BEFORE it is cut: cut first, a token across the 400th
                # character kept up to 23 of its characters, too few for
                # redact to see (round 19; runners._short_error already did
                # it this way, hunt of 2026-11-18).
                return cookies.redact(" ".join(["ERROR:", *after]))[:400]
            return cookies.redact(clean)
    body = (text or "").strip()
    return cookies.redact(body.splitlines()[-1]) if body else tr("unknown error")
