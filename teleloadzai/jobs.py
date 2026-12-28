"""The download queue.

A job waits, then runs, then finishes. Only a few run at the same time, so
ten pasted links do not fight for the same internet connection.

The queue owns the running process of each job, which is what makes
``cancel`` possible: it stops yt-dlp instead of waiting for it to end.
"""

from __future__ import annotations

import glob
import json
import os
import re
import subprocess
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

from . import children, console, cookies, explain, formats, login, needs, notify, runners, ytdlp
from .config import APP_NAME
from .texts import tr, tr_n

WAITING, RUNNING, DONE, ERROR, CANCELLED = "waiting", "running", "done", "error", "cancelled"
ACTIVE_STATES = (WAITING, RUNNING)


def _making(job) -> bool:
    """A live recording stopped by the user whose file is still being made
    (its MP4 or MP3, up to 30 minutes): Stop is how a recording ENDS, so the
    row is "cancelled" at once -- and it said "Stopped" with no step while the
    work went on; "Clear finished" took the row and the close box skipped it
    (round 33 of the hunt). Its worker clears the step when it ends."""
    # `job.live` is set by yt-dlp's road only: streamlink and N_m3u8DL-RE make
    # their MP4 / MP3 in the runner, and the fix missed them (round 35).
    return (job.state == CANCELLED and (job.live or job.tool in runners.LIVE_RECORDERS)
            and bool(job.step) and not job.interrupted)


def _same_path(path: str) -> str:
    """One spelling per file: Windows names are not case-sensitive."""
    return os.path.normcase(os.path.abspath(path))


class TargetInUse(Exception):
    """A "Save as" file another download in the list will write."""


class SameVideoBusy(Exception):
    """The same link is already downloading to the same folder, same format."""


_YOUTUBE = re.compile(r"(?:youtube\.com/(?:watch\?(?:.*&)?v=|shorts/|live/)|youtu\.be/)([\w-]{11})", re.IGNORECASE)
# What a site's "Share" button adds to a link, new each time: never the video.
_SHARED = re.compile(r"(?:utm_\w+|igsh(?:id)?|img_index|fbclid|gclid|mibextid|rdid|vd_source|spm_id_from|from_spmid|"
                     r"share_\w+|shareid|sharer_\w+|xsec_\w+|si|feature|is_from_webapp|is_copy_url|sender_device|"
                     r"web_id|_[tr]|u_code|unique_k|timestamp|app_platform|author_share|ref_src|ref_url)=", re.IGNORECASE)


def _video_key(url: str) -> str:
    """One key per video: YouTube's id, else the link without what "Share"
    adds to it."""
    found = _YOUTUBE.search(url)
    if found:
        return "youtube:" + found[1]
    where, _, asked = url.partition("#")[0].partition("?")
    where = re.sub(r"^https?://(?:(?:www|m|mobile)\.)?", "", where, flags=re.IGNORECASE).rstrip("/")
    # X's own two are too short to be taken off every site's links.
    on_x = re.match(r"(?:x|twitter)\.com/", where, re.IGNORECASE)
    left = [part for part in asked.split("&") if part and not _SHARED.match(part)
            and not (on_x and re.match(r"[st]=", part))]
    return "?".join([where, "&".join(sorted(left))]) if left else where


def _same_video(one: "Job", two: "Job") -> bool:
    return _video_key(one.url) == _video_key(two.url) or bool(one.video) and one.video == two.video


def _pieces_of(path: Path) -> list[str]:
    """yt-dlp's unfinished pieces for the file `path`, on the disk now:
    "name.mp4.part", "name.f137.mp4.part", their ".ytdl", and a picture whose
    sound never came, "name.f137.mp4": yt-dlp takes it up too."""
    piece = re.compile(re.escape(path.stem) + r"(?:(?:\.f\S+)?\.[^.]+\.(?:part|ytdl)"
                       r"|\.f[\w-]*\d[\w-]*\.(?:mp4|m4a|webm|mp3))", re.IGNORECASE)
    try:
        return [entry.path for entry in os.scandir(path.parent) if piece.fullmatch(entry.name)]
    except OSError:
        return []


def target_clashes(target: str, taken: set[str]) -> bool:
    """Is `target` one of `taken`, or a numbered item of one ("name 2.mp4"
    of a post saved as "name.mp4", decision 24)?"""
    path = Path(target)
    numbered = re.fullmatch(r"(.+) \d+", path.stem)
    return _same_path(target) in taken or bool(
        numbered and _same_path(str(path.with_name(numbered.group(1) + path.suffix))) in taken)

# The list survives closing (Phase 2 item 2, 2026-10-24): these fields of
# each row are kept in data/jobs.json. Never a cookie: not the cookie file's
# path, not its note -- the error words are already washed (decision 37).
_KEPT = ("id", "url", "mode", "fmt", "quality", "title", "folder", "target", "tool",
         "platform", "skipped", "skip_reason", "state", "files", "error",
         "error_from_tool", "limit_minutes", "live", "interrupted", "note", "pieces",
         "subs", "sub_lang", "cover", "cover_file", "artist", "items", "group", "group_title", "group_index", "post_part",
         # Kept through a restart: a failed "Download again" on a split post
         # still owes the old rows their removal, else a later Retry listed
         # every file twice (hunt of 2026-11-08).
         "old_parts", "tool_version",
         "skip_kind", "moves_later", "recording_held",
         # A yt-dlp live recording's files while it records: after a crash its
         # .part is kept at the next start, never written over by Continue (round 38).
         "live_parts",
         # When it ended, for "Clear the downloads list" by days (2026-12-22).
         "ended_at", "cut_making",
         # 2 for "name (2)": a Retry after the other row left the list keeps
         # it. Whose a file is (`Queue._owner`): the video's id on its site,
         # the files of the row this one took the place of and their date.
         "copy", "video", "own_files", "own_at",
         # "Download again": the files it replaces, set aside while it runs
         # (ytdlp._set_aside) and given back at the next start after a crash.
         "force", "replaces",
         # For Continue (audit of 2026-12-22, round 6): the files this row's
         # cut runs finished, whether only the cover and the artist were left,
         # what the site said of them, the size each file announced.
         "made", "made_whole", "about", "totals")
# Rows kept; the oldest finished ones go first. Measured 2026-11-01 with the
# page's own refresh(): each update while downloading took 14-19 ms at 200
# rows, 40 ms at 500, 84-91 ms at 1,000 (felt as stutter), 177-217 ms at
# 2,000; a save of jobs.json 4 ms at 500. 500 holds a 182-video playlist,
# one row per video, beside 300 older rows.
HISTORY_LIMIT = 500

# Each video or file of a row that holds several (the user, 2026-10-31: "see
# the process of all videos in the list, not only for yt-dlp"). Read from the
# lines each program prints, all seen 2026-10-31 (docs/BELIEFS.md):
#   yt-dlp 2026.10.29, a playlist: "[download] Downloading item 2 of 4", then
#     that item's progress; an item that fails says "ERROR: [youtube] <id>: …"
#     and yt-dlp goes on to the next one.
#   XHS-Downloader, a note of 2 pictures: "文件 <name> 下载成功" per file, all
#     at the end -- no count before, no progress.
#   gallery-dl, a Pinterest pin: the path of each finished file, one per
#     line; "# <path>" for a file already there.
# TikTokDownloader and KS-Downloader fetch one video per link: nothing to list.
ITEM_RUNNING, ITEM_DONE, ITEM_FAILED, ITEM_STOPPED, ITEM_THERE, ITEM_MISSED = (
    "running", "done", "failed", "stopped", "there", "missed")
ITEMS_KEPT = 2000           # a 5,000-video channel must not fill jobs.json
# Programs that fetch a whole post in one run: their files become one row
# each once it ends (`Queue._split_post`, 2026-11-01).
POST_TOOLS = ("xhs-downloader", "gallery-dl")
_ITEM_START = re.compile(r"^\[download\] Downloading item (\d+) of (\d+)")
_ITEM_ERROR = re.compile(r"^ERROR: \[[^\]]+\] [^:\s]+: (.+)")
_PLAYLIST_END = "[download] Finished downloading playlist"
_XHS_FILE = re.compile(r"^文件 (.+) 下载成功\s*$")
_WINDOWS_PATH = re.compile(r"^(# )?[A-Za-z]:\\")


def _disk_fields(state: str, files: list, pieces: list) -> dict:
    """A row's files and pieces as they are NOW on the disk. Never called
    with the queue's lock held from `Queue.all` (round 32 of the hunt)."""
    out = {"pieces_on_disk": sum(1 for p in pieces if os.path.isfile(p)) if state == ERROR else 0}
    if state in (DONE, CANCELLED) and files:
        present, size = 0, 0
        for name in files:
            try:
                size += os.stat(name).st_size
                present += 1
            except OSError:
                pass
        out.update(on_disk=present, disk_bytes=size)
    return out


def _item(title: str = "", state: str = WAITING) -> dict:
    return {"title": title, "state": state, "error": ""}


def _read_item_line(job: "Job", text: str) -> None:
    """Move the row's items on, from one line its program printed. Call with
    the queue's lock held."""
    line = text.strip()
    if job.tool == "yt-dlp":
        start = _ITEM_START.match(line)
        if start or line.startswith(_PLAYLIST_END):
            job.reason_for = None       # the next video's lines are not its reason
        if start:
            number, count = int(start.group(1)), int(start.group(2))
            # The card's titles fill the list beforehand; a post read with
            # none (several links at once) gets its places as they come.
            while len(job.items) < min(count, ITEMS_KEPT):
                job.items.append(_item())
            for item in job.items:
                if item["state"] == ITEM_RUNNING:
                    item["state"] = ITEM_DONE
            if number <= len(job.items):
                job.items[number - 1]["state"] = ITEM_RUNNING
            return
        if line.startswith(_PLAYLIST_END):
            # The last item came through. Without this, a playlist whose 1st
            # video failed ended "failed" as a whole, and its 2nd video --
            # downloaded -- was marked failed with it (test of 2026-10-31).
            for item in job.items:
                if item["state"] == ITEM_RUNNING:
                    item["state"] = ITEM_DONE
            return
        # Any ERROR line fails the video it came during. Only the
        # "[site] id: reason" shape was read, and a video that failed with
        # "unable to download video data: HTTP Error 403" or "Postprocessing:"
        # was marked done when the next one began (hunt of 2026-11-08).
        if line.startswith("ERROR:"):
            failed = _ITEM_ERROR.match(line)
            reason = failed.group(1) if failed else line[len("ERROR:"):].strip()
            for item in job.items:
                if item["state"] == ITEM_RUNNING:
                    item["state"] = ITEM_FAILED
                    item["error"] = cookies.redact(reason)[:200]
                    # A bare "ERROR:" prints its reason on the next line
                    # (seen 2026-10-25): that line fills it in.
                    job.reason_for = None if reason else item
            return
        waiting = getattr(job, "reason_for", None)
        if waiting is not None and line:
            waiting["error"] = cookies.redact(line)[:200]
            job.reason_for = None
        return
    if len(job.items) >= ITEMS_KEPT:
        return
    if job.tool == "xhs-downloader":
        done = _XHS_FILE.match(line)
        if done:
            job.items.append(_item(done.group(1), ITEM_DONE))
    elif job.tool == "gallery-dl" and _WINDOWS_PATH.match(line):
        there = line.startswith("# ")
        job.items.append(_item(Path(line[2:] if there else line).name,
                               ITEM_THERE if there else ITEM_DONE))


def _end_items(job: "Job") -> None:
    """The run is over: the item it was on ends with it. Lock held."""
    for item in job.items:
        if item["state"] == ITEM_RUNNING:
            item["state"] = {DONE: ITEM_DONE, ERROR: ITEM_FAILED}.get(job.state, ITEM_STOPPED)
        elif item["state"] == WAITING and job.state not in ACTIVE_STATES:
            # The run is over and never reached it: stopped or failed before,
            # or the playlist changed since the card read it. "Waiting" on a
            # row that has ended would be false (seen 2026-10-31).
            item["state"] = ITEM_MISSED


# Stop a tool AND every process it started (moved to children.py, 2026-10-18).
stop_tree = children.stop_tree


_INTERMEDIATE = re.compile(r"\.f\d+(-\d+)?\.[A-Za-z0-9]+$")    # name.f137.mp4, name.f251-1.webm


def _leftovers(destinations: list[Path], since: float,
               writing: list[Path] = ()) -> list[Path]:
    """What a STOPPED yt-dlp job leaves half-written, and nothing more.

    Asked by the user 2026-09-26: a stopped download left `cops.mp4.part`
    (4.1 MB) in his folder, which Teleloadzai never resumes. Deleting is
    dangerous, so the list is narrow on purpose:
      * only names yt-dlp itself announced for THIS job ("Destination:") --
        never a glob of the folder, where another job may be running;
      * their unfinished pieces: `.part`, `.ytdl`, `.part-FragN`;
      * a picture-only / sound-only piece (`name.f137.mp4`) ONLY if it was
        written after the job started -- never a file that was already there.
    The finished file of the user's own name is never on the list -- except
    in ``writing``: a file yt-dlp announced it was writing AFTER the download
    (the MP3 of "[ExtractAudio]", the `.temp` file of "[Merger]"), under this
    job's name and after its start. Stopped there, it is half a file, and the
    next try called it "already there" (2026-10-18).
    """
    found: list[Path] = []
    for piece in writing:
        try:
            if piece.is_file() and piece.stat().st_mtime >= since and piece not in found:
                found.append(piece)
        except OSError:
            pass
    for dest in destinations:
        pieces = [dest.with_name(dest.name + ".part"), dest.with_name(dest.name + ".ytdl")]
        pieces += list(dest.parent.glob(glob.escape(dest.name) + ".part-Frag*"))
        if _INTERMEDIATE.search(dest.name):
            pieces.append(dest)
        for piece in pieces:
            try:
                if piece.is_file() and piece.stat().st_mtime >= since and piece not in found:
                    found.append(piece)
            except OSError:
                pass
    return found


# yt-dlp's cover for an MP3 run, under our own tag: "<title>.tlz12606b.jpg".
_OUR_COVER = re.compile(r"\.tlz[0-9a-f]{6}\.(?:jpe?g|png|webp|avif|gif|image)$", re.IGNORECASE)


def _drop_covers(writing: list[Path]) -> list[Path]:
    """A live recording ended by Stop or its limit: yt-dlp had fetched the
    cover before it and never wrote it in, so "<title>.tlz12606b.jpg" stayed
    beside the MP3 (seen 2026-12-20). Only names yt-dlp announced for this
    job that carry our tag -- never the recording. Returns those still held."""
    left = []
    for piece in writing:
        if _OUR_COVER.search(piece.name):
            try:
                piece.unlink(missing_ok=True)
            except OSError:
                if piece not in left:
                    left.append(piece)
    return left


def _as_sound(kept: list[Path], job: "Job", on_files: Callable[[list[Path]], None],
              writing: list[Path] = ()) -> tuple[list[Path], str]:
    """A kept live recording, when the user asked for its sound: its sound at
    the kbps chosen. Until 2026-10-18 the row said "128 kbps" beside a .ts
    video (round 8). If FFmpeg fails, the recording stays as it is -- and
    the second value says so: a done row with a .ts and no word was the same
    lie again (silent-failure hunt, 2026-11-22)."""
    from .dialogs import free_name
    final: list[Path] = []
    problem = ""
    for path in kept:
        try:
            # Inside the try: a folder Windows refuses to list raised here, the
            # worker died and its row stayed "making" for good (round 34).
            target = path.with_name(free_name(path.parent, path.stem, job.ending) + f".{job.ending}")
            final.append(runners._to_sound(path, target, job.quality, on_start=children.bind))
        except Exception as exc:
            final.append(path)
            problem = tr("The {format} could not be made ({why}): the recording was kept as it was ({ending}).",
                         format=job.format_name, why=cookies.redact(str(exc))[:160], ending=path.suffix)
    on_files(final)     # the sound took the .ts's place: named before its cover is written
    # The usual cover: the picture yt-dlp had fetched for this recording. It
    # was deleted unused, and the row said nothing (hunt of 2026-12-23).
    cover, cover_file = job.cover, job.cover_file
    for picture in writing if not cover else ():
        if _OUR_COVER.search(picture.name) and picture.is_file():
            try:
                runners.cover_jpeg(picture)
            except Exception:
                continue                # said below: "Saved without a cover picture."
            cover, cover_file = "mine", str(picture)
    own = runners.own_tags(final, cover, cover_file, job.artist, fmt=job.fmt)
    bare = ytdlp.cover_note(final) if not job.cover else ""
    return final, " ".join(filter(None, [problem, own, bare]))


def _drop_half_sound(row: dict) -> None:
    """The sound half made when Teleloadzai closed, `<recording>.mp3.tmp`
    beside the .ts its row names: only that exact name, never the recording."""
    from .dialogs import free_name
    for name in row.get("files") or []:
        path = Path(name)
        if path.suffix != ".ts" or row.get("mode") != "mp3":
            continue
        kind = formats.ending("mp3", formats.clean("mp3", row.get("fmt")) or "")
        try:
            path.with_name(free_name(path.parent, path.stem, kind) + f".{kind}.tmp").unlink(missing_ok=True)
        except OSError as problem:
            console.add("app", f"{APP_NAME}: {path.stem}.{kind}.tmp: {problem}", "err")


def _drop_half_tags(job: "Job") -> None:
    """The copy with its cover half written when Teleloadzai closed,
    `<file>.tmp` beside each file this row made (runners._tagged): only those
    exact names (21 MB left for good; audit of 2026-12-22, round 6)."""
    for name in job.made:
        try:
            Path(name + ".tmp").unlink(missing_ok=True)
        except OSError as problem:
            console.add("app", f"{APP_NAME}: {Path(name).name}.tmp: {problem}", "err")


def _old_files_back(job: "Job") -> bool:
    """The old files a "Download again" set aside (ytdlp._set_aside) and a
    program held when the run ended: given back, or removed when the new one
    came. True while one is still held: the row must stay known (tier A,
    2026-12-23: removed, the old video stayed hidden for good)."""
    old = [Path(f) for f in job.replaces]
    return bool(old and ytdlp.give_back(old, old if job.state == DONE else []))


def _still_owed(job: "Job") -> bool:
    """A row that names a file not in its place yet: a recording another
    program holds, a file the next start moves. Removed by itself, nothing
    would say where that file is. The same for a recording cut off while it
    was being made (tier A, 2026-12-22: gone at the next start), and a stopped
    row with words: they say where a piece Windows kept is (audit, round 2)."""
    return (job.recording_held or job.moves_later or job.cut_making
            or (job.state == CANCELLED and bool(job.error)))


def _not_tagged(kept: list[Path], job: "Job") -> str:
    """A live recording kept as .ts cannot hold the MP4's cover and artist
    the user chose: said on its row ("" when he chose none). Nor is it in the
    format asked: made into it, a recording of hours would take hours."""
    if job.mode != "mp4":
        return ""
    other = tr("A live recording stays a {ending} file: it was not made into {format}.",
               ending=kept[0].suffix, format=job.format_name) if job.fmt and kept else ""
    return " ".join(filter(None, [other, runners.own_tags(
        kept, job.cover, job.cover_file, job.artist, mode="mp4")]))


def _keep_recording(destinations: list[Path]) -> list[Path]:
    """The `.part` of a stopped yt-dlp live recording, renamed `<name>.ts`
    beside it -- never over a file of the user's (a free name)."""
    from .dialogs import free_name
    kept: list[Path] = []
    for dest in destinations:
        part = dest.with_name(dest.name + ".part")
        try:
            if not part.is_file() or part.stat().st_size == 0:
                continue
            stem = ytdlp.untagged(dest.stem)        # an MP3 run's tag goes
            target = dest.with_name(free_name(dest.parent, stem, "ts") + ".ts")
            os.rename(part, target)
            kept.append(target)
        except OSError:
            pass                # still held: it stays as .part, never deleted below
    return kept


def _rescue_recording(job: "Job") -> None:
    """What a live row was recording when Teleloadzai was killed becomes its
    .ts, as Stop does. A folder that cannot be opened (a USB drive unplugged)
    is remembered and tried again: once, the row forgot it for good, and the
    recording stayed a .part nobody named (audit of 2026-12-22)."""
    kept = _keep_recording([Path(p) for p in job.live_parts])
    if kept:
        job.files += [str(k) for k in kept if str(k) not in job.files]
        job.note = tr("What was recorded before {app} closed was kept as a .ts file. It plays in VLC.")
        job.error, job.recording_held, job.live_parts = "", False, []
        return
    away = [p for p in job.live_parts if not Path(p).parent.is_dir()]
    # Windows refused the rename (held by another program): the .part is
    # named, never forgotten (round 39).
    held = [Path(p).name + ".part" for p in job.live_parts if Path(p + ".part").is_file()]
    # The error line: a stopped or interrupted row shows it, not the note
    # (round 40).
    if held:
        job.error = tr("What was recorded before {app} closed is still in "
                       "the folder as {name}: Windows did not let {app} "
                       "rename it.", name=held[0])
    elif away:
        job.error = tr("What was recorded before {app} closed is in {folder}, which cannot be opened now. "
                       "Connect the drive, then start {app} again.", folder=Path(away[0]).parent)
    else:
        job.error = ""
    job.recording_held = bool(held or away)
    job.live_parts = away


def _held_parts(destinations: list[Path]) -> str:
    """A live recording's .part Windows did not let us rename, named for the
    row: "Stopped" alone hid hours of recording (round 40 of the hunt)."""
    # Called in the worker's last step: an error here (a folder refusing a
    # look) killed the worker before it cleared the row's step, and an
    # update waiting on that row waited for ever (round 51).
    held = []
    for d in destinations:
        try:
            if d.with_name(d.name + ".part").is_file():
                held.append(d.name + ".part")
        except OSError:
            pass
    return tr("The recording is still in the folder as {name}: Windows did not let "
              "{app} rename it. It plays in VLC.", name=held[0]) if held else ""


@dataclass
class Job:
    id: str
    url: str
    mode: str
    quality: str
    title: str
    folder: str
    target: str = ""            # exact file chosen in the "Save as" window
    tool: str = "yt-dlp"        # the program that really runs, for the error buttons
    force: bool = False         # rewrite a file that is already there
    skipped: bool = False       # nothing was written, and the tool said why
    refused_for_login: bool = False     # a Retry of this link after "needs a log-in"
    # The tool's own reason for skipping, when it gave one. yt-dlp's skip is
    # checked by the file's date and needs none; XHS-Downloader's is NOT
    # "already there" -- it skips anything in its own history (decision 38).
    skip_reason: str = ""
    # What that reason says, in a code word: "here" (the file is in the
    # folder), "here_but" (it is, and something more must be read),
    # "history" (the program's own list, not the folder). Never read from
    # the sentence: translated, its English words are gone.
    skip_kind: str = ""
    limit_minutes: int = 60     # how long a live recording may last
    cookie_file: str = ""       # our copy of the cookie file, when it applies
    # Why this job runs WITHOUT the cookies although they are switched on.
    # Shown, never swallowed: otherwise the user turns cookies on, the download
    # still fails for not being logged in, and nothing ever says the tool was
    # never given them (decision 34).
    cookie_note: str = ""
    cookie_header: bool = False   # may this job use cookies as a header?
    no_login_given: bool = False  # allowed, but the run had none to give (yutto)
    platform: str = ""          # which site, so a failure can offer its log-in
    # The format of that kind, "" for the usual one, MP3 / MP4 (formats.py).
    fmt: str = ""
    # Subtitles (Phase 2 item 7): "" off, "embed" inside the MP4, "file" a
    # .srt beside it; `sub_lang` the track's code ("en", "fr", "en-orig").
    subs: str = ""
    sub_lang: str = ""
    # The file's cover and artist, the user's choice (an MP3's 2026-12-20, an
    # MP4's 2026-12-22): "none" or "mine" = `cover_file`; "" = the usual, the
    # video's picture (the program puts it on an MP3, we on an MP4); "video" =
    # the same on an MP4, pressed by the user; artist None = the program's own, "" = none. Written once the
    # file exists (runners.own_tags).
    cover: str = ""
    cover_file: str = ""
    artist: str | None = None
    state: str = WAITING
    percent: str = ""
    speed: float = 0.0          # bytes per second, 0 when unknown
    eta: int | None = None      # seconds left, None when unknown
    # Bytes so far and the size, so the row can say "12.3 MB / 45.6 MB"
    # (asked by the user 2026-09-26). `total` 0 = not known -- a live stream,
    # or a tool that never says: then "12.3 MB so far", never a guessed size.
    done_bytes: int = 0
    total_bytes: int = 0
    estimated: bool = False     # the size is yt-dlp's estimate ("~")
    # (time, bytes) of the last few seconds, for the specialist tools' speed.
    samples: list[tuple[float, int]] = field(default_factory=list, repr=False)
    files: list[str] = field(default_factory=list)
    # Each video or file of a row that holds several: {"title", "state",
    # "error"}; state is WAITING or one of the ITEM_ states above.
    items: list[dict] = field(default_factory=list)
    # A playlist is one row per video (the user, 2026-11-01): its rows share
    # a `group` (an id made when it was added), its name, and their place
    # in it, so the list keeps them together, in order, under one label.
    group: str = ""
    group_title: str = ""
    group_index: int = 0
    # A picture of a post split one row per file (`_split_post`), not its
    # first: it cannot be downloaded again alone -- the program fetches the
    # whole post -- so only the first row offers it.
    post_part: bool = False
    # "Download again" on a split post: the old post's group, whose other
    # rows go only once the new run has the post (kept in jobs.json).
    old_parts: str = field(default="", repr=False)
    # When the row ended (seconds since 1970; 0: not ended, or not written yet).
    # Written in one place, `Queue._date_the_ends`, whatever way it ended.
    ended_at: float = 0.0
    # Teleloadzai closed while this stopped recording was still being made:
    # the row says where its file is, so it never leaves by itself.
    cut_making: bool = False
    # A video failed on a bare "ERROR:" line: the next line is its reason.
    reason_for: dict | None = field(default=None, repr=False)
    error: str = ""
    error_from_tool: bool = False   # is `error` the tool's own words? (decision 38)
    # What `error` promises or names, in flags for the code (the sentence is translated).
    moves_later: bool = False       # a file is put in the folder at the next start
    recording_held: bool = False    # a recording left as .part, which Windows would not rename
    # The program's version when it failed, for the row's report (asked
    # once the run has failed: a success never waits for it).
    tool_version: str = ""
    # A finished job's one plain sentence about what it did not get: "Saved
    # without a cover picture." (Phase 2 item 5, decision 34).
    note: str = ""
    # A failed yt-dlp job's unfinished pieces, left in the folder for a Retry
    # to pick up: the row says they are there (a Bilibili video, 2026-10-24:
    # its whole sound and 1.4 MB of picture, and the row said nothing).
    pieces: list[str] = field(default_factory=list)
    live_parts: list[str] = field(default_factory=list)   # see _KEPT (round 38)
    # When the job started running. Until a tool prints a percentage there is
    # nothing else true to show, and a silent 0% bar looks frozen (decision
    # 33). Seen 2026-09-25: 12 to 18 s of nothing at the start of every
    # yt-dlp download.
    started: float = 0.0
    part: str = ""              # "picture" / "sound" while yt-dlp fetches that part
    step: str = ""              # "joining picture and sound", "making the MP3"
    # When that step began: "Making the MP3… 30 s" counted from the start of
    # the whole row, while the MP3 itself had taken 2 s (seen 2026-10-31).
    step_started: float = 0.0
    step_percent: float | None = None       # of that step, when it is measured (decision 33)
    # The files yt-dlp said it was writing, for this job only. After a Stop,
    # their unfinished pieces are removed -- and nothing else (`_leftovers`).
    destinations: list[Path] = field(default_factory=list, repr=False)
    writing: list[Path] = field(default_factory=list, repr=False)
    live: bool = False          # yt-dlp said it is recording a live stream
    limit_reached: bool = False # ...and its time limit ended it (on_live)
    # Stopped because Teleloadzai closed, not by the user: its half-written
    # file is KEPT, and the row offers Continue at the next start.
    interrupted: bool = False
    process: subprocess.Popen | None = field(default=None, repr=False)
    # Set by Stop, for the steps that hold no process: a server tool reading
    # the post, our own fetch of its file (runners.Request.stop).
    stop: threading.Event = field(default_factory=threading.Event, repr=False)
    # Which "name (2)" its file takes (dialogs.copy_number); the files it is
    # writing now, for the others; the files of the row it took the place of.
    copy: int = 1
    claims: set[str] = field(default_factory=set, repr=False)
    own_files: list[str] = field(default_factory=list, repr=False)
    own_at: float = 0.0
    replaces: list[str] = field(default_factory=list, repr=False)   # see _KEPT
    video: str = ""             # "Instagram:C1234" (ytdlp.kept_name)
    made: list[str] = field(default_factory=list, repr=False)       # see _KEPT
    made_whole: bool = False
    about: dict = field(default_factory=dict, repr=False)
    totals: dict = field(default_factory=dict, repr=False)
    # The names yt-dlp gives this run's files, when we read them ourselves
    # (_work, a row added with no title). [] = its title.
    names: list[str] = field(default_factory=list, repr=False)

    def _on_disk(self) -> dict:
        """For a row that has ended with files (a finished one, a live
        recording stopped): {"on_disk": files still there, "disk_bytes": their
        size}. A file moved or deleted since is said."""
        return _disk_fields(self.state, self.files, self.pieces)

    def disk_copy(self) -> tuple:
        """What the disk questions need, copied (asked outside the lock)."""
        return self.state, list(self.files), list(self.pieces)

    @property
    def ending(self) -> str:
        return formats.ending(self.mode, self.fmt)

    @property
    def format_name(self) -> str:
        return formats.name(self.mode, self.fmt)

    def as_dict(self, disk: bool = True) -> dict:
        """What the UI sees. The process handle never leaves this module."""
        return {
            "id": self.id, "url": self.url, "mode": self.mode, "format": self.ending, "format_name": self.format_name, "quality": self.quality,
            "title": self.title, "folder": self.folder, "target": self.target,
            "tool": self.tool, "force": self.force, "skipped": self.skipped,
            "skip_reason": self.skip_reason, "skip_kind": self.skip_kind,
            "state": self.state, "percent": self.percent, "speed": self.speed,
            "eta": self.eta, "done_bytes": self.done_bytes, "total_bytes": self.total_bytes,
            "estimated": self.estimated, "files": self.files, "error": self.error,
            "items": self.items,
            "group": self.group, "group_title": self.group_title, "group_index": self.group_index,
            "post_part": self.post_part,
            # The first row of a split post: its "Download again" fetches
            # the whole post, and says so.
            "post_head": bool(self.group) and self.group == self.id,
            "note": self.note,
            # Asked to the disk at each refresh, like the finished files: a
            # piece the user deleted is no longer said.
            # A finished row's files as they are NOW on the disk: how many are
            # still there, and their size -- asked to the files themselves,
            # never remembered (the compact finished row, 2026-10-24). With
            # `disk` False, the caller asks them itself, outside its lock.
            **(_disk_fields(self.state, self.files, self.pieces) if disk else {"pieces_on_disk": 0}),
            # The PATH never leaves this module -- only whether cookies were
            # used, and the reason when they were not.
            # Either road counts. Saying "no cookies" after a job that used
            # them as a header would be a small lie the user cannot check.
            "with_cookies": bool(self.cookie_file) or (self.cookie_header and not self.no_login_given),
            "cookie_note": self.cookie_note,
            "platform": self.platform,
            # Did the tool itself blame a missing log-in? Only then may the
            # page say an account is needed rather than merely offer one.
            "needs_login": bool(self.error) and cookies.needs_login(self.error),
            # What the error means -- only for errors we have really met
            # (decision 38). {"known": False} makes the page say so honestly.
            "explain": explain.explain(self.error, self.tool),
            "error_from_tool": self.error_from_tool,
            "tool_version": self.tool_version,
            # Seconds since it started, measured here: the page and this
            # server share a clock, but the server is the one that knows.
            "elapsed": int(time.time() - self.started)
                       if self.state == RUNNING and self.started else 0,
            "part": self.part,
            "step": self.step,
            "step_percent": self.step_percent if self.step else None,
            "step_elapsed": int(time.time() - self.step_started)
                            if (self.state == RUNNING or _making(self)) and self.step
                            and self.step_started else 0,
            "making": _making(self),
            # A live recording and its limit: the row said "Downloading" over
            # an empty bar, never "live" nor "of 60 min" (loop round 2,
            # 2026-10-23). A Twitch replay or clip has no limit: `recorded`,
            # its row counts what has arrived.
            "live": self.live or self.tool == "streamlink",
            "recorded": self.tool == "streamlink" and not runners.takes_limit(self.tool, self.url),
            "limit_minutes": self.limit_minutes,
            "interrupted": self.interrupted,
            "subs": self.subs, "sub_lang": self.sub_lang,
        }


class Queue:
    """Holds the jobs and decides when each one starts."""

    def __init__(self, max_parallel: Callable[[], int], store: Path | None = None) -> None:
        self._max_parallel = max_parallel
        self._jobs: dict[str, Job] = {}
        self._order: list[str] = []          # oldest first
        # Unfinished rows taken off the list, for the pieces they left: the
        # same link pasted again found its own half file, took it for another
        # video's and became "name (2)" (audit of 2026-12-22, round 6).
        self._gone: list[Job] = []
        self._lock = threading.RLock()
        self._workers: set[threading.Thread] = set()
        # Tools being updated: their waiting jobs do not start meanwhile.
        self._held: set[str] = set()
        # Where the list is kept between two runs (None: not kept, in tests).
        self._store = store
        self._save_lock = threading.Lock()
        # Said once on the page when the kept list could not be read.
        self.load_problem = ""
        self.save_problem = ""          # the last save Windows refused, said on the page
        self._store_blocked = False    # a bad list that could not be set aside

    # -- the list kept between two runs ---------------------------------------

    def load(self) -> None:
        """Bring back the list of the last run. A row that was waiting or
        running then (a crash, a closed console) comes back interrupted:
        nothing starts by itself (the user's choice, 2026-10-24)."""
        if self._store is None or not self._store.is_file():
            return
        try:
            data = json.loads(self._store.read_text(encoding="utf-8"))
            rows = data["jobs"]
            gone = [Job(**{k: row[k] for k in _KEPT if k in row}) for row in data.get("gone") or []]
            loaded = []
            for row in rows:
                kept = {k: row[k] for k in _KEPT if k in row}
                if kept.get("cut_making"):
                    _drop_half_sound(kept)
                if not isinstance(kept.get("ended_at", 0.0), (int, float)):
                    del kept["ended_at"]        # a damaged date: counted from now
                job = Job(**kept)
                # A row saved before these fields (2026-12-10): read once from
                # its sentence, which was always English then.
                if "skip_kind" not in row and job.skip_reason:
                    here = "already in this folder" in job.skip_reason
                    job.skip_kind = ("here_but" if here and " but " in job.skip_reason
                                     else "here" if here else "history")
                if "moves_later" not in row:
                    job.moves_later = "at the next start" in job.error
                if "recording_held" not in row:
                    job.recording_held = "still in the folder as" in job.error
                killed = job.state in ACTIVE_STATES
                if killed:
                    job.state, job.interrupted = CANCELLED, True
                # Their old video, set aside when the app was cut (or one
                # Windows held then): given back, or gone if the new one came.
                _old_files_back(job)
                if job.interrupted:
                    _drop_half_tags(job)
                if job.interrupted and job.cut_making and job.files:
                    # Its time limit was reached and its MP3 was being made:
                    # the recording is whole (audit of 2026-12-22).
                    if job.files[0].endswith(".ts") and not job.note:
                        job.note = tr("What was recorded before {app} closed was kept as a .ts file. It plays in VLC.")
                    job.live_parts = []
                elif job.interrupted and job.live and job.live_parts and (killed or job.recording_held):
                    # Killed while recording: Continue reused the same "Save as"
                    # name and started it again from zero, the 10 minutes never
                    # said (round 38 of the hunt).
                    _rescue_recording(job)
                else:
                    job.live_parts = []
                # Every row, not only the active ones: a row the app's closing
                # stopped while waiting (or whose worker took over 8 s) was
                # saved CANCELLED with its videos still "Waiting" (round 3 of
                # the hunt, 2026-11-22). Only an ended row's running or
                # waiting videos change.
                _end_items(job)
                loaded.append(job)
        except (OSError, ValueError, KeyError, TypeError) as problem:
            # Never a silent empty list (decision 34): the file is kept aside
            # under another name, and the page says so once.
            # A name of its own each time: a second bad file never replaces
            # the first one kept (hunt of 2026-10-31).
            aside, number = self._store.with_name("jobs (unreadable).json"), 2
            while aside.exists():
                aside, number = self._store.with_name(f"jobs (unreadable {number}).json"), number + 1
            try:
                os.replace(self._store, aside)
            except OSError as moved:
                # Not set aside: then it must not be written over either.
                self._store_blocked = True
                self.load_problem = tr("The list of your last downloads could not be read "
                                       "({why}) or moved ({why_not}). It stays in {folder}. "
                                       "New downloads will not be kept in it.",
                                       why=type(problem).__name__, why_not=moved.strerror,
                                       folder=self._store.parent)
                return
            self.load_problem = tr("The list of your last downloads could not be read "
                                   "({why}). It was kept as {file}.",
                                   why=type(problem).__name__, file=aside.name)
            return
        with self._lock:
            self._gone = [job for job in gone if _old_files_back(job) or any(
                os.path.isfile(p) or not os.path.exists(Path(p).anchor) for p in job.pieces)]
            for job in loaded[-HISTORY_LIMIT:]:
                self._jobs[job.id] = job
                self._order.append(job.id)

    def _date_the_ends(self) -> None:
        """Every ended row has its date, a running one none. A row from before
        this date existed counts from now; so does a date in the future (the
        PC's clock was wrong): it would never leave. Lock held."""
        now = time.time()
        for job in self._jobs.values():
            if job.state in ACTIVE_STATES:
                job.ended_at = 0.0
            elif not job.ended_at or job.ended_at > now:
                job.ended_at = now

    def save(self) -> None:
        """Write the list, newest HISTORY_LIMIT rows, to a temporary file
        first, then put it in place: a crash mid-write never leaves half a
        list (CLAUDE.md §2.2)."""
        if self._store is None or self._store_blocked:
            return
        # The list is taken INSIDE the save lock: taken outside, two downloads
        # ending together could write the older list last, and after a crash
        # a finished row came back "interrupted" (hunt of 2026-10-31).
        with self._save_lock:
            with self._lock:
                self._date_the_ends()
                # The oldest finished rows go first; a row in progress never
                # does. Failed and interrupted rows go last -- each is the
                # only pointer to its unfinished pieces -- and a post's rows go
                # together: its first row went, the others stayed with no
                # "Download again" (hunt of 2026-11-08). Said in the Console.
                extra = len(self._order) - HISTORY_LIMIT
                if extra > 0:
                    def keep_longer(i: str) -> bool:
                        return self._jobs[i].state == ERROR or self._jobs[i].interrupted
                    # Nor a stopped recording still being made (round 36).
                    ended = [i for i in self._order if self._jobs[i].state not in ACTIVE_STATES
                             and not _making(self._jobs[i])]
                    gone: list[str] = []
                    for job_id in sorted(ended, key=keep_longer):      # stable: oldest first in each
                        if len(gone) >= extra:
                            break
                        if job_id in gone:
                            continue
                        group = self._jobs[job_id].group
                        post = group and group in self._jobs and self._jobs[group].group == group \
                            and self._jobs[group].state not in ACTIVE_STATES
                        gone += [i for i in self._order if i not in gone
                                 and (i == job_id or (post and self._jobs[i].group == group))]
                    failed = sum(1 for i in gone if keep_longer(i))
                    self._forget(gone)
                    if failed:
                        console.add("app", tr_n(
                            failed, "{app}: the list keeps {rows} rows: {n} old failed or cut-off download left it.",
                            "{app}: the list keeps {rows} rows: {n} old failed or cut-off downloads left it.",
                            rows=HISTORY_LIMIT), "err")
                rows = [{k: getattr(self._jobs[i], k) for k in _KEPT} for i in self._order]
                for row in rows:        # in the file only: here, it may still end well
                    mine = self._jobs[row["id"]]
                    row["cut_making"] = row["cut_making"] or _making(mine) or (
                        mine.state == RUNNING and mine.limit_reached and bool(mine.files))
                gone_rows = [{k: getattr(job, k) for k in _KEPT} for job in self._gone]
            text = json.dumps({"version": 1, "jobs": rows, "gone": gone_rows}, ensure_ascii=False, indent=1)
            temp = self._store.with_name(self._store.name + ".tmp")
            try:
                self._store.parent.mkdir(parents=True, exist_ok=True)
                temp.write_text(text, encoding="utf-8")
                os.replace(temp, self._store)
                self.save_problem = ""
            except OSError as problem:
                # The downloads go on; only the memory of them is not kept --
                # said on the page and the Console, not only printed where no
                # one looks (silent-failure hunt, 2026-11-22).
                try:
                    temp.unlink(missing_ok=True)
                except OSError:
                    pass
                said = tr("The list of your downloads could not be saved ({why}). "
                          "Downloads go on, but after a restart the list may be older.",
                          why=problem.strerror or problem)
                if said != self.save_problem:
                    console.add("app", f"{APP_NAME}: {said}", "err")
                self.save_problem = said
                print(said)

    def rescued(self, saved: list[tuple[str, Path]], stuck: set[str] = frozenset()) -> None:
        """Rows whose file the start-up sweep saved from a crash: done, with
        that file -- "Continue" made a second copy, "name (2)" (hunt of
        2026-10-31)."""
        ended_here = set()
        with self._lock:
            for job_id, path in saved:
                job = self._jobs.get(job_id) if job_id else None
                if job is None or not path.is_file():
                    continue
                if job_id in ended_here:        # its next file
                    job.files.append(str(path))
                    continue
                if not job.interrupted:
                    # A stopped or failed row whose file could not be put in
                    # the folder then: it is there now. The row kept saying
                    # "It is moved there at the next start", its list without
                    # the file (round 17 of the hunt).
                    if job.state in (CANCELLED, ERROR):
                        if str(path) not in job.files:
                            job.files.append(str(path))
                        if job_id in stuck:
                            continue    # another of its files is still held: its sentence stays
                        if job.state == CANCELLED and job.moves_later:
                            job.error, job.moves_later = "", False  # done: "Saved before it stopped" lists it
                        elif job.state == ERROR and job.moves_later:
                            # Failed only at the move, the download whole: it is
                            # in the folder now. Left red with its promise and a
                            # Retry, it invited a second download (round 18).
                            job.state, job.error, job.moves_later = DONE, "", False
                            job.ended_at = 0.0      # it ends now, not when it failed
                            job.note = tr("Put in the folder at this start.")
                    continue
                if str(path) not in job.files:
                    job.files.append(str(path))
                if job.tool in POST_TOOLS:
                    # A post cut after 2 of its 5 pictures said "Done", with no
                    # way to the others (audit of 2026-12-22, round 6).
                    job.made.append(str(path))
                    continue            # "Continue" gets the rest
                if job_id in stuck:
                    continue            # a file still held: not done, "Continue" stays
                job.state, job.interrupted, job.ended_at = DONE, False, 0.0
                ended_here.add(job_id)
                job.note = (tr("{app} closed during this download: only what came before is saved.")
                            if job.tool in runners.LIVE_RECORDERS
                            else tr("Saved from the download cut off last time."))
                if (job.mode == "mp3" or job.fmt) and path.suffix.lower() != f".{job.ending}":
                    job.note += " " + tr("The {format} was not made.", format=job.format_name)
        self.save()

    def unfinished(self) -> int:
        """Downloads waiting or running now: asked before the window closes."""
        with self._lock:
            return sum(1 for j in self._jobs.values() if j.state in ACTIVE_STATES or _making(j))

    def making(self) -> int:
        """Stopped recordings still being made (counted in `unfinished`): the
        close box says what closing does to them (round 34)."""
        with self._lock:
            return sum(1 for j in self._jobs.values() if _making(j))

    def targets_in_use(self, besides: str = "") -> set[str]:
        """The files that waiting or running jobs will write. Windows only
        asks about a file already on the disk: two untitled videos of
        "Choose for each" both got "unknown.mp4", and the second replaced the
        first while both rows said done (hunt of 2026-10-31). A job with no
        "Save as" name counts by its title, the name its program will most
        likely give: a later "Save as" of the same title replaced it."""
        with self._lock:
            return self._taken(besides)

    def _taken(self, besides: str) -> set[str]:
        from .dialogs import safe_filename, without_media_ending
        taken = set()
        for job_id, job in self._jobs.items():
            if job.state not in ACTIVE_STATES or job_id == besides:
                continue
            if job.target:
                taken.add(_same_path(job.target))
            elif job.title:
                stem = safe_filename(without_media_ending(job.title), fallback="")
                if stem:
                    taken.add(_same_path(str(Path(job.folder) / f"{stem}.{job.ending}")))
        return taken

    # -- public ------------------------------------------------------------

    def add(self, url: str, mode: str, quality: str, title: str, folder: Path,
            target: Path | None = None, force: bool = False,
            tool: str = "yt-dlp", limit_minutes: int = 60,
            cookie_file: Path | None = None, cookie_note: str = "",
            platform: str = "", cookie_header: bool = False,
            replace: str = "", subs: str = "", sub_lang: str = "",
            cover: str = "", cover_file: str = "", artist: str | None = None,
            items: list[str] | None = None,
            group: tuple[str, str, int] | None = None, fmt: str = "") -> Job | None:
        """Queue a download. With ``replace``, it takes the place of that
        finished job -- same id, same spot in the list -- instead of adding a
        row: a Retry used to leave the failed row behind, one more each time.
        Returns None when ``replace`` is unknown or still running.

        ``items``: the titles of a playlist, as the card read them, so every
        video is listed and waiting from the start. A Retry keeps the old
        row's titles, every item waiting again."""
        job = Job(
            id=replace or uuid.uuid4().hex[:12], url=url, mode=mode, quality=quality,
            title=title, folder=str(target.parent if target else folder),
            target=str(target) if target else "", force=force, tool=tool,
            limit_minutes=limit_minutes,
            cookie_file=str(cookie_file) if cookie_file else "",
            cookie_note=cookie_note, platform=platform,
            cookie_header=cookie_header, subs=subs, sub_lang=sub_lang,
            cover=cover, cover_file=cover_file, artist=artist, fmt=fmt,
        )
        if group:
            job.group, job.group_title, job.group_index = group
        before = self._jobs.get(replace) if replace else None
        if before and before.state not in ACTIVE_STATES:
            _old_files_back(before)             # outside the lock: it may wait
        if target and target.is_file():         # Windows asked about this one
            job.replaces = [str(target)]
        with self._lock:
            # Checked and added in one step: two requests at once cannot both
            # pass with the same file.
            if target and target_clashes(str(target), self._taken(replace)):
                raise TargetInUse(Path(target).name)
            # The same link, the same format, the same folder, no "Save as"
            # name: both runs would name the file from the title and write it
            # at once (round 8 of the hunt, 2026-11-22).
            if not target and any(j.state in ACTIVE_STATES and j.id != replace and not j.target
                                  and _same_video(j, job) and (j.mode, j.fmt) == (mode, fmt) and j.folder == job.folder
                                  for j in self._jobs.values()):
                raise SameVideoBusy()
            if replace:
                old = self._jobs.get(replace)
                # Nor a stopped recording still being made: its worker would
                # put the file on a row gone (round 34 of the hunt).
                if old is None or old.state in ACTIVE_STATES or _making(old):
                    return None
                if items is None and job.tool == "yt-dlp":
                    items = [item.get("title", "") for item in old.items]
                if old.group and old.group == old.id:
                    # "Download again" on a split post fetches the whole post:
                    # its other picture rows go once the new run has it, and
                    # it splits again. Removed here, a failed run left the
                    # post with no rows but its failure (hunt of 2026-11-08).
                    job.old_parts = old.group
                    job.title = old.group_title     # the post's name, not its 1st file's
                elif old.old_parts:
                    # Its "Download again" failed: the Retry still owes the
                    # post's old rows their removal once it succeeds.
                    job.old_parts, job.title = old.old_parts, old.title
                elif not group:             # a Retry stays in its playlist
                    job.group, job.group_title, job.group_index = (
                        old.group, old.group_title, old.group_index)
                # This very link was refused for an account before: a success
                # now, with the log-in's cookies, proves that log-in (round 21
                # -- a public video "proved" a log-in nobody made).
                job.refused_for_login = bool(old.error) and cookies.needs_login(old.error)
                job.pieces = list(old.pieces)       # what its last try left (drop_cut_pieces)
                job.totals = dict(old.totals)
                if (not force and old.state != DONE
                        and (old.tool, old.mode, old.fmt, old.quality)
                        == (job.tool, job.mode, job.fmt, job.quality)):
                    # Finished by a run cut later: this row's, not files that
                    # were "already there" (audit of 2026-12-22, round 6).
                    job.made, job.made_whole, job.about = list(old.made), old.made_whole, dict(old.about)
                job.copy = old.copy
                # Its own files still, when a "Download again" failed since
                # (audit of 2026-12-22: the Retry made a "name (3)").
                job.video = old.video
                # All of them: after a Stop the row names only the videos that
                # came, and the next try lost the others. A plain Retry too:
                # one of them may still be held aside (tier A).
                job.replaces = list(dict.fromkeys([*job.replaces, *old.replaces, *(old.files if force else [])]))
                job.own_files, job.own_at = ((list(old.files), old.ended_at) if old.files and not old.skipped
                                             else (list(old.own_files), old.own_at))
                self._jobs[replace] = job           # its place in _order stays
            else:
                # The same link pasted again instead of pressing Continue. In
                # another size, its pieces are another file's: not taken up.
                for other in (*self._gone, *self._jobs.values()):
                    if (other.state not in ACTIVE_STATES and _same_video(other, job)
                            and (other.folder, other.mode, other.fmt, other.quality)
                            == (job.folder, job.mode, job.fmt, job.quality)):
                        job.pieces += other.pieces
                        job.totals.update(other.totals)
                self._jobs[job.id] = job
                self._order.append(job.id)
            if items:
                job.items = [_item(str(title)[:300]) for title in items[:ITEMS_KEPT]]
        self._pump()
        self.save()
        return job

    def _owner(self, job: Job, path: Path) -> str:
        """Whose is this file: "mine" (this row's link made it), "other"
        (another link made it, or is writing it now, or left it half done), ""
        (the list does not know: the user's, or a row gone)."""
        here, there = _same_path(str(path)), path.exists()
        with self._lock:
            if any(other.id != job.id and other.state in ACTIVE_STATES
                   and (here in other.claims or (other.target and _same_path(other.target) == here))
                   for other in self._jobs.values()):
                return "other"
            if not there:
                # yt-dlp takes up any ".part" of the name: half of one video
                # and half of another, "Done" (audit of 2026-12-22).
                # Ours: the files this row was writing, and what is beside them
                # ("name.f137.mp4.part-Frag6.part" after a crash).
                ours = {_same_path(re.sub(r"\.(?:part|ytdl)$", "", p)) for p in job.pieces}
                # Never the pieces of this video in another size, for an MP4:
                # taken up, half a sound was finished as "Done" (seen
                # 2026-12-23). The other formats' files carry a tag: nothing mixes.
                if job.ending != "mp4":
                    ours |= {_same_path(re.sub(r"\.(?:part|ytdl)$", "", p))
                             for other in (*self._gone, *self._jobs.values())
                             if other.id != job.id and other.state not in ACTIVE_STATES and _same_video(other, job)
                             for p in other.pieces}
                strange = job.tool == "yt-dlp" and any(
                    here not in ours and not here.startswith(tuple(f"{p}.part" for p in ours) + tuple(f"{p}.ytdl" for p in ours))
                    for here in map(_same_path, _pieces_of(path)))
                return "other" if strange else ""
            # The last one who wrote it: a file deleted since gives its name
            # away. A row that said "already there" made nothing.
            made = [(job.own_at, True)] if here in map(_same_path, job.own_files) else []
            for other in self._jobs.values():
                if other.id == job.id:
                    continue
                if not other.skipped and here in map(_same_path, other.files):
                    made.append((other.ended_at, _same_video(other, job)))
                elif here in map(_same_path, other.own_files):
                    made.append((other.own_at, _same_video(other, job)))
        return ("mine" if max(made)[1] else "other") if made else ""

    def _take_name(self, job: Job) -> None:
        """A yt-dlp row about to run: its file's name, "name (2)" when another
        link's video has it (the user, 2026-12-22). yt-dlp names its file from
        the title: two different videos of one title wrote one file, and one
        was lost (rounds 30 and 3 of the audits)."""
        from .dialogs import PathTooLong, copy_number, name_room, numbered

        # Cut as yt-dlp cuts it: two long titles that differ only at the end
        # ("… p01", "… p02") get ONE name in a deep folder (2026-12-22, seen).
        try:
            room = name_room(Path(job.folder))
        except PathTooLong:
            room = None                 # the run says it
        with self._lock:
            if not job.target and any(
                    j.state in ACTIVE_STATES and j.id != job.id and not j.target and j.claims
                    and _same_video(j, job) and (j.mode, j.fmt, j.folder) == (job.mode, job.fmt, job.folder)
                    for j in self._jobs.values()):
                # Two "Share" links of one video, added before either was read.
                raise ytdlp.DownloadFailed(tr(
                    "This video is already downloading to this folder. Wait for it to end, "
                    "or choose another folder."))
            stems = [ytdlp.file_stem(t, room) for t in job.names or [job.title] if t]
            if job.target or not stems:
                return

            def paths(number: int) -> list[Path]:
                return [Path(job.folder) / f"{numbered(s, number)}.{job.ending}" for s in stems]

            job.copy = copy_number(paths, lambda path: self._owner(job, path), job.copy)
            job.claims = {_same_path(str(path)) for path in paths(job.copy)}

    def _drop_cut_pieces(self, job: Job) -> None:
        """`ytdlp.drop_cut_pieces` for the pieces of this row's earlier tries
        -- and, for a "Save as" name, those any ended row left under it: with
        --force-overwrites yt-dlp adds the new video after them. Never the
        pieces of a name another row is writing now."""
        with self._lock:
            active = [Path(p).stem + "." for j in self._jobs.values() if j.id != job.id
                      and j.state in ACTIVE_STATES and j.folder == job.folder
                      for p in (j.claims or ({_same_path(j.target)} if j.target else ()))]
            pieces = list(job.pieces)
            if job.target:
                under = _same_path(str(Path(job.target).with_suffix(""))) + "."
                pieces += [p for j in (*self._gone, *self._jobs.values()) if j.id != job.id and j.state not in ACTIVE_STATES
                           for p in j.pieces if _same_path(p).startswith(under)]
        ytdlp.drop_cut_pieces([Path(p.removesuffix(".ytdl")) for p in dict.fromkeys(pieces) if p.endswith(".ytdl")
                               and not os.path.normcase(Path(p).name).startswith(tuple(active))])

    def _renamed(self, job: Job, made: list[Path]) -> str:
        """The row's words for a file saved as "name (2)" beside another
        link's video, whatever the program: its name is not the title. Not
        for a video whose own title ends that way ("Trailer (2)")."""
        if job.tool == "yt-dlp" and job.copy == 1:
            return ""
        for path in made:
            plain = re.fullmatch(r"(.+) (\(\d+\))", path.stem)
            if (plain and not (job.tool != "yt-dlp" and job.title.rstrip().endswith(plain[2]))
                    and self._owner(job, path.with_name(plain[1] + path.suffix)) == "other"):
                used = plain[1] + path.suffix
                if not path.with_name(used).exists():       # its pieces only
                    return tr("Saved as “{name}”: an unfinished download has the name “{plain}”.",
                              name=path.name, plain=used)
                return tr("Saved as “{name}”: the name “{plain}” was already used in this folder.",
                          name=path.name, plain=used)
        return ""

    def _split_post(self, job: Job) -> None:
        """A post of several files ends as one row per file (the user,
        2026-11-01: "always one video by one video", for every program).
        XHS-Downloader and gallery-dl fetch a whole post in one run and name
        each file only at the end (seen 2026-10-31), so the rows are made
        here, once it is over, under one label: the post's name. Lock held."""
        if job.tool not in POST_TOOLS or job.skipped or len(job.files) < 2:
            return
        files = list(job.files)
        job.group, job.group_title, job.group_index = job.id, job.title or tr("Post"), 1
        job.files, job.title = files[:1], Path(files[0]).stem
        at = self._order.index(job.id)
        for k, path in enumerate(files[1:], start=2):
            part = Job(id=uuid.uuid4().hex[:12], url=job.url, mode=job.mode, fmt=job.fmt, quality=job.quality,
                       title=Path(path).stem, folder=job.folder, tool=job.tool,
                       platform=job.platform, state=DONE, percent="100%", files=[path],
                       group=job.group, group_title=job.group_title, group_index=k,
                       post_part=True, note=job.note,
                       cover=job.cover, cover_file=job.cover_file, artist=job.artist)   # the run's note is every file's
            self._jobs[part.id] = part
            self._order.insert(at + k - 1, part.id)

    def all(self) -> list[dict]:
        """Newest first, which is the order the UI shows."""
        with self._lock:
            order = [self._jobs[i] for i in reversed(self._order)]
            rows = [job.as_dict(disk=False) for job in order]
            copies = [job.disk_copy() for job in order]
            # A waiting download whose program is being updated says so: it
            # sat as a bare "Waiting" while the update waited (hunt round 2,
            # 2026-11-15). FFmpeg serves every download (`_pump`).
            for row in rows:
                row["updating"] = row["state"] == WAITING and (
                    row["tool"] in self._held or "ffmpeg" in self._held)
        # The disk is asked AFTER the lock: one stat per file of 500 rows, on
        # a slow network folder, held the lock for seconds every refresh --
        # progress, Stop and the update's wait all stalled (round 32).
        for row, copy in zip(rows, copies):
            row.update(_disk_fields(*copy))
        return rows

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def cancel(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.state not in ACTIVE_STATES:
                return False
            waiting = job.state == WAITING
            job.state = CANCELLED
            job.stop.set()
            if waiting:
                # No worker will end its videos: each kept "Waiting" under a
                # stopped row (silent-failure hunt, 2026-11-22).
                _end_items(job)
            process = job.process
        if process and process.poll() is None:
            stop_tree(process)      # the worker sees CANCELLED and stays quiet
        self._pump()
        self.save()
        # A waiting row has no worker to do it: held "ended" messages stayed
        # held and were counted again with a later one (round 40 of the hunt).
        notify.check()
        return True

    def cancel_all(self) -> int:
        """The list's "Stop all": what each row's Stop does, for every running
        or waiting row at once (the GUI study, 2026-11-21: 20 rows meant 20
        Stops). All are marked first, so a waiting one cannot start while the
        others stop. Not `stop_all`: that one is the app closing, and keeps
        each row as Interrupted to continue later."""
        with self._lock:
            active = [self._jobs[i] for i in self._order if self._jobs[i].state in ACTIVE_STATES]
            for job in active:
                waiting = job.state == WAITING
                job.state = CANCELLED
                job.stop.set()
                if waiting:
                    _end_items(job)     # no worker will (as in cancel)
            processes = [job.process for job in active]
        for process in processes:
            if process and process.poll() is None:
                stop_tree(process)  # each worker sees CANCELLED and stays quiet
        self._pump()
        self.save()
        notify.check()          # as in cancel (round 40)
        return len(active)

    # Retry lives in server.py now (`queue_download(..., replace=)`): it must
    # decide the cookies from the CURRENT settings, which this module does not
    # read. Copying the failed attempt's choice made a Retry after a log-in
    # run without the log-in (found 2026-09-23).

    def busy(self, tool_id: str) -> int:
        """How many running downloads use this tool now. FFmpeg serves them
        all (joining, MP3), so every running download counts for it.
        Decision 19, changed 2026-10-21: a tool is never updated while it
        downloads -- and only that tool waits, not the others."""
        # A stopped live recording still being made into its MP4 / MP3 uses
        # FFmpeg (and its program) for up to 30 minutes: an update did not
        # wait, failed on "in use by another program" -- our own (round 50).
        with self._lock:
            return sum(1 for j in self._jobs.values() if (j.state == RUNNING or _making(j))
                       and (j.tool == tool_id or tool_id == "ffmpeg"))

    def hold(self, tool_id: str) -> None:
        """No new download of this tool starts until `release`."""
        with self._lock:
            self._held.add(tool_id)

    def held(self, tool_id: str) -> bool:
        """This tool is being installed or updated now (`hold`)."""
        with self._lock:
            return tool_id in self._held or (tool_id == "ffprobe" and "ffmpeg" in self._held)

    def release(self, tool_id: str) -> None:
        with self._lock:
            self._held.discard(tool_id)
        self._pump()

    def rescue_recording(self, job_id: str) -> None:
        """Before "Continue": the drive of a cut recording may be back, and a
        new recording under the same name would write over it."""
        with self._lock:
            job = self._jobs.get(job_id)
            if job is not None and job.interrupted and job.live_parts:
                _rescue_recording(job)

    def keep_as_recorded(self, job_id: str) -> None:
        """An interrupted live row whose recording was kept, once a new
        recording of it started: it stays as "Recorded", its "Continue" gone
        (round 40 of the hunt). A failed one too: left red, each "Retry
        failed" recorded the live once more (2026-12-23)."""
        with self._lock:
            job = self._jobs.get(job_id)
            # A failed one: a live only. A replay that broke off is no whole
            # recording, and N_m3u8DL-RE's would say "Stopped" (round 4).
            if job is not None and (job.state == CANCELLED or (job.state == ERROR and job.live and (
                    job.tool == "yt-dlp" or runners.takes_limit(job.tool, job.url)))):
                if job.state == ERROR and not job.recording_held:
                    job.error = ""
                job.state, job.interrupted = CANCELLED, False
        self.save()

    def without_log_ins(self) -> int:
        """“Use my log-ins” switched off: the waiting rows start without them.
        The cookies were decided when each row was added, and the rows still
        waiting started later with the account the user had just paused, no
        row saying so (decision 36: off pauses both roads; round 36 of the
        hunt). A running download keeps what it started with."""
        changed = 0
        with self._lock:
            for job in self._jobs.values():
                if job.state == WAITING and (job.cookie_file or job.cookie_header):
                    job.cookie_file, job.cookie_header = "", False
                    job.cookie_note = tr("“Use my log-ins” was switched off")
                    changed += 1
        if changed:
            self.save()
        return changed

    def wake(self) -> None:
        """Start what may start now: "Downloads at the same time" raised left
        the waiting rows waiting until a running one ended -- for ever behind a
        live recording (round 10 of the hunt, 2026-11-22)."""
        self._pump()

    def stop_all(self) -> int:
        """Stop every job, waiting or running. Used when the app closes:
        until 2026-10-18 a download went on unseen after the window closed,
        and yt-dlp wrote its cookie jar back after "Forget when I close".
        Since 2026-10-24 each one is marked INTERRUPTED: it keeps its
        half-written file and comes back at the next start, to continue."""
        with self._lock:
            active = [i for i in self._order if self._jobs[i].state in ACTIVE_STATES]
            making = [self._jobs[i] for i in active if self._jobs[i].state == RUNNING
                      and self._jobs[i].limit_reached and self._jobs[i].files]
            for job_id in active:           # waiting ones first: none may start
                self._jobs[job_id].state = CANCELLED
                self._jobs[job_id].interrupted = True
                self._jobs[job_id].stop.set()
            processes = [self._jobs[i].process for i in active]
            workers = list(self._workers)
        for process in processes:
            if process and process.poll() is None:
                stop_tree(process)
        # A few seconds for each worker to clean its work folder: these are
        # daemon threads, and the app's exit used to cut them off half-way.
        # What is still left is dealt with at the next start.
        deadline = time.time() + 8
        for worker in workers:
            worker.join(max(0.0, deadline - time.time()))
        with self._lock:
            for job in making:
                # A recording whole, its MP3 being made: made in time, or cut
                # here -- the next start says so and removes the half MP3 (the
                # row had lost it, audit of 2026-12-22).
                if job.state == DONE:
                    job.interrupted = False
                else:
                    job.cut_making = True
        self.save()
        return len(active)

    def remove(self, job_id: str) -> bool:
        """Take ONE finished row off the list. A failed row whose link is the
        problem ("This video is private") had no button at all, and "Clear
        finished" took every other row with it (review of 2026-09-27)."""
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.state in ACTIVE_STATES or _making(job):
                return False
        _old_files_back(job)
        with self._lock:
            if self._jobs.get(job_id) is job and job.state not in ACTIVE_STATES:
                self._forget([job_id])
        self.save()
        return True

    def _forget(self, gone: list[str]) -> None:
        """Take these rows off the list; an unfinished one's pieces stay
        known (`_gone`). Lock held."""
        for job_id in gone:
            job = self._jobs.pop(job_id)
            self._order.remove(job_id)
            if (job.state != DONE and job.pieces) or any(ytdlp.aside_name(Path(f)).is_file() for f in job.replaces):
                self._gone.append(job)
        del self._gone[:-100]

    def _all_old_files_back(self) -> None:
        """Outside the lock: a held file is waited for a moment."""
        for job in list(self._jobs.values()):
            if job.state not in ACTIVE_STATES:
                _old_files_back(job)

    def clear_all(self) -> int:
        """Every ended row -- done, "already there", stopped AND failed: the
        list's "Remove all" (the user, 2026-10-26: three Bilibili failures took
        six clicks to clear). Never a running, waiting or interrupted one. The
        files stay on the disk: only the rows go."""
        self._all_old_files_back()
        with self._lock:
            ended = [i for i in self._order if self._jobs[i].state in (DONE, CANCELLED, ERROR)
                     and not self._jobs[i].interrupted and not _making(self._jobs[i])]
            self._forget(ended)
        self.save()
        return len(ended)

    def clear_finished(self, by_itself: bool = False, days: int = 0) -> int:
        """Done, "already there" and stopped rows -- never a failed one: its
        words and its Retry went with the rest in one click, and "finished"
        reads as "succeeded" (loop round 1, 2026-10-23). A failed row has
        its own Remove. Nor an interrupted one: it is not finished.
        ``by_itself``: the Settings choice, never a row that still points at a
        file to rescue; ``days``: only the rows that ended that long ago."""
        self._all_old_files_back()
        with self._lock:
            self._date_the_ends()
            before = time.time() - days * 86400
            finished = [i for i in self._order if self._jobs[i].state in ("done", "cancelled")
                        and not self._jobs[i].interrupted and not _making(self._jobs[i])
                        and not (by_itself and _still_owed(self._jobs[i]))
                        and (not days or self._jobs[i].ended_at <= before)]
            self._forget(finished)
        self.save()
        return len(finished)

    # -- inside ------------------------------------------------------------

    def _pump(self) -> None:
        """Start waiting jobs while there is a free slot."""
        with self._lock:
            running = sum(1 for j in self._jobs.values() if j.state == RUNNING)
            free = max(0, self._max_parallel() - running)
            starting = []
            for job_id in self._order:
                if free <= 0:
                    break
                job = self._jobs[job_id]
                if job.tool in self._held or "ffmpeg" in self._held:
                    continue            # its tool is being updated
                if job.state == WAITING:
                    job.state = RUNNING
                    job.started = time.time()
                    starting.append(job)
                    free -= 1

        for job in starting:
            worker = threading.Thread(target=self._work, args=(job,), daemon=True)
            with self._lock:
                self._workers.add(worker)
            worker.start()

    def _work(self, job: Job) -> None:
        # The Console page (2026-10-25): a title line, then what the program
        # says, then how it ended. The name, never a cookie path.
        from .platforms import tool_name
        console.add(job.id, f"{job.title or job.url} · {tool_name(job.tool)}", "head")

        def on_line(text: str) -> None:
            console.add(job.id, text)
            with self._lock:
                _read_item_line(job, text)

        def on_progress(progress: ytdlp.Progress) -> None:
            with self._lock:
                # A download line means the last step ("Making the MP3",
                # "Joining picture and sound") is over: in a post of several
                # videos it stayed on the row, video 5 downloading under
                # video 1's step and its growing seconds (round 14 of the hunt).
                job.step = ""
                job.percent, job.speed, job.eta = progress.percent, progress.speed, progress.eta
                job.part = progress.part
                job.done_bytes, job.total_bytes = progress.done, progress.total
                job.estimated = progress.estimated

        def on_step(step: str, percent: float | None = None) -> None:
            with self._lock:
                same = step == job.step
                if not same:
                    job.step_started = time.time()
                job.step, job.step_percent = step, percent
                if same and percent is not None:
                    return          # its measure moved: no second line, nothing to save
                made_now = _making(job)
            if made_now:
                # The list says it now, not at the end: the PC switched off
                # during these minutes left a row that named no file, gone at
                # the next start (audit of 2026-12-22).
                self.save()
            # TikTokDownloader and KS-Downloader print nothing we read: their
            # steps are what the console can say of them.
            console.add(job.id, step[:1].upper() + step[1:] + "…")

        def on_files(files: list[Path]) -> None:
            """A recording being made into its MP3: where it is NOW, in the
            list on the disk too -- closed or switched off then, the row named
            no file, or one already gone (audit of 2026-12-22)."""
            with self._lock:
                job.files = [str(p) for p in files]
            self.save()

        def on_start(process: subprocess.Popen) -> None:
            # It dies with Teleloadzai, even when the app is killed (children.py).
            children.bind(process)
            with self._lock:
                job.process = process
                # Cancelled while it was still starting up.
                if job.state == CANCELLED:
                    stop_tree(process)

        def on_destination(path: Path) -> None:
            with self._lock:
                job.destinations.append(path)
                live = job.live
                if live:
                    job.live_parts = [str(d) for d in job.destinations]
                else:
                    # Known after a crash too: Continue must not take up
                    # again a video that comes in pieces (drop_cut_pieces).
                    job.pieces += [str(path) + ending for ending in (".part", ".ytdl")
                                   if str(path) + ending not in job.pieces]
            self.save()         # a crash must not lose where the recording is

        def on_made(path: Path) -> None:
            """A file this run finished (not one that was already there), in
            the list on the disk at once: a crash before the cover was written
            left Continue with "already there" (audit, round 6)."""
            with self._lock:
                if str(path) not in job.made:
                    job.made.append(str(path))
            self.save()

        def on_total(name: str, total: int) -> None:
            with self._lock:
                job.totals[name] = total
            self.save()

        def on_title(title: str) -> None:
            """yt-dlp's own title, for a row added with none read (several
            links at once). A title the card read is never replaced."""
            with self._lock:
                if not job.title:
                    job.title = title
            self.save()

        def on_live() -> None:
            """yt-dlp is recording a live stream. The "Stop recording
            after" setting reached streamlink only, while Settings promised
            it for every live (round 7, 2026-10-18: a 1-minute limit, still
            recording after 80 s). Here it ends the recording itself, and
            the row ends DONE on the kept file, not "stopped"."""
            with self._lock:
                job.live = True
                job.live_parts = [str(d) for d in job.destinations]
            self.save()         # where the recording is, before a crash can come (round 38)
            if job.limit_minutes > 0:
                timer = threading.Timer(job.limit_minutes * 60, end_live)
                timer.daemon = True
                timer.start()

        def end_live() -> None:
            with self._lock:
                # Ended by itself, its file being made: nothing left to end.
                if job.state != RUNNING or job.step:
                    return
                job.limit_reached = True
                process = job.process
            if process and process.poll() is None:
                stop_tree(process)

        def on_writing(path: Path) -> None:
            with self._lock:
                job.writing.append(path)

        def on_final(path: Path) -> None:
            """yt-dlp's last word on a file: it and its subtitle files are
            the user's now, never a leftover (a Stop during the next video
            of the same run deleted them, hunt of 2026-11-08)."""
            def finished(piece: Path) -> bool:
                return piece == path or (piece.parent == path.parent
                    and piece.name.startswith(path.stem + ".")
                    and piece.suffix.lower() in (".srt", ".vtt", ".ass"))
            with self._lock:
                job.writing = [p for p in job.writing if not finished(p)]
                # Kept for the row: stopped or failed later in the run, it
                # says what stays in the folder ("Saved before it stopped"),
                # not a bare "Stopped" (hunt of 2026-11-08, round 3).
                if str(path) not in job.files:
                    job.files.append(str(path))

        def on_percent(percent: int) -> None:
            """The specialist tools give a bare number, not yt-dlp's three fields."""
            with self._lock:
                job.percent = f"{percent}%"

        def on_bytes(done: int, total: int) -> None:
            """Bytes from a specialist tool: our own fetch (with the size the
            site sent) or what grew in the folder (no size). The speed is
            measured over the last 5 s; the time left only with a size."""
            now = time.time()
            with self._lock:
                if done < job.done_bytes:
                    job.samples = []        # pieces joined into one file: restart
                job.samples = [s for s in job.samples if now - s[0] <= 5] + [(now, done)]
                first_time, first_done = job.samples[0]
                job.done_bytes, job.total_bytes = done, total
                if now - first_time >= 1:
                    job.speed = max(0.0, (done - first_done) / (now - first_time))
                if total and job.speed > 0:
                    job.eta = int((total - done) / job.speed)

        def read_key(cookie_file: Path | None) -> tuple:
            return cookie_file is not None, login.site_state(job.platform)

        def read_name(cookie_file: Path | None) -> None:
            """yt-dlp names the file from ITS title: the card's reading has
            it, else (several links at once, a playlist, whose list may say
            another one) the link is read BEFORE anything is written. Two
            videos of the same title wrote one file together, and one row said
            "Done" on that broken mix (audit of 2026-12-22, seen with the real
            yt-dlp). Then `_take_name`; the download reuses this reading."""
            known, video = ytdlp.kept_name(job.url, read_key(cookie_file))
            if known:
                with self._lock:
                    job.names, job.video = [known], video or job.video
                return
            on_step(tr("reading the link"))
            try:
                info = ytdlp.probe(job.url, cookie_file=cookie_file, keep_key=read_key(cookie_file),
                                   list_parts=False, on_start=on_start)
            except Exception:
                info = None         # the download meets the same problem, and says it
            with self._lock:
                job.process = None
                job.step = ""
                if job.state != RUNNING:
                    raise ytdlp.DownloadFailed("stopped")
                if info is None:
                    return
                job.names = list(info.names)
                job.video = ytdlp.kept_name(job.url, read_key(cookie_file))[1] or job.video
                if not info.is_playlist and info.names and not job.title:
                    job.title = info.names[0]
            self.save()

        def stopped_by_user() -> bool:
            with self._lock:
                return job.state == CANCELLED

        def run_tool(cookie_file: Path | None):
            if job.made_whole and job.made and all(os.path.isfile(f) for f in job.made):
                # Only the cover and the artist were left: nothing to download.
                with self._lock:            # no line of a program will say it
                    for item in job.items:
                        item["state"] = ITEM_DONE
                return ytdlp.DownloadResult([Path(f) for f in job.made], [], about={
                    Path(f): ytdlp.About(**facts) for f, facts in job.about.items()})
            job.made_whole = False
            if job.tool == "yt-dlp":
                if not job.target:
                    read_name(cookie_file)
                self._take_name(job)
                self._drop_cut_pieces(job)
                return ytdlp.download(
                    job.url, job.mode, Path(job.folder), copy=job.copy, fmt=job.fmt, stopped=stopped_by_user,
                    on_progress=on_progress, quality=job.quality, on_start=on_start,
                    out_path=Path(job.target) if job.target else None,
                    force=job.force, replaces=[Path(f) for f in job.replaces],
                    cookie_file=cookie_file, on_step=on_step,
                    on_destination=on_destination, on_writing=on_writing, on_final=on_final,
                    on_live=on_live, on_title=on_title, job_id=job.id,
                    on_made=on_made, on_total=on_total,
                    # 0: a half file whose announced size is not known.
                    totals={**{Path(p).name.removesuffix(".part"): 0 for p in job.pieces if p.endswith(".part")},
                            **job.totals},
                    subs=job.subs, sub_lang=job.sub_lang, on_line=on_line,
                    # Bilibili's main server cuts one AV1 1080p file: H.264 at
                    # the same height instead (the sign list, signs.json, reviewed).
                    prefer_codec=needs.ytdlp_prefer(job.platform, job.mode, job.quality),
                    # The card's reading, if fresh and read with the same
                    # cookies and log-in: the bar moves in ~1 s, not 5-7 s.
                    reuse_key=read_key(cookie_file),
                )
            else:
                # A specialist tool cannot be told an exact file name, so it
                # gets the folder the user chose and names the file itself.
                target = Path(job.target) if job.target else None
                return runners.run(
                    job.tool,
                    runners.Request(
                        url=job.url,
                        out_dir=target.parent if target else Path(job.folder),
                        out_name=target.stem if target else "",
                        out_file=target.name if target else "",
                        title=job.title,
                        mode=job.mode, quality=job.quality, fmt=job.fmt,
                        limit_minutes=job.limit_minutes, force=job.force,
                        cookie_file=cookie_file,
                        # TikTokDownloader wants a cookie STRING, not a file,
                        # so it cannot read `cookie_file`. This says it may
                        # ask for one.
                        cookie_header=job.cookie_header,
                        stop=job.stop,
                        subs=job.subs, sub_lang=job.sub_lang, job_id=job.id,
                        own_cover=job.mode == "mp4" and job.cover in ("", "video"),
                        owner=lambda path: self._owner(job, path),
                    ),
                    on_progress=on_percent, on_start=on_start, on_step=on_step,
                    on_bytes=on_bytes, on_line=on_line,
                )

        # yutto with the switch on but no Bilibili log-in saved runs with
        # nothing: decided BEFORE the run, so a failed or stopped row says it
        # too, not only a finished one (hunt round 2, 2026-11-15).
        if job.tool == "yutto" and job.cookie_header:
            try:
                job.no_login_given = not cookies.yutto_login_saved(True)
            except Exception:
                job.no_login_given = False
        try:
            # Each run gets its own copy of the cookie file: yt-dlp and
            # gallery-dl write their jar back when they exit (cookies.py).
            cookie_file = Path(job.cookie_file) if job.cookie_file else None
            with cookies.for_one_run(cookie_file) as run_cookies:
                result = run_tool(run_cookies)

            if job.tool == "yt-dlp":
                # Finished by this row's own cut run: not "already there".
                result.skipped[:] = [f for f in result.skipped if str(f) not in job.made]
            elif job.made:
                before = [Path(f) for f in job.made if os.path.isfile(f)]
                result.files[:] = [*before, *(f for f in result.files if f not in before)]
            with self._lock:
                fresh = [str(f) for f in result.files if f not in getattr(result, "skipped", [])]
                job.made, job.made_whole = fresh, bool(fresh) and not getattr(result, "skipped", [])
                job.about = {str(f): asdict(facts) for f, facts in (getattr(result, "about", None) or {}).items()}
            if fresh:
                self.save()

            # Every program's MP3 is asked, in the file itself, whether it got
            # its cover (Phase 2 item 5) -- not the log. Outside the lock:
            # ffprobe takes a moment per file.
            note = ""
            # Stop reaches the FFmpeg of the cover and the artist -- but not
            # on a recording Stop has just ended: that one is kept, its
            # choice still to be written.
            with self._lock:
                ended_by_stop = job.state == CANCELLED

            def stopped_now() -> bool:
                with self._lock:
                    return not ended_by_stop and job.state == CANCELLED

            cut_tags: list[str] = []

            def own_tags(made: list[Path]) -> str:
                said = runners.own_tags(
                    made, job.cover, job.cover_file, job.artist, on_step,
                    None if ended_by_stop else on_start, about=getattr(result, "about", None),
                    page=job.url, stopped=stopped_now, mode=job.mode, fmt=job.fmt)
                if stopped_now() and said:
                    cut_tags.append(said)
                return said

            if job.mode == "mp3":
                made = [f for f in result.files if f not in getattr(result, "skipped", [])]
                # The kbps only for yt-dlp: the other programs' MP3 is made
                # by our FFmpeg, always at the kbps asked (measured 2026-09-26
                # and again 2026-10-24).
                # The user's cover and artist first: what is asked to the file
                # next is the file as it ends.
                own = own_tags(made)
                note = " ".join(filter(None, [
                    ytdlp.kbps_note(made, job.quality) if job.tool == "yt-dlp" else "", own,
                    # No cover because the user wanted none: nothing to say.
                    ytdlp.cover_note(made) if job.cover != "none" else ""]))
            elif job.subs:
                # Subtitles asked: are they in the file / beside it (item 7)?
                made = [f for f in result.files if f not in getattr(result, "skipped", [])]
                note = ytdlp.subs_note(made, job.subs)
                # "Separate file" on a video already there: yt-dlp writes the
                # new .srt and leaves the video alone, so the row is not
                # "already there" -- and said "Done" as if the video came
                # (round 46 of the hunt). Said, per video.
                # Its exact name, as ytdlp gives it: "<video>.<language>.srt".
                # A prefix matched "Lesson 1" with "Lesson 1. Intro.en.srt"
                # (round 47).
                texts = {Path(f).name for f in made if Path(f).suffix.lower() == ".srt"}
                old = [Path(f) for f in getattr(result, "skipped", [])
                       if f"{Path(f).stem}.{job.sub_lang}.srt" in texts]
                if job.subs == "file" and old:
                    note = " ".join(filter(None, [note, tr_n(
                        len(old), "The video was already in this folder: only its subtitle file was written.",
                        "{n} videos were already in this folder: only their subtitle files were written.")]))
            if job.mode == "mp4" and job.tool == "yt-dlp":
                # MP4 asked, sound only came (an audio-only site): said, asked
                # to the file -- the row said done (round 27 of the hunt).
                made = [f for f in result.files if f not in getattr(result, "skipped", [])
                        and Path(f).suffix.lower() not in (".srt", ".vtt", ".ass")]
                if made and all(ytdlp.has_video(Path(f)) is False for f in made):
                    note = " ".join(filter(None, [note, tr("Saved with sound only: this link gave no picture.")]))
            if job.mode == "mp4" and runners.CHOICES.get(job.tool, {}).get("tags"):
                # After what came is known: the user's cover and artist.
                note = " ".join(filter(None, [note, own_tags(
                    [f for f in result.files if f not in getattr(result, "skipped", [])])]))
            # A title too long for Windows' path limit is cut in the file name
            # -- by the same rule the name was built with (yt-dlp: bytes; the
            # other programs: Windows' units). Said, not silent (round 29;
            # decision 34's naming rule). Not for a "Save as" name.
            made_any = [f for f in result.files if f not in getattr(result, "skipped", [])]
            # yt-dlp only: the other programs name the file from the post's
            # own text or by themselves (gallery-dl, XHS-Downloader), so the
            # row's title says nothing true about their cut (round 30).
            if made_any and not job.target and job.title and job.tool == "yt-dlp":
                try:
                    from . import dialogs
                    room = dialogs.name_room(Path(job.folder))
                    size = len(job.title.encode("utf-8"))
                    if size > room:
                        note = " ".join(filter(None, [
                            note, tr("The title was too long for Windows: the file name was shortened.")]))
                except Exception:
                    pass        # a sentence not added is never a failed download
            # The run's own sentence (yutto without the log-in it was given).
            note = " ".join(filter(None, [note, getattr(result, "note", ""), "" if job.target else self._renamed(
                job, [f for f in result.files if f not in getattr(result, "skipped", [])])]))
            # The run's own answer wins when it has one (the file it really got).
            job.no_login_given = bool(getattr(result, "no_login_given", job.no_login_given))

            with self._lock:
                if job.state == CANCELLED and not ended_by_stop:
                    # Stopped after the download itself, while the cover and
                    # artist were written: the file is whole and stays, named
                    # on its row. yt-dlp's too: on_final named an MP3 by its
                    # working name, renamed since (audit of 2026-12-22: "it may
                    # have been moved or deleted", the MP3 in the folder).
                    whole = [str(p) for p in result.files
                             if p not in getattr(result, "skipped", []) and p.is_file()]
                    if whole:
                        job.files = whole
                    if cut_tags:
                        job.error = cut_tags[0]
                # A stopped row keeps files only for a live recording, which
                # Stop ends without throwing away. A stopped yt-dlp job's
                # files are deleted below as leftovers: never shown.
                if job.state != CANCELLED or job.tool in runners.LIVE_RECORDERS:
                    job.files = [str(p) for p in result.files]
                    if job.state == CANCELLED and note:
                        # A stopped live recording keeps its files AND what the
                        # run said of them (".ts kept", round 5 of the hunt).
                        job.note = f"{job.note} {note}".strip() if note not in job.note else job.note
                if job.state != CANCELLED:
                    # Say the truth: the file was already there and nothing
                    # was written. "Done" would be a lie the user cannot see.
                    job.skipped = result.nothing_downloaded
                    job.skip_reason = getattr(result, "skip_reason", "")
                    job.skip_kind = getattr(result, "skip_kind", "")
                    # Only when yt-dlp really said it embedded them: a site with
                    # no subtitles in that language adds nothing (round 19).
                    embedded = any(line.startswith("[EmbedSubtitle]")
                                   for line in getattr(result, "log_tail", []) or [])
                    if (job.skipped and job.tool == "yt-dlp" and job.subs == "embed"
                            and not job.skip_reason and embedded):
                        # yt-dlp says "already downloaded" and still puts the
                        # subtitles into that file, keeping its date (seen
                        # 2026-11-01, docs/BELIEFS.md): "nothing was downloaded"
                        # alone hid a change to the user's file (round 18).
                        job.skip_reason = tr("The file was already in this folder and was not "
                                             "downloaded again, but yt-dlp still added the "
                                             "subtitles into it.")
                        job.skip_kind = "here_but"
                    top = runners.TOP_WITHOUT_LOGIN.get(job.tool)
                    if (top and not job.cookie_header and job.quality.isdigit()
                            and int(job.quality) > top and not job.skipped):
                        # Its log-in taken away while it waited ("Use my log-ins"
                        # switched off): 1080p asked, 480p came, "done" with no
                        # word -- the row's warning shows only before the end
                        # (round 37 of the hunt).
                        cap = tr("It ran without your log-in, so {tool} gives {size}p at most.",
                                 tool=job.tool, size=top)
                        note = f"{note} {cap}".strip() if note else cap
                    job.note = note
                    # A playlist where others really came down: a skipped
                    # video's reason (our MP3 copy left beside his) is not
                    # shown on a done row -- said in its note (round 26).
                    if not job.skipped and job.skip_reason and job.skip_reason not in job.note:
                        job.note = f"{job.note} {job.skip_reason}".strip()
                    job.state = DONE
                    job.percent = "100%"
                    # The post's old rows go only when this run got the post
                    # again: a Retry that found the files "already there" got
                    # nothing, and the rows vanished with no file behind the
                    # one left (round 5 of the hunt, 2026-11-22). Kept, the debt
                    # stays for the next "Download again".
                    if job.old_parts and not job.skipped and job.files:
                        for other in [i for i in self._order if i != job.id
                                      and self._jobs[i].group == job.old_parts]:
                            del self._jobs[other]
                            self._order.remove(other)
                        job.old_parts = ""
                    self._split_post(job)
        except Exception as exc:
            with self._lock:
                limit = job.limit_reached and job.state == RUNNING
                destinations, writing = list(job.destinations), list(job.writing)
            if limit:
                # Ended by its time limit: a finished recording, not an error.
                kept = _keep_recording(destinations)
                mp3_problem = _not_tagged(kept, job)
                if job.mode == "mp3":
                    on_files(kept)
                    # the row said "60 of 60 min" meanwhile (round 34)
                    on_step(tr("making the {format}", format=job.format_name))
                    kept, mp3_problem = _as_sound(kept, job, on_files, writing)
                with self._lock:
                    job.files = [str(p) for p in kept]
                    if mp3_problem:     # added to a note already there, never over it
                        job.note = f"{job.note} {mp3_problem}".strip()
                    job.state = DONE
                    job.percent = "100%"
                    if not kept:
                        job.state = ERROR
                        # Named, and known as a kept recording: Retry replaced
                        # the row, and nothing named the .part (2026-12-23).
                        held = _held_parts(destinations)
                        job.recording_held = bool(held)
                        job.error = held or tr("The live recording reached its time limit, but its "
                                       "file could not be renamed. Look for a .part file "
                                       "in the folder.")
            with self._lock:
                if limit:
                    pass                        # said above: done, or why not
                elif job.state == CANCELLED and getattr(exc, "keep_work", False):
                    # A stopped recording that could not be moved out: it is
                    # kept aside, and the row says so instead of nothing.
                    job.error = str(exc)
                    job.moves_later = bool(getattr(exc, "moves_later", False))
                    # The files that did reach the folder are listed too
                    # (a stopped board, round 16).
                    job.files = [str(f) for f in getattr(exc, "saved", [])] or job.files
                elif job.state == CANCELLED and getattr(exc, "saved", None):
                    # Finished files a stopped run kept (gallery-dl's pins):
                    # the row says "Saved before it stopped" (round 15).
                    job.files = [str(f) for f in exc.saved]
                elif job.state != CANCELLED:    # a cancel is not a failure
                    job.state = ERROR
                    job.error = str(exc)
                    job.moves_later = bool(getattr(exc, "moves_later", False))
                    job.error_from_tool = explain.said_by_tool(exc)
                    # Files a tool finished before it failed (3 pictures of
                    # 8): shown on the row, never as the download itself.
                    # yt-dlp's videos finished before the failure (on_final)
                    # when the tool names none.
                    job.files = [str(f) for f in getattr(exc, "saved", [])] or job.files
                failed_now = job.state == ERROR
            if failed_now:
                # Outside the lock: the first ask may start the program (~1 s).
                from . import tools
                try:
                    version = tools.installed_version(job.tool)
                except Exception as version_exc:     # the report says "unknown"
                    console.add(job.id, tr("Its version could not be read: {why}", why=version_exc))
                    version = ""
                with self._lock:
                    job.tool_version = version
        finally:
            with self._lock:
                job.process = None
                job.claims = set()
                _end_items(job)
                stopped = job.state == CANCELLED
                failed = job.state == ERROR
                destinations = list(job.destinations)
                writing = list(job.writing)
                live = job.live
                interrupted = job.interrupted
            # A live recording ended by Stop is KEPT, not cleaned up: yt-dlp
            # writes it as `<name>.part` in MPEG-TS (its default for a live
            # stream), so it becomes `<name>.ts` under a free name.
            # One that FAILED too (the connection cut): the row showed the
            # error alone, and hours of recording stayed a .part nobody named
            # (hunt of 2026-12-23).
            lost = failed and live and not job.limit_reached
            # Stopped while the ended recording was put in its format: the MP4
            # kept is on the row already, and no .part is left.
            before = [f for f in job.files if Path(f).is_file()] if lost or (stopped and live) else []
            if (stopped and live) or lost:
                kept = _keep_recording(destinations)
                held = "" if kept else _held_parts(destinations)
                if held:
                    with self._lock:
                        job.error = f"{job.error} {held}".strip() if lost else held
                        job.recording_held = True
                mp3_problem = _not_tagged(kept, job)
                if job.mode == "mp3" and not lost:      # a failed one: kept as it is, at once
                    # The .ts first: closing the app during the MP3 left a row
                    # with no pointer to it (round 35).
                    on_files(kept)
                    on_step(tr("making the {format}", format=job.format_name))  # minutes for a long one (round 33)
                    kept, mp3_problem = _as_sound(kept, job, on_files, writing)
                with self._lock:
                    job.files = before + [str(p) for p in kept if str(p) not in before]
                    if mp3_problem:     # added to a note already there, never over it
                        job.note = f"{job.note} {mp3_problem}".strip()
            if live:
                for picture in _drop_covers(writing):
                    console.add(job.id, tr("The cover picture {name} could not be deleted: "
                                           "another program holds it. It is in {folder}.",
                                           name=picture.name, folder=picture.parent))
            # Here the tool has ended (download() returned), so Windows no
            # longer holds its files open and they can go. Never after a live
            # recording: a `.part` that could not be renamed is still it.
            # Interrupted by the app closing: its `.part` stays, so Continue
            # can pick it up (yt-dlp resumes it, unless "Save as" chose the
            # name: then it starts again, --force-overwrites says no-continue).
            if stopped and not live and not interrupted:
                left: list[Path] = []
                for piece in _leftovers(destinations, job.started - 2, writing):
                    try:
                        piece.unlink()
                    except OSError:
                        # Still held: a leftover, never a crash -- and said. Not
                        # one the dying program removed itself meanwhile (round 45).
                        if piece.exists():
                            left.append(piece)
                if left:
                    # ...but said: "Stopped" with pieces left in the folder and
                    # no word (round 44 of the hunt; decision 34).
                    with self._lock:
                        job.error = tr_n(
                            len(left), "{n} unfinished piece ({name}) could not be deleted: "
                            "Windows refused. It is in {folder}.",
                            "{n} unfinished pieces ({name}, …) could not be deleted: "
                            "Windows refused. They are in {folder}.",
                            name=left[0].name, folder=left[0].parent)
            # A failure keeps its pieces -- yt-dlp picks them up on Retry --
            # and remembers them, so the row can say where they are. The same
            # narrow list as a Stop's: only names announced for THIS job. An
            # interrupted row too: removing it must still say they are there.
            if (failed or (stopped and interrupted)) and not live:
                pieces = [str(p) for p in _leftovers(destinations, job.started - 2, writing)]
                with self._lock:
                    # Those of an earlier try too, when this one ended before
                    # it reached them (audit of 2026-12-22).
                    # "name.f137.mp4.part" once "name.f137.mp4" is finished:
                    # still how that picture is known as ours (`_owner`).
                    # On a drive pulled out, they cannot be seen, only named:
                    # forgotten, Retry left them there and began "name (2)"
                    # from zero (hunt of 2026-12-23).
                    pieces += [f"{d}.part" for d in destinations if not d.parent.is_dir()]
                    job.pieces = pieces + [p for p in job.pieces if p not in pieces and (
                        os.path.isfile(p) or os.path.isfile(re.sub(r"\.part$", "", p))
                        or not Path(p).parent.is_dir())]
            elif job.state == DONE:
                with self._lock:
                    job.pieces = []
            # A Windows message when the user is elsewhere (Phase 2 item 6).
            # Not for a Stop: the user did it, and is looking.
            with self._lock:
                state, skipped, count = job.state, job.skipped, len(job.files)
                # A post split into one row per file: the message counts
                # them all, not the first row's one file (hunt of 2026-11-08).
                if job.group and job.group == job.id:
                    count = sum(1 for other in self._jobs.values() if other.group == job.group)
                error = job.error
            # What the site needs, kept true by real results (the user,
            # 2026-10-25: "the needs may change with the updates"). Worked
            # with no cookies -> "none"; with only a visit -> "visit"; the
            # program asked for a log-in -> "account". Logged in proves
            # nothing about the need, so nothing is written then.
            try:
                # yutto with the switch on but no Bilibili log-in saved ran
                # with nothing: "none", not what the site's sign says.
                given = bool(job.cookie_file) or (job.cookie_header and not job.no_login_given)
                # Forgotten DURING the run: it had a copy of the cookies, and
                # the state read now ("none") recorded "works with no log-in"
                # from a logged-in success (round 3 of the hunt, 2026-11-22).
                changed_meanwhile = given and not cookies.have_file()
                if state == DONE and not skipped and job.platform and not changed_meanwhile:
                    seen = login.site_state(job.platform) if given else "none"
                    if given and login.tried_unproven(job.platform):
                        # A log-in done in the window, blue until proven: this
                        # success is no "visit is enough" -- it may be the
                        # proof that turns the sign green (round 20).
                        login.prove(job.platform, job.refused_for_login)
                    elif seen in ("none", "visited"):
                        needs.record(job.platform, job.tool, "visit" if seen == "visited" else "none")
                elif state == ERROR and job.platform and cookies.needs_login(error):
                    needs.record(job.platform, job.tool, "account")
            except Exception:
                pass            # a line not updated is never a failed download
            # The console's last line for this download, in our words.
            # A failure is red, like a failed install or title read (grids of
            # 2026-10-26: downloads ended grey, installs red).
            console.add(job.id, tr("Done.") if state == DONE and not skipped
                        else tr("Already there: nothing was downloaded.") if state == DONE
                        else tr("Failed: {why}", why=error) if state == ERROR else tr("Stopped."),
                        "err" if state == ERROR else "end")
            with self._lock:
                saved = Path(job.files[0]).name if job.files else ""
                # Never the link: a message on the screen says a name only
                # ("A download failed" when there is none).
                named = job.title or saved
                if job.group and job.group == job.id:
                    named = job.group_title or named    # the post, not its first file
                # Its work is over: a stopped recording is no longer "making".
                # Before the message below, which waits while one is.
                job.step = ""
            if state == DONE and count > 1 and not skipped:
                # A playlist in one row: its title and how many files.
                notify.ended(named, "done", count)
            elif state == DONE:
                # A playlist already there is "already", never "finished"
                # (hunt of 2026-10-31), and named by its title.
                notify.ended(named if count > 1 else saved or named,
                             "already" if skipped else "done")
            elif state == ERROR:
                notify.ended(named, "failed")
            else:
                notify.check()      # stopped: maybe the last one running
            with self._lock:
                self._workers.discard(threading.current_thread())
            self._pump()
            self.save()
