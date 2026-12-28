"""Run the specialist tools: one engine, one recipe per tool.

`ytdlp.py` stays on its own, because yt-dlp lets us choose the shape of its
progress and tell us the exact file it wrote. None of the others do. So this
module works the other way round:

**Watch the folder.** Each run gets a folder of its own (`_work_folder`), and
what the tool finished there is what it downloaded. That works for every
tool, whatever it prints, and it answers the question of decision 24 for
free: if nothing arrived, nothing was downloaded, and we must not claim a
success. *(Until 2026-10-18 the user's own folder was watched, before and
after -- and a download running beside it was taken for this tool's.)*

Two things every tool gets, and both were learned the hard way:

* **UTF-8 forced in its environment.** f2 printed a rocket and crashed,
  because this machine's console speaks GBK (checked 2026-09-21).
* **stdin closed.** A tool that decides to ask a question must fail, not
  wait forever for a human who is not watching.
"""

from __future__ import annotations

import base64
import dataclasses
import errno
import http.client
import json
import os
import re
import shutil
import ssl
import struct
import subprocess
import sys
import threading
import time
import uuid
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterator

from . import children, cookies, explain, formats, toolservers, tools, ytdlp
from .texts import N, tr, tr_n
from .dialogs import (NAME_ENDING, NAME_TOO_LONG, UNKNOWN, PathTooLong, copy_number, fit_name, free_name, name_room, numbered,
                      units, without_media_ending)
from .paths import BIN_DIR, DATA_DIR, make_folder
from .ytdlp import About

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# Most tools print a percentage somewhere. Those that do not simply show
# "working" -- we do not invent a number we cannot measure.
_PERCENT = re.compile(r"(\d{1,3}(?:[.,]\d+)?)\s?%")
# What the Console leaves out: a progress line -- a percentage standing on
# its own ("45.20% 3.1MB/s"), never one inside a name ("file1%20copy.mp4"),
# and never an error line ("ERROR: HTTP 403 at 50%"): the plain _PERCENT
# swallowed both (grids of 2026-10-25).
_PROGRESS_LINE = re.compile(r"^(?!.*\b(?:ERROR|WARN)\b)(?=.*(?<![\w%])\d{1,3}(?:[.,]\d+)?\s?%(?![\w%]))")

# What we say we are to a site's own servers: file servers refuse a request
# that does not look like a browser's.
_BROWSER = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/146.0 Safari/537.36")


class RunnerError(RuntimeError):
    pass


@dataclass(frozen=True)
class Request:
    url: str
    out_dir: Path               # the folder the file must land in
    out_name: str = ""          # wanted base name; some tools ignore it
    # The FULL name chosen in "Save as" ("Foo.mp4"). Windows asked about that
    # name only: a "Foo.ts" handed back by the tool is another file, and an
    # older "Foo.ts" of the user's was replaced by the base-name test
    # (round 3 of the hunt, 2026-10-18).
    out_file: str = ""
    # The title the card read, or "" when nobody could. Used to name the file
    # when the tool leaves the name to us and the user was not asked.
    title: str = ""
    mode: str = "mp4"
    quality: str = "best"
    # The format asked, "" for MP3 / MP4 (formats.py): "mkv", "flac"…
    fmt: str = ""
    # A live stream has no end. Without a limit the recording stops only when
    # the user presses Stop, or when the disk is full (2026-09-22).
    limit_minutes: int = 60
    # The user has asked again for something the tool believes it already has.
    force: bool = False
    # Teleloadzai's own copy of the cookie file, or None. Only the tools in
    # `cookies.FILE_CAPABLE` ever receive it -- the others take a cookie only
    # as text on a command line, which hard rule 1 forbids.
    cookie_file: Path | None = None
    # True when this job may use cookies at all. TikTokDownloader wants them
    # as a header string, not a file, so it cannot use `cookie_file`.
    cookie_header: bool = False
    # Subtitles (Phase 2 item 7): "" off, "embed", "file"; the track's code.
    subs: str = ""
    sub_lang: str = ""
    # The video's own picture as the MP4's cover: only yutto is told, it
    # writes it by itself (`own_tags` does it for the others).
    own_cover: bool = False
    # The row this run belongs to: written in its work folder, so the start-
    # up sweep can tell which row a file it saves from a crash finishes.
    job_id: str = ""
    # Whose a file of the user's folder is, as the list knows it: "mine" (this
    # link's), "other" (another link's), "" (nobody knows). dialogs.copy_number.
    owner: Callable[[Path], str] | None = field(default=None, compare=False)
    # Set by Stop. A tool driven by its server holds no process for Stop to
    # end while it reads the post or while we fetch its file: Stop said
    # "stopped" and the whole video still arrived (silent-failure hunt,
    # 2026-10-18). Every step checks this.
    stop: threading.Event | None = field(default=None, compare=False)

    @property
    def ending(self) -> str:
        return formats.ending(self.mode, self.fmt)

    @property
    def named(self) -> str:
        return formats.name(self.mode, self.fmt)


def _stopped(request: Request) -> bool:
    return request.stop is not None and request.stop.is_set()


def _check_stop(request: Request) -> None:
    if _stopped(request):
        raise RunnerError("Stopped.")       # the job is already "stopped": never shown


@dataclass
class RunResult:
    files: list[Path] = field(default_factory=list)
    log_tail: list[str] = field(default_factory=list)
    # When nothing was written: the tool's OWN reason for skipping, in plain
    # words. Never inferred from "no new file" alone (decision 38).
    skip_reason: str = ""
    skip_kind: str = ""         # jobs.Job.skip_kind: what the reason says, in a code word
    # A sentence for the finished row, when the run worked but not quite as
    # asked (yutto ran without the log-in it was given).
    note: str = ""
    no_login_given: bool = False    # cookies were allowed, but none could be given
    # What the program knows of each file it made (`own_tags`).
    about: dict = field(default_factory=dict)

    @property
    def nothing_downloaded(self) -> bool:
        return not self.files


@dataclass(frozen=True)
class Recipe:
    """How to drive one tool."""

    tool_id: str
    build: Callable[[Path, Request], list[str]]
    module: str = ""            # run as `python -m <module>` instead of an exe
    note: str = ""              # shown to the user when it matters
    # Runs after the tool, on the files it produced, and returns the final
    # list. Used to repackage a recording into something that plays anywhere.
    after: Callable[[list[Path]], list[Path]] | None = None
    # Files the tool writes for its own bookkeeping. They are NOT downloads,
    # and counting them means reporting a success that never happened:
    # XHS-Downloader skipped a note it had already seen, wrote only its own
    # database, and that alone looked like a download (2026-09-22).
    ignore: tuple[str, ...] = ()
    # Clutter the tool leaves beside its download: never moved out of the
    # work folder, so it goes with it. Exact names, never a pattern. XHS-Downloader writes an empty `ExploreData.db` beside every
    # video, whatever its own `record_data` setting says (False, and the file
    # still came, with 0 rows -- seen 2026-09-26).
    litter: tuple[str, ...] = ()
    # Reads the tool's output and returns why it skipped, or "" if it did
    # not. Without this, "no new file" is an ERROR, never "already there":
    # XHS-Downloader failed three different ways -- wrong link, missing
    # note, no network -- ended with exit code 0 and no file, and the app
    # said "This file was already there" (found by step 5b, 2026-09-23).
    skipped: Callable[[list[str]], str] | None = None
    skipped_kind: str = ""      # jobs.Job.skip_kind for that reason
    # Reads the output of a run that ended well with files, and returns why
    # it is still not whole, or "".
    partial: Callable[[list[str]], str] | None = None
    # The line saying ONE piece of the video did not come, in a program that
    # goes on without it and ends well: 6 seconds of 20 were "Done" with no
    # word (streamlink, audit of 2026-12-22). Said on the row.
    lost: re.Pattern | None = None
    # How the tool writes its text. "" = UTF-8. "oem" = the code page Windows
    # gives console programs -- 936 (Chinese) on the developer's PC, while
    # Windows itself speaks French. N_m3u8DL-RE (.NET) writes that way, so a
    # French error arrived as "n��a pu ��tre" (seen 2026-09-23; decoding with
    # the OEM code page gave the clean text).
    encoding: str = ""
    # Files the tool SAYS it wrote, read from its output. Needed because
    # watching the folder cannot see an identical overwrite: gallery-dl's
    # "Download again" rewrote the same file with the same size and the
    # server's date, the folder looked unchanged, and the app reported an
    # error made of a hidden path (2026-09-23).
    reported: Callable[[list[str], Path], list[Path]] | None = None
    # The line a tool prints when the link is a LIVE stream. Only then is
    # what it wrote kept on Stop: a normal N_m3u8DL-RE download merges its
    # picture BEFORE fetching the sound, and Stop kept a silent video called
    # "Recorded until Stop" (round 8 of the hunt, with the real tool).
    live_sign: str = ""


# --------------------------------------------------------------------------
# the recipes -- every command line below was read from the tool itself
# --------------------------------------------------------------------------

def _gallery_dl(_exe: Path, r: Request) -> list[str]:
    # -D is the exact folder, no category sub-folders.
    # It puts Windows' own values in "$OS" or "%OS%", even in a folder's name
    # (hunt of 2026-12-23): each sign is a value itself, as for yt-dlp.
    os.environ["TLZ_D"], os.environ["TLZ_Q"] = "$", "'"
    folder = str(r.out_dir).replace("%", "%%").replace("$", "${TLZ_D}").replace("'", "${TLZ_Q}")
    command = [r.url, "-D", folder, "--windows-filenames"]
    # `-C FILE` reads the same Netscape file yt-dlp does (read from its own
    # --help, 2026-09-22). This is what opens a private Instagram post.
    if r.cookie_file:
        command += ["--cookies", str(r.cookie_file)]
    # "Download again" on a skipped job. Without this the button asked
    # gallery-dl to skip the same file a second time -- a dead button
    # (found by step 5b, 2026-09-23). `--no-skip` read from its own --help.
    if r.force:
        command += ["--no-skip"]
    return command


# Our quality names are not streamlink's: Twitch calls them 1080p60, 480p30,
# and a clip 720p0. Asked by name ("480p,best"), 480p was not found and the
# best came: 1080p for 480p, 160p for 360p (hunt of 2026-12-23). So we take
# the best one that is not above the height asked. Its rule for a name's rank
# is height + pictures a second ("1080p60" = 1140, read in its plugin.py).
_STREAMLINK_TOP = {height: f">{int(height) + 60}p" for height in ("1080", "720", "480", "360")}


# A recorded Twitch video (a replay, a clip): Streamlink's own link patterns,
# read in its plugin 2026-12-23. It ends by itself, and with a limit Streamlink
# cut it there with no error: a 71-minute replay gave 2 minutes (seen that day).
_TWITCH_RECORDED = re.compile(
    r"https?://(?:clips\.twitch\.tv/|player\.twitch\.tv/\?(?:.*&)?video="
    r"|(?:[\w-]+\.)?twitch\.tv/(?:[\w-]+/)?(?:clip/|v(?:ideos?)?/\d))", re.I)


def takes_limit(tool_id: str, url: str) -> bool:
    """Does this program stop this link after the "Stop recording after"
    choice, whatever yt-dlp says of it? The card asks it too (its line)."""
    return tool_id == "streamlink" and not _TWITCH_RECORDED.match(url)


def _streamlink(exe: Path, r: Request) -> list[str]:
    # A recording arrives as .ts; `after` repackages it to .mp4.
    name = _file_name(r) + ".ts"
    top = _STREAMLINK_TOP.get(r.quality) if r.mode != "mp3" else None
    # Nothing that small: the smallest there is, never "best".
    wanted = "audio_only,worst" if r.mode == "mp3" else "best,worst-unfiltered" if top else "best"

    # It reads -o as a template: a "{" in a title was an error, "{id}" was
    # replaced (hunt of 2026-12-23). Doubled, they are text.
    target = str(r.out_dir / name).replace("{", "{{").replace("}", "}}")
    command = [str(exe), r.url, wanted, "-o", target, "--progress", "force"]
    if top:
        command += ["--stream-sorting-excludes", top]
    # streamlink spells it differently from the other two, and it does NOT
    # rewrite the file (both checked 2026-09-22). Subscriber-only streams need
    # it; a public Twitch channel does not.
    if r.cookie_file:
        command += ["--http-cookies-file", str(r.cookie_file)]
    if r.limit_minutes > 0 and takes_limit("streamlink", r.url):
        # Without this a live stream records until the disk is full.
        command += ["--stream-segmented-duration", f"{r.limit_minutes}m"]
    return command


def _xhs(exe: Path, r: Request) -> list[str]:
    # It builds its own folder under --work_path, so we give it ours.
    command = [str(exe), "--url", r.url,
               "--work_path", str(r.out_dir.parent),
               "--folder_name", r.out_dir.name]
    # It keeps a history of everything it has ever fetched, beside its own
    # program, and silently refuses a note it has seen before. Only when the
    # user asks for it again do we switch that history off.
    if r.force:
        command += ["--download_record", "false"]
    return command


def _n_m3u8dl_re(exe: Path, r: Request) -> list[str]:
    # --auto-select is not optional: a stream with several qualities makes it
    # stop and ask which one, and with stdin closed it crashes (2026-09-21).
    # --tmp-dir is not optional either: without it the pieces of the video
    # pile up beside the program (28 MB found in bin/ the same day).
    # A LIVE stream (all four flags read from its own --help, and seen on a
    # real YouTube live 2026-10-21): without them it recorded with no end and
    # kept only pieces until the stream ended, and Stop lost everything.
    # `--live-real-time-merge` builds one `<name>.ts` as it records;
    # `--live-keep-segments false` drops the pieces (with them, every piece
    # would have been moved into the user's folder); `--live-record-limit`
    # is the "Stop recording after" choice (110 s asked, 110.0 s
    # recorded). It counts the stream's time from its first fetch, which
    # already holds the last minute or so. And no update check against
    # GitHub on every run.
    command = [str(exe), r.url,
               "--auto-select",
               "--tmp-dir", str(r.out_dir),
               "--save-dir", str(r.out_dir),
               "--save-name", _file_name(r),
               "--live-real-time-merge",
               "--live-keep-segments", "false",
               "--disable-update-check",
               # Its own words in English: "Live stream found" is how a live
               # run is told from a normal one (`Recipe.live_sign`). In the
               # PC's language it printed Chinese, unreadable here.
               "--ui-language", "en-US"]
    if r.limit_minutes > 0:
        # HH:mm:ss has no 24th hour: the setting's top (24 h) becomes 23:59.
        minutes = min(r.limit_minutes, 23 * 60 + 59)
        command += ["--live-record-limit", f"{minutes // 60:02d}:{minutes % 60:02d}:00"]
    # Picture and sound joined into ONE .mp4 (its own "-M", read in
    # `--morehelp mux-after-done`). Without it, a stream that keeps its sound
    # apart left a SILENT video and the sound beside it, and the row said
    # done: Apple's test stream gave bip.mp4 (no sound) + bip.en.m4a +
    # bip.en.srt; a Sky News live gave live.copy.ts (picture) + live.ts
    # (sound); with -M, one .mp4 with both (ffprobe, 2026-10-25). An MP3 is
    # taken from that video's sound, so it needed this too. FFmpeg is found
    # beside the program by itself (`bin_path` auto, seen).
    # Subtitles (Phase 2 item 7), all three seen on the disk the same day:
    # off -> none downloaded, none kept; "embed" -> a mov_text track and no
    # file left; "file" -> `<name>.<lang>.srt` beside the .mp4.
    wanted = r.mode == "mp4" and r.subs in ("embed", "file") and bool(
        ytdlp.SUB_LANG.fullmatch(r.sub_lang or ""))
    command += ["-M", "format=mp4" + ("" if wanted and r.subs == "embed" else ":skip_sub=true")]
    if wanted:
        command += ["--select-subtitle", f'lang="{r.sub_lang}":for=best']
    else:
        command += ["--drop-subtitle", "lang=.*"]
    return command


# Our heights as yutto's quality codes (its own `-q` list, 2.3.1: 16 360p,
# 32 480p, 64 720p, 80 1080p, 112 1080p+, 116 1080p60, 120 4K, 127 8K). It
# takes the best it has at or below the code: asked 1080p without a log-in,
# it gave 480p (seen 2026-11-09) -- hence `TOP_WITHOUT_LOGIN`.
_YUTTO_QUALITY = {"best": "127", "1080": "116", "720": "64", "480": "32", "360": "16"}
_YUTTO_NO_LOGIN = "未提供登录认证信息"
_YUTTO_PREVIEW = "是预览视频"


def _yutto(_exe: Path, r: Request) -> list[str]:
    # Every flag read from its own --help (2.3.1) and seen 2026-11-09.
    # `--no-progress`: through a pipe it prints no percentage anyway; the row
    # measures the bytes in the folder. No comments overlay (danmaku), no
    # subtitles, no chapters: one video file, as asked. Its picture only when
    # the card asks for it (2026-12-22).
    command = [r.url, "-d", str(r.out_dir), "--tmp-dir", str(r.out_dir),
               "-q", _YUTTO_QUALITY.get(r.quality, "127"),
               "--no-color", "--no-progress", "--no-danmaku", "--no-subtitle",
               *([] if r.own_cover else ["--no-cover"]), "--no-chapter-info"]
    # Our name ("Save as", else the card's title). yutto fills `-tp` with
    # Python's str.format, so a brace in a title is doubled to stay a brace.
    # With no title, yutto's own (it reads the video's) beats "unknown".
    if r.out_name or r.title:
        command += ["-tp", _file_name(r).replace("{", "{{").replace("}", "}}")]
    elif "p" in urllib.parse.parse_qs(urllib.parse.urlsplit(r.url).query):
        # One part of a video in several (`?p=2`): yutto's own name is the
        # series' alone, the same for every part (seen 2026-11-21: part 2 saved
        # as "…系列合集.mp4"). Its own `{name}` is the part's.
        command += ["-tp", "{title} - {name}"]
    # The log-in, from yutto's own file made for this run (cookies.yutto_auth,
    # handed in as `cookie_file` by `run`). Never on the command line.
    if r.cookie_file:
        command += ["--auth-file", str(r.cookie_file), "--auth-profile", "default"]
    return command


def _drop(path: Path) -> bool:
    """Delete a file of ours; one Windows still holds (an antivirus, a
    program a moment after its end) is left for the work folder's sweep.
    Never raises: in a clean-up, its error took the place of the real
    outcome -- a finished recording lost, a said failure hidden (round 59)."""
    try:
        path.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def _ts_alone(moved: list[Path]) -> bool:
    """A recording kept as .ts with no MP4 made of it -- not a .ts listed
    beside its MP4 because Windows held it a moment (round 60)."""
    mp4s = {p.stem for p in moved if p.suffix.lower() == ".mp4"}
    return any(p.suffix.lower() == ".ts" and p.stem not in mp4s for p in moved)


def _repackage_to_mp4(files: list[Path]) -> list[Path]:
    """Turn a .ts recording into a .mp4, without touching the video itself.

    streamlink writes .ts, which plays in VLC but is not what a user expects
    to find in his folder. ffmpeg copies the streams into an mp4 container:
    no re-encoding, nothing lost, a few seconds at most.

    If anything goes wrong the .ts is kept. A playable file with the wrong
    extension beats no file at all.
    """
    ffmpeg = tools.installed_path("ffmpeg")
    if ffmpeg is None:
        return files

    final: list[Path] = []
    for path in files:
        if path.suffix.lower() != ".ts" or not path.is_file():
            final.append(path)
            continue

        target = path.with_suffix(".mp4")
        # Written as `.tmp` and renamed once whole: a crash half-way left an
        # unplayable `name.mp4` that the next start took for a download.
        partial = target.with_name(target.name + ".tmp")
        done = None
        try:
            # Tied to the app: started loose, it outlived a closed app.
            done = subprocess.Popen(
                [str(ffmpeg), "-y", "-i", str(path), "-c", "copy",
                 "-movflags", "+faststart", "-f", "mp4", str(partial)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW,
            )
            children.bind(done)
            done.wait(timeout=1800)
        except Exception:
            if done is not None and done.poll() is None:
                # Its 30 minutes are over: it ran on, writing the .tmp, until
                # the app closed (round 4 of the hunt, 2026-11-22).
                children.stop_tree(done)
            try:
                partial.unlink(missing_ok=True)
            except OSError:
                pass        # still held a moment by the stopped FFmpeg: the .ts matters, not this
            final.append(path)
            continue

        if done.returncode == 0 and partial.is_file() and partial.stat().st_size > 0:
            # The MP4 held a moment (an antivirus): its error escaped, and the
            # work folder -- the .ts with it -- was deleted (round 59). The .ts
            # is kept instead, as when FFmpeg fails.
            try:
                partial.replace(target)
            except OSError:
                _drop(partial)
                final.append(path)
                continue
            if not _drop(path):
                final.append(path)              # both kept: nothing lost
            final.append(target)
        else:
            _drop(partial)                      # never leave a broken mp4
            final.append(path)
    return final


def _encoding(kind: str) -> str:
    """The Python codec for a recipe's `encoding` field."""
    if kind == "oem" and sys.platform == "win32":
        import ctypes
        return f"cp{ctypes.windll.kernel32.GetOEMCP()}"
    return "utf-8"


def _gallery_dl_reported(tail: list[str], out_dir: Path) -> list[Path]:
    """gallery-dl prints the path of every file it downloads, one per line,
    and `# <path>` for one it skipped (both seen 2026-09-23). A printed path
    that exists inside the download folder is a file it wrote.

    Only the last 40 lines are kept, so on a very large gallery re-downloaded
    in place this counts the last 40 -- enough to report a success, not an
    exact total.
    """
    base = out_dir.resolve()
    found: list[Path] = []
    for line in tail:
        text = line.strip()
        if not text or text.startswith(("#", "[")):
            continue
        path = Path(text)
        try:
            if path.is_file() and path.resolve().is_relative_to(base):
                found.append(path)
        except (OSError, ValueError):
            continue
    return found


def _gallery_dl_skipped(tail: list[str]) -> str:
    """gallery-dl prints `# <path>` for a file it did not download because it
    is already there -- and the file IS there (seen 2026-09-23: second run on
    the same image, same folder, 1 file, exit code 0)."""
    if any(line.startswith("# ") for line in tail):
        return tr("The file is already in this folder, so gallery-dl did not download it again.")
    return ""


def _xhs_skipped(tail: list[str]) -> str:
    """XHS-Downloader's summary line says how many it skipped and why.

    Seen 2026-09-23: "作品 <id> 存在下载记录，跳过处理" ("this note has a
    download record, skipped") then "共处理 1 个作品，成功 0 个，失败 0 个，
    跳过 1 个". ⚠️ Its skip does NOT mean the file is in this folder: it
    skipped into a brand-new empty folder, because it keeps its own history
    of every note it ever downloaded. Saying "already there" would be false.
    """
    if any("存在下载记录" in line for line in tail):
        return tr("XHS-Downloader already downloaded this note once. Press "
                  "“Download again” to get it here.")
    return ""


def _xhs_partial(tail: list[str]) -> str:
    """A post counts as failed when ONE of its files did not come, and the run
    still ends with code 0: 2 pictures of 3 were "done" with no word (audit
    of 2026-12-22, read in its source: `app.py` __download_files, `all(result)`).
    It writes the note in its history only when all came, so Retry works."""
    if any(re.search(r"共处理 .*失败 [1-9]", line) for line in tail):
        return tr("XHS-Downloader could not download every file of this post.")
    return ""


RECIPES: dict[str, Recipe] = {
    "gallery-dl": Recipe("gallery-dl", _gallery_dl, module="gallery_dl",
                         skipped=_gallery_dl_skipped, skipped_kind="here", reported=_gallery_dl_reported),
    # Its hls.py and dash.py, 8.6.3: "Failed to fetch segment 4: …",
    # "Download of segment 4 failed: …", "video/mp4 segment 4: failed (…)".
    "streamlink": Recipe("streamlink", _streamlink, after=_repackage_to_mp4, lost=re.compile(
        r"\]\[error\] (?:Failed to fetch segment (\d+)|Download of segment (\d+) failed|(\S+ segment \S+): failed)")),
    "xhs-downloader": Recipe("xhs-downloader", _xhs, ignore=("*.db",),
                             litter=("ExploreData.db",), skipped=_xhs_skipped, skipped_kind="history",
                             partial=_xhs_partial),
    # "Live stream found": read on a real YouTube live, 2026-10-21.
    "n-m3u8dl-re": Recipe("n-m3u8dl-re", _n_m3u8dl_re, encoding="oem",
                          live_sign="Live stream found"),
    "yutto": Recipe("yutto", _yutto, module="yutto"),
}

# Tools that read only some of their platform's links. yutto read none of
# bilibili.tv (an international video: "url 不正确", exit 14, 2026-11-09), so
# it is not offered there (decision 40). A short link is resolved first.
READS_ONLY: dict[str, tuple[str, ...]] = {
    "yutto": ("bilibili.com",),
}


def reads_link(tool_id: str, url: str) -> bool:
    """False when this tool is known NOT to read this link's site."""
    hosts = READS_ONLY.get(tool_id)
    if not hosts:
        return True
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    return any(host == h or host.endswith("." + h) for h in hosts)


# The highest picture a tool gives without a log-in, when it is lower than
# what the video has. yutto: 480p asked for 720p or 1080p, no word, exit 0
# (seen 2026-11-09); 1080p with the user's log-in. The card offers no more.
TOP_WITHOUT_LOGIN: dict[str, int] = {"yutto": 480}


def top_height(tool_id: str, logged_in: bool) -> int:
    """The highest height this tool can give now, or 0 for no limit known."""
    return 0 if logged_in else TOP_WITHOUT_LOGIN.get(tool_id, 0)


def _read_unless_stopped(read: Callable[[], dict], request: Request) -> dict:
    """A server's read, given up the moment Stop is pressed. Its answer can
    take up to 90 s, and waiting for it kept the server open 9 s
    (TikTokDownloader) and 16 s (KS-Downloader) after Stop, the row already
    "stopped", holding the cookie (2026-11-01). Leaving now sends the job to
    its `release()`, which shuts the server when no one else uses it; the
    read left behind dies with it."""
    if request.stop is None:
        return read()
    answer: dict = {}

    def work() -> None:
        try:
            answer["data"] = read()
        except Exception as problem:
            answer["error"] = problem

    worker = threading.Thread(target=work, daemon=True)
    worker.start()
    while worker.is_alive():
        worker.join(0.2)
        if _stopped(request):
            raise RunnerError("Stopped.")   # the job is already "stopped": never shown
    if "error" in answer:
        raise answer["error"]
    return answer["data"]


def _tiktok(request: Request, on_progress: Callable[[int], None] | None,
            on_start: Callable[[subprocess.Popen], None] | None = None,
            on_step: Callable[[str], None] | None = None,
            on_bytes: Callable[[int, int], None] | None = None) -> RunResult:
    """TikTokDownloader: ask its local server where the file is, then fetch it.

    It has no command line, so there is no recipe to build. Its Web API hands
    back an address, not a file (checked 2026-09-22 against a real Douyin
    work: 32 fields, `downloads` holding a direct link). Fetching it ourselves
    is what gives this tool a real percentage instead of the empty bar that
    decision 33 forbids -- a direct link carries its length.

    The server is started here and released in `finally`, so it is never
    listening longer than one job needs. That is deliberate: it binds
    `0.0.0.0` and asks for no token.
    """
    douyin = "douyin.com" in request.url or "iesdouyin" in request.url
    site = "douyin.com" if douyin else "tiktok.com"

    # The cheap check first: a folder that cannot be created used to be
    # found only after the server had started and answered (57 s, 2026-09-23).
    make_folder(request.out_dir)

    # One site's cookies only, and only when this job may use cookies at all.
    _log_ins_still_there(request)
    cookie = cookies.header_for(site, True) if request.cookie_header else ""

    # Said on the row: starting its server can take seconds, and reading
    # the post more (decision 33 -- a step, not only a clock).
    _say(on_step, tr("starting {tool}", tool="TikTokDownloader"))
    toolservers.TIKTOK.start(request.stop)
    try:
        # Stopped while it started: the post is not read, the cookie not sent.
        _check_stop(request)
        _say(on_step, tr("reading the post"))
        data = _read_unless_stopped(lambda: toolservers.detail(request.url, douyin, cookie),
                                    request)
    finally:
        toolservers.TIKTOK.release()
    _check_stop(request)                # Stop pressed while the post was read
    _say(on_step, "")                   # the download's own percentage next

    # MP3 is the sound of THIS video, as with yt-dlp and Kuaishou. It used to
    # be `music_url` -- the post's background music, another recording --
    # and, when a post had none, the video itself saved as .mp4: asked for an
    # MP3, the user got a 27 MB video (seen 2026-09-24).
    address = data.get("downloads") or ""
    if not isinstance(address, str) or not address.startswith("http"):
        raise RunnerError(
            # "It may be a photo post, or an ended live stream" was a guess
            # (decision 38): photo links are now said before this, by
            # toolservers.video_id, and nothing else was seen.
            tr("TikTokDownloader's answer had no video file for this post."))

    name = _file_name(request, _clean_name(data))
    name = _reserve(request, name)
    reason = _already_there(request.out_dir / (name + "." + request.ending), request)
    if reason:
        return RunResult([], [], skip_reason=reason, skip_kind="here")
    if not douyin:
        cookie = _with_page_cookies(request.url, cookie)
    if request.mode == "mp3":
        # The video is only a step: its own name, so the user's MP4 of the
        # same post is never overwritten, then deleted (the Kuaishou bug).
        video = request.out_dir / (f"{name}.teleloadzai-{request.ending}.mp4")
        _fetch(address, video, site, on_progress, cookie, on_bytes, request.stop)
        # Its own data names the post, its author and its still cover
        # (fields read 2026-10-24; `dynamic_cover` moves, so not that one).
        target = _to_sound_or_clean(video, request.out_dir / (name + "." + request.ending), request,
                                  on_start, on_step,
                                  _tags(data.get("desc") or request.title, data.get("nickname")),
                                  data.get("static_cover"), site)
    elif request.fmt:
        video = request.out_dir / (f"{name}.teleloadzai-{request.ending}.mp4")     # a step, as above
        _fetch(address, video, site, on_progress, cookie, on_bytes, request.stop)
        target = _to_video_or_keep(video, request.out_dir / (name + "." + request.ending), request,
                                   on_start, on_step)
    else:
        target = request.out_dir / (name + ".mp4")
        _fetch(address, target, site, on_progress, cookie, on_bytes, request.stop,
               keep_theirs=not (request.force or request.out_name))
    # `or ""`: a key present with null gave None, and [:80] failed AFTER the
    # video was saved (silent-failure hunt, 2026-11-22).
    return RunResult([target], [f"TikTokDownloader: {(data.get('desc') or '')[:80]}"],
                     about={target: About(str(data.get("nickname") or ""), [data.get("static_cover")])})


def _kuaishou(request: Request, on_progress: Callable[[int], None] | None,
              on_start: Callable[[subprocess.Popen], None] | None = None,
              on_step: Callable[[str], None] | None = None,
              on_bytes: Callable[[int, int], None] | None = None) -> RunResult:
    """KS-Downloader: the same road as TikTokDownloader, on port 5557.

    Proven 2026-09-23 on a real video: 2.43 MB, 960x720, 10.0 s, decoded
    clean by ffmpeg, with no cookie. yt-dlp ("Unsupported URL"), lux and
    you-get (both broken on today's page) all failed on the same link --
    which is why this is the only Kuaishou tool (decision 39).
    """
    make_folder(request.out_dir)

    # Kuaishou's cookies only, and only when this job may use cookies at all.
    _log_ins_still_there(request)
    cookie = cookies.header_for("kuaishou.com", True) if request.cookie_header else ""

    _say(on_step, tr("starting {tool}", tool="KS-Downloader"))
    toolservers.KS.start(request.stop)
    try:
        _check_stop(request)
        _say(on_step, tr("reading the post"))
        data = _read_unless_stopped(lambda: toolservers.ks_detail(request.url, cookie), request)
    finally:
        toolservers.KS.release()
    _check_stop(request)
    _say(on_step, "")

    # A post of pictures gives several links in one text, with spaces between:
    # "The connection was lost" was said of it (hunt of 2026-12-23).
    address = data.get("download")
    if not isinstance(address, str) or not address.startswith("http") or " " in address.strip():
        # Its own label for the post, not our guess about why (decision 38).
        kind = data.get("photoType") or "unknown"
        raise RunnerError(tr("KS-Downloader found the post (type: {kind}) but gave no single "
                             "video file to download.", kind=kind))

    name = _file_name(request, _clean_name(
        {"nickname": data.get("name") or "", "desc": data.get("caption") or ""}))
    name = _reserve(request, name)
    reason = _already_there(request.out_dir / (name + "." + request.ending), request)
    if reason:
        return RunResult([], [], skip_reason=reason, skip_kind="here")
    if request.mode == "mp3":
        # The video is only a step, so it gets a name of its own. Fetched as
        # `<name>.mp4` it overwrote -- then deleted -- the user's own MP4 of
        # the same post (seen 2026-09-23: MP4, then MP3, left only the MP3).
        video = request.out_dir / (f"{name}.teleloadzai-{request.ending}.mp4")
        _fetch(address, video, "kuaishou.com", on_progress, on_bytes=on_bytes,
               stop=request.stop)
        target = _to_sound_or_clean(video, request.out_dir / (name + "." + request.ending), request,
                                  on_start, on_step,
                                  _tags(data.get("caption") or request.title, data.get("name")),
                                  data.get("coverUrl"), "kuaishou.com")
    elif request.fmt:
        video = request.out_dir / (f"{name}.teleloadzai-{request.ending}.mp4")
        _fetch(address, video, "kuaishou.com", on_progress, on_bytes=on_bytes, stop=request.stop)
        target = _to_video_or_keep(video, request.out_dir / (name + "." + request.ending), request,
                                   on_start, on_step)
    else:
        target = request.out_dir / (name + ".mp4")
        _fetch(address, target, "kuaishou.com", on_progress, on_bytes=on_bytes,
               stop=request.stop, keep_theirs=not (request.force or request.out_name))
    return RunResult([target], [f"KS-Downloader: {str(data.get('caption') or '')[:80]}"],
                     about={target: About(str(data.get("name") or ""), [data.get("coverUrl")])})


def _to_video_or_keep(video: Path, target: Path, request: Request,
                      on_start: Callable[[subprocess.Popen], None] | None,
                      on_step: Callable[..., None] | None) -> Path:
    """The server tools' step video in the format asked. A Stop removes it;
    when the format cannot be made, it is kept as an MP4 under its real name,
    and the row fails in words."""
    try:
        _make(video, target, request, on_start, on_step)
    except formats.FormatError as problem:
        if _stopped(request):
            _drop(video)
            raise RunnerError("Stopped.") from problem
        kept = video
        try:
            kept = target.with_name(free_name(target.parent, target.stem, "mp4") + ".mp4")
            os.rename(video, kept)
        except OSError:
            kept = video
        failure = _not_made(problem, request, kept.name)
        failure.saved = [kept]
        raise failure from problem
    _drop(video)
    return target


def _make(video: Path, target: Path, request: Request,
          on_start: Callable[[subprocess.Popen], None] | None,
          on_step: Callable[..., None] | None) -> None:
    """`formats.make_video`, its percentage on the row."""
    say = (lambda percent=None: on_step(tr("making the {format}", format=request.named), percent)) if on_step else None
    if say:
        say()
    formats.make_video(video, target, on_start, say, lambda: _stopped(request))


def _not_made(problem: Exception, request: Request, name: str) -> RunnerError:
    failure = RunnerError(tr(
        "The video was downloaded, but the {format} could not be made ({why}). It is kept as “{name}”.",
        format=request.named, why=cookies.redact(str(problem))[:160], name=name))
    failure.kept_said = True            # _sound_not_made: it says what was kept
    return failure


def _to_sound_or_clean(video: Path, target: Path, request: Request,
                       on_start: Callable[[subprocess.Popen], None] | None,
                       on_step: Callable[[str], None] | None,
                       tags: dict[str, str] | None = None,
                       cover_address: object = None, site: str = "") -> Path:
    """`_to_sound` for the server tools' step video, which is ours: after a
    Stop it goes, instead of staying as `name.teleloadzai-mp3.mp4`.
    The cover is fetched here, beside that step video, so it goes with it."""
    try:
        # Said before the cover is fetched (up to 20 s on a slow site): a
        # row at 100% with nothing beside it looks frozen (decision 33).
        _say(on_step, tr("making the {format}", format=request.named))
        cover = _cover(cover_address, video, site) if request.ending in formats.COVER else None
        if _stopped(request) and cover:
            _drop(cover)
        _check_stop(request)
        return _to_sound(video, target, request.quality, on_start=on_start, on_step=on_step,
                         tags=tags, cover=cover)
    except Exception:
        # The target is NOT deleted: FFmpeg writes `.tmp` (removed in
        # `_to_sound`), so the name may still be the user's own older MP3 --
        # deleting it on a Stop lost it (round 4 of the hunt, 2026-10-18).
        if _stopped(request):
            _drop(video)        # held, its error replaced the Stop (round 60)
        raise


def _say(on_step: Callable[[str], None] | None, step: str) -> None:
    if on_step:
        on_step(step)


# Names the server tools (TikTokDownloader, KS-Downloader) are writing now.
# They fetch straight into the user's folder, and two different posts of the
# same name (same author, no caption) both passed the "already there" check
# before either file existed, then wrote the same "name.mp4.part" -- one
# video lost, both rows done (hunt of 2026-10-31).
_writing: dict[str, int] = {}
_writing_lock = threading.Lock()


def _reserve(request: Request, name: str) -> str:
    """`name`, or "name (2)"... -- the first one no other running job of
    these tools is writing in this folder, nor another link's file there has.
    Held until `_release(request)`.
    A name chosen in "Save as" is kept: the list already refuses a second
    download to it (server.queue_download)."""
    def key(stem: str) -> str:
        return os.path.normcase(os.path.abspath(request.out_dir / f"{stem}.{request.ending}"))

    with _writing_lock:
        def owner(path: Path) -> str:
            if _writing.get(key(path.name.removesuffix(f".{request.ending}")), id(request)) != id(request):
                return "other"
            return request.owner(path) if request.owner else ""

        if not request.out_name:
            name = numbered(name, copy_number(
                lambda n: [request.out_dir / f"{numbered(name, n)}.{request.ending}"], owner))
        _writing[key(name)] = id(request)
    return name


def _release(request: Request) -> None:
    with _writing_lock:
        for held in [k for k, owner in _writing.items() if owner == id(request)]:
            del _writing[held]


def _not_installed(tool_id: str) -> str:
    """Removed while its download waited: its name and the way out (decision
    15) -- "gallery-dl is not installed" led to a Retry refused the same way
    (round 5 of the hunt, 2026-11-22)."""
    spec = tools.spec(tool_id)
    return tr("{tool} is not installed. Install it on the Programs page, then press Retry.",
              tool=spec.name if spec else tool_id)


def _log_ins_still_there(request: Request) -> None:
    """A job allowed the log-ins at Add must not run on without them in
    silence: "Forget" pressed while it waited sent TikTokDownloader and
    KS-Downloader no cookie and no word, where yt-dlp's road refuses
    (`cookies.for_one_run`) -- the same sentence here (round 3 of the hunt,
    2026-11-22)."""
    if request.cookie_header and not cookies.have_file():
        raise cookies.CookieFileError(tr(
            "Your log-ins were forgotten after this download was added. "
            "Press Retry to download without them."))


def _already_there(target: Path, request: Request) -> str:
    """Why this file must not be written, or "" -- decision 24, road (b).

    When the user picked the name in "Save as" (``out_name``), Windows has
    already asked about replacing it; "Download again" (``force``) is the
    user asking. Otherwise a file of the same name is his, and it stays:
    FFmpeg's ``-y`` and our own fetch used to replace it without a word
    (found 2026-09-26).
    """
    if request.force or request.out_name or not target.exists():
        return ""
    return tr("“{name}” is already in this folder.", name=target.name)


def _cover(address: object, beside: Path, site: str) -> Path | None:
    """Fetch a post's cover picture for its MP3, or None.

    The address comes from the tool's own data (TikTokDownloader's
    `static_cover`, KS-Downloader's `coverUrl`, read 2026-10-24). A cover is
    a bonus: when it cannot be had, the MP3 is made without it and the row
    says so (`ytdlp.cover_note`), never a failed download.
    """
    if not isinstance(address, str) or not address.startswith("http"):
        return None
    picture = beside.with_name(beside.name + ".cover")
    request = urllib.request.Request(address, headers={
        "User-Agent": _BROWSER, "Referer": f"https://www.{site}/"})
    try:
        with urllib.request.urlopen(request, timeout=20) as answer:
            data = answer.read(10 * 1024 * 1024 + 1)
        if not data or len(data) > 10 * 1024 * 1024:
            return None
        picture.write_bytes(data)
    except Exception:
        picture.unlink(missing_ok=True)
        return None
    # A page of text instead of a picture would make FFmpeg fail, and the
    # MP3 with it. Checked BEFORE, not retried after: a Stop also makes
    # FFmpeg fail, and a retry would start it again.
    if ytdlp.has_cover(picture) is not True:
        picture.unlink(missing_ok=True)
        return None
    return picture


def _tags(title: object = "", artist: object = "") -> dict[str, str]:
    """The MP3's title and artist, on one line each ("" left out)."""
    found = {"title": title, "artist": artist}
    return {k: " ".join(str(v).split()) for k, v in found.items() if v and str(v).strip()}


# --- The user's own cover and artist, on an MP3 (2026-12-20) and an MP4
# (2026-12-22) ---------------------------------------------------------------
# The user: "it's not us to impose it". Done once, on the finished file, so it
# is the same for every program: the card's choice never depends on which one
# made it. Probed the same day on our FFmpeg 9.0.2: the sound is copied,
# byte for byte the same; the picture must be turned into a JPG FIRST, alone --
# both in one command gave a 5 s MP3 of 0.04 s, with exit code 0.

PICTURES = (".jpg", ".jpeg", ".png", ".webp", ".bmp")
PICTURE_MAX = 50 * 1024 * 1024
ARTIST_MAX = 300


def clean_artist(artist: object) -> str | None:
    """What the card sent: None = the program's own, "" = none, else one line."""
    if artist is None:
        return None
    return " ".join("".join(c if c.isprintable() else " " for c in str(artist)).split())[:ARTIST_MAX]


def _ffmpeg(arguments: list[str], data: bytes | None, timeout: int, failed: str = "",
            on_start: Callable[[subprocess.Popen], None] | None = None) -> bytes:
    """One short FFmpeg run; its answer, or RunnerError with ``failed`` (our
    sentence) or else its last line."""
    ffmpeg = tools.installed_path("ffmpeg")
    if ffmpeg is None:
        raise RunnerError(tr("FFmpeg is not installed."))
    process = subprocess.Popen(
        [str(ffmpeg), "-v", "error", "-y", *arguments],
        stdin=subprocess.PIPE if data is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=_NO_WINDOW)
    (on_start or children.bind)(process)
    try:
        out, err = process.communicate(data, timeout=timeout)
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate()
        raise RunnerError(tr("FFmpeg took too long.")) from None
    if process.returncode != 0:
        if failed:
            raise RunnerError(failed)
        lines = [l.strip() for l in err.decode("utf-8", "replace").splitlines() if l.strip()]
        raise RunnerError(lines[-1][:160] if lines else f"FFmpeg {process.returncode}")
    return out


def cover_jpeg(picture: Path, side: int = 1200) -> bytes:
    """The user's picture as a JPG, at most ``side`` pixels: a 12 MB photo would
    go into every file."""
    if picture.suffix.lower() not in PICTURES:
        raise RunnerError(tr("This file is not a JPG, PNG, WebP or BMP picture."))
    if picture.stat().st_size > PICTURE_MAX:
        raise RunnerError(tr("This picture is over 50 MB. Choose a smaller one."))
    return _as_jpeg(picture.read_bytes(), side)


def _as_jpeg(data: bytes, side: int = 1200) -> bytes:
    """A picture's bytes as a JPG. Turned the way the phone held it, white
    where it was see-through. Given to FFmpeg as bytes: in a path, "%03d" is
    a pattern."""
    shape = (f"[0:v:0]scale=w='min({side},iw)':h='min({side},ih)':force_original_aspect_ratio=decrease,"
             "format=rgba,split[a][b];[a]drawbox=c=white:t=fill:replace=1[w];"
             "[w][b]overlay=format=auto,format=yuvj420p[c]")
    unread = tr("This file could not be read as a picture.")
    made = _ffmpeg(["-i", "pipe:0", "-filter_complex", shape, "-map", "[c]", "-frames:v", "1",
                    "-c:v", "mjpeg", "-q:v", "2", "-f", "mjpeg", "pipe:1"], data, 60, unread)
    if not made:
        raise RunnerError(unread)
    return made


def _facts(path: Path) -> dict:
    """A file's artist, album artist, length and tracks, asked to the file."""
    ffmpeg = tools.installed_path("ffmpeg")
    if ffmpeg is None:
        raise RunnerError(tr("FFmpeg is not installed."))
    found = subprocess.run(
        [str(ffmpeg.with_name("ffprobe.exe")), "-v", "error", "-show_entries",
         "format=duration:format_tags=artist,album_artist:stream_tags=artist,album_artist:"
         "stream=codec_type:stream_disposition=attached_pic", "-of", "json", str(path)],
        capture_output=True, stdin=subprocess.DEVNULL, timeout=60, creationflags=_NO_WINDOW)
    answer = json.loads(found.stdout.decode("utf-8", "replace") or "{}")
    facts = answer.get("format") or {}
    tags = {k.lower(): v for k, v in (facts.get("tags") or {}).items()}
    streams = [s for s in answer.get("streams") or [] if isinstance(s, dict)]
    if path.suffix.lower() in (".opus", ".ogg"):        # written on their sound, not on the file
        for sound in (s for s in streams if s.get("codec_type") == "audio"):
            tags = {k.lower(): v for k, v in (sound.get("tags") or {}).items()}
    pictures = [bool((s.get("disposition") or {}).get("attached_pic"))
                for s in streams if s.get("codec_type") == "video"]
    return {"artist": tags.get("artist", ""), "album_artist": tags.get("album_artist", ""),
            "length": float(facts.get("duration") or 0),
            "covers": pictures,                 # per picture track: is it a cover?
            "tracks": (pictures.count(False), *(sum(s.get("codec_type") == kind for s in streams)
                                                for kind in ("audio", "subtitle")))}


# The site's own pictures, the best one last. The first ones asked are often
# missing (six 404 on "Me at the zoo", 2026-12-22): the next is tried, as
# yt-dlp does. Never through yt-dlp itself: its --write-thumbnail writes
# "Title.webp" in the user's folder first, whatever place it is given (seen
# the same day), and a picture of his by that name would be taken.
_PICTURE_TRIES = 15
_PICTURE_SECONDS = 40


def _site_picture(addresses: list[str], page: str) -> bytes | None:
    """The video's picture as a JPG, or None when none of them can be read."""
    split = urllib.parse.urlsplit(page)
    ends = time.monotonic() + _PICTURE_SECONDS
    known = [a for a in addresses if isinstance(a, str) and a.startswith(("http://", "https://"))]
    for address in known[::-1][:_PICTURE_TRIES]:
        left = ends - time.monotonic()
        if left <= 0:
            break
        try:
            request = urllib.request.Request(address, headers={
                "User-Agent": _BROWSER, "Referer": f"{split.scheme}://{split.netloc}/"})
            with urllib.request.urlopen(request, timeout=min(20, left)) as answer:
                data = answer.read(10 * 1024 * 1024 + 1)
            if data and len(data) <= 10 * 1024 * 1024:
                return _as_jpeg(data)
        except Exception:
            continue            # the next one; none at all is said on the row
    return None


def _tagged(path: Path, facts: dict, cover: str, picture: bytes | None, labels: list[str],
            on_start: Callable[[subprocess.Popen], None] | None) -> None:
    """Write ``path`` again with its cover and labels, the sound and the
    picture copied as they are; the old file goes only for a whole new one."""
    partial = path.with_name(path.name + ".tmp")
    kind = path.suffix.lower().lstrip(".")
    attached: Path | None = None
    # A cover already there and kept: an MKV, an Opus and an OGG lose it when
    # the file is written again, so it is put back.
    if picture is None and cover != "none" and True in facts["covers"] and kind in ("mkv", "opus", "ogg"):
        picture = formats.picture_in(path, formats.look(path))
        if picture is None:
            raise RunnerError(tr("the cover already there could not be read"))
    if kind not in formats.COVER:
        picture = None
    command = ["-i", str(path)]
    fed = picture                   # what FFmpeg reads on its input, if anything
    if picture is not None and kind in ("opus", "ogg"):
        command += ["-f", "ffmetadata", "-i", "pipe:0"]
        fed = _ogg_picture(picture)
    elif picture is not None and kind != "mkv":
        command += ["-f", "mjpeg", "-i", "pipe:0"]
    if kind in formats.VIDEO and kind != "mp4":
        for n, is_cover in enumerate(facts["covers"]):
            if not is_cover:
                command += ["-map", f"0:v:{n}"]
        command += ["-map", "0:a?", "-map", "0:s?"]
        ending = ["-strict", "unofficial", "-f", formats.MUXER[kind]]
        if kind == "mov":
            ending = ["-movflags", "+faststart", *ending]
        elif kind == "avi":
            films = formats.look(path)["films"]
            ending = [*(formats.avi_rate(films[0]) if films else []), *ending]
        elif kind == "mkv" and picture is not None:
            extra, attached = formats.mkv_cover(picture, path.parent)
            ending, fed = [*extra, *ending], None
    elif kind in ("opus", "ogg"):
        command += ["-map", "0:a:0"]
        if picture is not None:
            command += ["-map_metadata", "0", "-map_metadata:s:a:0", "0:s:a:0", "-map_metadata:s:a:0", "1:g"]
        labels = ["-metadata:s:a:0" if x == "-metadata" else x for x in labels]
        ending = ["-f", formats.MUXER[kind]]
    elif kind == "wav":
        command += ["-map", "0:a:0"]
        ending = ["-f", "wav"]
    elif kind == "mp4":
        # Its tracks by kind: "-map 0" also takes a chapters track FFmpeg
        # cannot copy (it writes the chapters again by itself).
        for n, is_cover in enumerate(facts["covers"]):
            if not is_cover or (picture is None and cover != "none"):
                command += ["-map", f"0:v:{n}"]
        command += ["-map", "0:a?", "-map", "0:s?"]
        if picture is not None:
            command += ["-map", "1:v:0", f"-disposition:v:{facts['covers'].count(False)}", "attached_pic"]
        # Playable while it is still coming, as yt-dlp writes it; "unofficial":
        # without it FFmpeg leaves out a Dolby Vision video's own mark.
        ending = ["-movflags", "+faststart", "-strict", "unofficial", "-f", "mp4"]
    else:
        command += ["-map", "0:a:0"]
        if picture is not None:
            command += ["-map", "1:v:0", "-disposition:v", "attached_pic", "-metadata:s:v",
                        "title=Album cover", "-metadata:s:v", "comment=Cover (front)"]
        elif cover != "none":
            command += ["-map", "0:v?"]
        ending = [*(["-id3v2_version", "3"] if kind == "mp3" else []), "-f", formats.MUXER[kind]]
    try:
        # 10 min, and more for a big video on a slow disk (about 20 MB/s).
        limit = 600 + path.stat().st_size // (20 * 1024 * 1024)
        _ffmpeg([*command, "-c", "copy", *labels, *ending, str(partial)], fed, limit,
                on_start=on_start)
        # Exit code 0 is not proof: the new file must be as long as the old,
        # with the same tracks.
        new = _facts(partial)
        if (abs(new["length"] - facts["length"]) > max(1.0, facts["length"] * 0.02)
                or new["tracks"] != facts["tracks"]):
            raise RunnerError(tr("the new file was not complete"))
        formats.put(partial, path)
    except Exception:
        _drop(partial)
        raise
    finally:
        if attached is not None:
            _drop(attached)


def _ogg_picture(picture: bytes) -> bytes:
    """A cover as an Opus or an OGG holds it: FLAC's own picture block, as
    text, in FFmpeg's list of labels (seen read back as a cover, 2026-12-28)."""
    kind = b"image/png" if picture.startswith(b"\x89PNG") else b"image/jpeg"
    block = (struct.pack(">II", 3, len(kind)) + kind + struct.pack(">IIIII", 0, 0, 0, 0, 0)
             + struct.pack(">I", len(picture)) + picture)
    text = base64.b64encode(block).decode("ascii").replace("=", "\\=")
    return f";FFMETADATA1\nMETADATA_BLOCK_PICTURE={text}\n".encode("ascii")


def own_tags(files: list[Path], cover: str, cover_file: str, artist: str | None,
             on_step: Callable[[str], None] | None = None,
             on_start: Callable[[subprocess.Popen], None] | None = None,
             about: dict[Path, About] | None = None, page: str = "",
             stopped: Callable[[], bool] = lambda: False, mode: str = "mp3", fmt: str = "") -> str:
    """Put the user's cover and artist into these finished files. A sound
    already has the program's own: "" leaves its cover, None its artist. An
    video has neither: "video" is the video's picture, chosen; "" the same one,
    the usual (the user, 2026-12-22: "I prefer to have cover"), so a video
    that has none says nothing; None the artist the program knows
    (``about``). Returns the row's
    sentence, "" when all went well. Never raises: the download is done, and
    a cover that could not be written must not turn it into a failure."""
    ours = [f for f in files if f.suffix.lower() == "." + formats.ending(mode, fmt) and f.is_file()]
    if formats.ending(mode, fmt) not in formats.COVER:
        # The card shows no Cover row for these. Only a row kept from before
        # can still ask one: said, never dropped.
        refused = tr("A {format} file cannot hold a cover, so it has none.",
                     format=formats.name(mode, fmt)) if ours and cover in ("mine", "video") else ""
        said = own_tags(ours, "none", "", artist, on_step, on_start, about, page, stopped, mode, fmt) \
            if ours and cover != "none" else None
        if said is not None:
            return " ".join(filter(None, [refused, said]))
    usual = mode == "mp4" and not cover
    if usual:
        cover = "video"
    if not ours:
        # A live recording kept as .ts, a video that came as .webm: neither
        # can take them. Said only when the user asked for something.
        others = [f for f in files if f.suffix.lower() in (".ts", ".mp4", ".webm", ".mkv", ".flv", ".mov") and f.is_file()]
        # A sound-only page asked as MP4 (SoundCloud): their picture and their
        # artist were dropped with no word (hunt of 2026-12-23). The card's own
        # artist, not touched, is no choice: nothing is said of it.
        sounds = [f for f in files if f.suffix.lower() in (".mp3", ".m4a", ".opus", ".ogg") and f.is_file()]
        if mode == "mp4" and sounds and not others:
            known = (about or {}).get(sounds[0]) or About()
            if cover == "mine" or artist and artist != clean_artist(known.artist):
                return tr("Your cover and artist were not written: this file is sound only. "
                          "Choose Sound to have them.")
            return ""
        if mode == "mp4" and others and (cover != "none" and not usual or artist):
            return tr("The cover and the artist were not written in this {ending} file.", ending=others[0].suffix)
        return ""
    if mode == "mp3" and not cover and artist is None:
        return ""
    notes: list[str] = []
    picture: bytes | None = None
    if cover == "mine":
        try:
            picture = cover_jpeg(Path(cover_file))
        except FileNotFoundError:
            notes.append(tr("Your picture was moved or deleted, so it is not on the file."))
        except Exception as problem:
            notes.append(tr("Your picture could not be used: {why}", why=cookies.redact(str(problem))))
        if picture is None:             # the video's own, on both
            usual = mode == "mp4"
            cover = "video" if usual else ""
    failed: list[str] = []
    bare = 0
    cut = False                             # Stop came before the end
    for path in ours:
        known = (about or {}).get(path) or About()
        try:
            facts = _facts(path)
            wanted = artist if artist is not None or mode == "mp3" else clean_artist(known.artist)
            labels = []
            if wanted is not None and wanted != facts["artist"]:
                labels += ["-metadata", f"artist={wanted}"]
            # Players group by the album artist: the old name stayed there.
            # Only with a changed artist: the card sends the name it shows,
            # and an untouched song lost its own album artist (tier A check).
            if labels and facts["album_artist"] and wanted != facts["album_artist"]:
                labels += ["-metadata", f"album_artist={wanted}"]
            if on_step and (cover in ("mine", "video") and not (usual and not known.pictures) or labels):
                on_step(tr("writing the cover and the artist"))
            mine = picture
            has_cover = True in facts["covers"]
            if cover == "video" and not has_cover:      # yutto writes its own
                mine = _site_picture(known.pictures, page)
                bare += mine is None and bool(known.pictures or not usual)
            if mine is None and not labels and not (cover == "none" and has_cover):
                continue                    # already what the card showed
            if stopped():
                cut = True
                break
            _tagged(path, facts, cover, mine, labels, on_start)
        except Exception as problem:
            if stopped():
                cut = True                  # Stop ended its FFmpeg: no failure
                break
            why = getattr(problem, "strerror", "") or str(problem)
            failed.append(cookies.redact(why))
    if cut:
        return tr("The file is fine, but its cover and artist were not written.")
    if bare == 1 and len(ours) == 1:
        notes.append(tr("Saved without a cover picture."))
    elif bare:
        notes.append(tr_n(bare, "{n} of {total} videos was saved without a cover picture.",
                          "{n} of {total} videos were saved without a cover picture.", total=len(ours)))
    if failed and mode == "mp4":
        notes.append(tr_n(len(failed), "The cover and the artist could not be written ({why}). "
                          "The video itself is fine.",
                          "The cover and the artist could not be written on {n} videos ({why}). "
                          "The videos themselves are fine.", why=failed[0][:160]))
    elif failed:
        notes.append(tr_n(len(failed), "The cover and the artist you chose could not be written ({why}). "
                          "The file itself is fine.",
                          "The cover and the artist you chose could not be written on {n} files ({why}). "
                          "The files themselves are fine.", why=failed[0][:160]))
    return " ".join(notes)


def _to_sound(video: Path, target: Path, quality: str = "best", remove: bool = True,
              on_start: Callable[[subprocess.Popen], None] | None = None,
              on_step: Callable[[str], None] | None = None,
              tags: dict[str, str] | None = None, cover: Path | None = None) -> Path:
    """Keep only the sound of a downloaded video, as an MP3 or another sound
    format: ``target``'s ending says which (formats.py).

    Kuaishou has no separate music link to ask for, so a sound means "the
    sound of this video". ``quality`` is the window's kbps ("320", "192", "128"), or
    "best" -- LAME's top variable setting, as yt-dlp's own "best" MP3.
    ``video`` is removed once the MP3 exists, only when ``remove`` says it is
    ours; if FFmpeg is missing or fails, the user is told and keeps the video.
    FFmpeg is handed to ``on_start`` so Stop reaches it too: a 60-minute
    recording takes a while to convert.
    ``tags`` (title, artist) and ``cover`` (a picture file, removed here) go
    into the MP3 as ID3v2.3, the version yt-dlp writes and Windows reads
    (Phase 2 item 5).
    """
    kind = target.suffix.lower().lstrip(".")
    named = formats.NAMES.get(kind, kind.upper())
    ffmpeg = tools.installed_path("ffmpeg")
    if ffmpeg is None:
        if cover:
            try:
                cover.unlink(missing_ok=True)
            except OSError:
                pass                    # the said error below wins
        raise RunnerError(tr(
            "The video was downloaded ({name}), but FFmpeg is not "
            "installed, so it could not be turned into {format}.", name=video.name, format=named))
    if on_step:
        on_step(tr("making the {format}", format=named))    # the row says it, never a frozen 100%
    # An Opus and an OGG take a cover only once they exist (`_tagged`, below).
    late = cover is not None and kind in ("opus", "ogg")
    # The cover as a JPEG marked "front cover", whatever the site sent
    # (TikTok's may be WebP); without one, the sound only, as before.
    picture = (["-i", str(cover), "-map", "0:a:0", "-map", "1:v:0", "-c:v", "mjpeg",
                "-q:v", "2", "-disposition:v", "attached_pic"]
               if cover and not late else ["-map", "0:a:0", "-vn"])
    labels = [arg for key, value in (tags or {}).items() for arg in ("-metadata", f"{key}={value}")]
    # Written as `.tmp`, renamed once whole (as `_repackage_to_mp4`).
    partial = target.with_name(target.name + ".tmp")
    try:
        process = subprocess.Popen(
            [str(ffmpeg), "-y", "-i", str(video), *picture, *formats.sound_arguments(kind, quality),
             *labels, "-f", formats.MUXER[kind], str(partial)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW,
        )
    except OSError as problem:
        # FFmpeg removed or blocked after the check above: Windows' raw
        # "[WinError 2]" reached the row and the cover stayed (round 28).
        if cover:
            try:
                cover.unlink(missing_ok=True)
            except OSError:
                pass
        failure = RunnerError(tr(
            "The video was downloaded ({name}), but FFmpeg could not be started "
            "({why}), so it could not be turned into {format}. "
            "The video is kept.", name=video.name, why=problem.strerror or problem, format=named))
        failure.kept_said = True        # _sound_not_made: it says what was kept
        raise failure from problem
    if on_start:
        on_start(process)
    try:
        code = process.wait()
        if late and code == 0:
            try:
                ready = target.with_name(f"{target.stem}.teleloadzai-audio.{kind}")
                partial.replace(ready)
                try:
                    _tagged(ready, _facts(ready), "", _as_jpeg(cover.read_bytes()), [], on_start)
                finally:
                    ready.replace(partial)
            except (OSError, RuntimeError):
                pass            # "Saved without a cover picture." says it (ytdlp.cover_note)
    finally:
        # Guarded: a held picture raised here after the MP3 was made, and
        # the row failed with Windows' raw words (round 58). It is in our
        # own work folder, removed with it.
        if cover:
            try:
                cover.unlink(missing_ok=True)
            except OSError:
                pass
    if code != 0 or not partial.is_file() or partial.stat().st_size == 0:
        _drop(partial)
        failure = RunnerError(tr("The video was downloaded ({name}), but turning it into "
                                 "{format} failed. The video is kept.", name=video.name, format=named))
        failure.kept_said = True        # _sound_not_made: it says what was kept
        raise failure
    try:
        partial.replace(target)
    except PermissionError as problem:
        # The old MP3 open in a player: Windows' bare "[WinError 5]" reached
        # the row, and the .tmp and the step video stayed (round 6 of the hunt).
        _drop(partial)
        if remove:
            _drop(video)
        raise RunnerError(_held_sentence(target)) from problem
    if remove and not _drop(video):
        # The MP3 is made: a held video never undoes it -- but it stays
        # beside the MP3, said rather than silent (round 60).
        from . import console
        console.add("app", tr("{app}: the {format} is made, but {name} could not be "
                              "deleted (Windows still holds it). It is in {folder}.",
                              format=named, name=video.name, folder=video.parent), "err")
    return target


_held_sentence = ytdlp.held_sentence     # one sentence for every program (round 7)


# What a tool can hand back that holds sound. Pictures are left alone.
_SOUND_SUFFIXES = {".mp4", ".m4v", ".mkv", ".webm", ".mov", ".avi", ".flv", ".ts",
                   ".m4a", ".aac", ".wav", ".flac", ".ogg", ".opus"}


def _has_sound(path: Path) -> bool:
    """Does this file hold a sound track? Asked to ffprobe; when it cannot
    answer, yes -- FFmpeg will then say what is wrong."""
    ffmpeg = tools.installed_path("ffmpeg")
    probe = ffmpeg.with_name("ffprobe.exe") if ffmpeg else None
    if probe is None or not probe.is_file():
        return True
    try:
        found = subprocess.run(
            [str(probe), "-v", "error", "-select_streams", "a",
             "-show_entries", "stream=index", "-of", "csv=p=0", str(path)],
            capture_output=True, text=True, stdin=subprocess.DEVNULL,
            timeout=60, creationflags=_NO_WINDOW)
    except Exception:
        return True
    return found.returncode != 0 or bool(found.stdout.strip())


def _sound_not_made(problem: Exception, named: str) -> str:
    """A kept recording whose sound could not be made: the reason, washed, and
    what was kept, said once (`_sound_of`'s own sentence may say it)."""
    said = cookies.redact(str(problem))[:200].strip()
    # A flag, not the word "kept" looked for: translated, it is another word.
    if getattr(problem, "kept_said", False):
        return said
    if not said:
        return tr("The {format} could not be made. The recording was kept as it was.", format=named)
    if not said.endswith((".", "!", "?", "。", "！", "？")):
        said += "."
    return tr("The {format} could not be made. {why} The recording was kept as it was.", format=named, why=said)


def _joined(recorded: list[Path]) -> tuple[list[Path], str]:
    """(the files, what to say): a live recording whose picture and sound are
    two files becomes one MP4. N_m3u8DL-RE joins them itself at its end, and
    Stop ends it before: a silent video stayed beside its sound, with no word
    (audit of 2026-12-22; once at its time limit too, 1 run of 7). Two whole
    files are kept, and said, when they cannot be joined."""
    if len(recorded) < 2:
        return recorded, ""
    films = [p for p in recorded if p.suffix.lower() in _SOUND_SUFFIXES and ytdlp.has_video(p)]
    sounds = [p for p in recorded if p.suffix.lower() in _SOUND_SUFFIXES and p not in films and _has_sound(p)]
    if len(films) != 1 or not sounds or _has_sound(films[0]):
        return recorded, ""
    film = films[0]
    apart = tr("The picture and the sound could not be joined: they are in separate files.")
    ffmpeg = tools.installed_path("ffmpeg")
    if ffmpeg is None:
        return recorded, apart
    target = film.with_suffix(".mp4")
    partial = target.with_name(target.name + ".tmp")
    command = [str(ffmpeg), "-y", "-i", str(film)]
    for sound in sounds:
        command += ["-i", str(sound)]
    command += ["-map", "0:v"]
    for number in range(1, len(sounds) + 1):
        command += ["-map", f"{number}:a"]
    process = None
    try:
        process = subprocess.Popen([*command, "-c", "copy", "-movflags", "+faststart", "-f", "mp4", str(partial)],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW)
        children.bind(process)
        if process.wait(timeout=1800) != 0 or not _has_sound(partial) or not ytdlp.has_video(partial):
            raise RunnerError("not joined")
        partial.replace(target)
    except Exception:
        if process is not None and process.poll() is None:
            children.stop_tree(process)
        _drop(partial)
        return recorded, apart
    for used in (film, *sounds):
        if used != target:
            _drop(used)             # whole in the MP4; refused, it goes with the work folder
    return [p for p in recorded if p != film and p not in sounds] + [target], ""


def _sound_of(written: list[Path], request: Request,
              on_start: Callable[[subprocess.Popen], None] | None,
              on_step: Callable[[str], None] | None = None) -> list[tuple[Path, str]]:
    """The sound for the tools that only hand back a video (streamlink, XHS-Downloader,
    N_m3u8DL-RE): our FFmpeg keeps the sound, at the kbps the user chose.

    Everything here is in the run's own work folder (`_work_folder`), so the
    videos are ours and go once their MP3 exists. Until 2026-10-18 this ran
    in the user's folder and took every new video there as the tool's -- a
    YouTube MP4 downloading at the same time was turned into an MP3 and
    deleted (silent-failure hunt, reproduced with a fake tool).
    Returns (sound in the work folder, the name it should have in the user's).
    """
    candidates = [p for p in written if p.suffix.lower() in _SOUND_SUFFIXES and p.is_file()]
    if not candidates:
        raise RunnerError(tr(
            "The program downloaded no video or sound file, so there is no sound to "
            "keep."))
    # A track with no sound is a step, not a source: N_m3u8DL-RE hands back
    # the picture and the sound as two files, and the picture failed first --
    # the row said "the MP3 failed" beside a real MP3 (round 8, real tool).
    sources = [p for p in candidates if _has_sound(p)]
    if not sources:
        raise RunnerError(tr("The program downloaded a video with no sound, so there is "
                             "no sound to keep."))
    # The "Save as" name fits one file; several keep the tool's own names.
    chosen = request.out_name if len(sources) == 1 else ""
    final = [(p, p.name) for p in written if p not in candidates]
    for source in sources:
        # These tools hand back a file and no data: the title only, the
        # card's, else the name -- no artist, no cover (none is known).
        kind = request.ending
        made = _to_sound(source, source.with_name(free_name(source.parent, source.stem, kind) + f".{kind}"),
                         request.quality, on_start=on_start, on_step=on_step,
                         tags=_tags(request.title or chosen or source.stem))
        final.append((made, (chosen or source.stem) + f".{kind}"))
    return final


def _films_of(written: list[Path], request: Request,
              on_start: Callable[[subprocess.Popen], None] | None,
              on_step: Callable[..., None] | None) -> list[tuple[Path, str]]:
    """The work folder's videos in the format asked (formats.make_video);
    everything else as it is. What `_move_out` takes."""
    final: list[tuple[Path, str]] = []
    for path in written:
        if not request.fmt or path.suffix.lower() not in _SOUND_SUFFIXES or ytdlp.has_video(path) is False:
            final.append((path, path.name))
            continue
        made = path.with_name(f"{path.stem}.{request.fmt}")
        if made == path:
            final.append((path, path.name))
            continue
        try:
            _make(path, made, request, on_start, on_step)
        except formats.FormatError as problem:
            raise _not_made(problem, request, path.name) from problem
        if not _drop(path):
            # Held: it goes with the work folder, never into the user's.
            pass
        final.append((made, made.name))
    return final


# The tools that can record a live stream into one growing file at the top
# of their work folder. Stop is how such a recording ends, so what they
# recorded is kept -- streamlink always (it only records lives), N_m3u8DL-RE
# only when it said the stream is live (`Recipe.live_sign`). Round 7 kept
# N_m3u8DL-RE's work on every Stop, on the belief that a normal download
# writes nothing at the top until the end; round 8 proved it false.
LIVE_RECORDERS = ("streamlink", "n-m3u8dl-re")

# Pieces a tool leaves while it works -- never a finished file. `.mark` are
# our own notes in the work folder (which tool, and whether it is live).
# "*.m4s": yutto's picture and sound before it joins them. A failed run
# moved `<title>_video.m4s` and `<title>_audio.m4s` into the user's folder as
# "saved before it failed" (a Bilibili timeout, 2026-11-09, real run).
_PIECES = ("*.part", "*.tmp", "*.ytdl", "*.mark", "*.m4s")
# Tools whose finished files are kept when Stop is pressed: each file is
# written as "<name>.part" and moved into place whole, so a file without
# ".part" is finished (read in gallery-dl 1.32.20's own code: `downloader.part`
# on by default, `PathFormat.part_enable` / `finalize`; not turned off by our
# recipe). Not yutto (its MP4 is written by FFmpeg in place, a Stop can cut
# it) nor XHS-Downloader (its way of writing is not known).
_KEPT_ON_STOP = ("gallery-dl",)
_LIVE_MARK = "teleloadzai-live.mark"

# The work folders that exist right now, one path per line. A crash or a
# closed console skips our clean-up, and the folder is hidden: its download
# stayed there unseen, taking the disk (round 2 of the hunt, 2026-10-18).
# `sweep_work_folders` deals with them at the next start.
WORK_LIST = DATA_DIR / "work-folders.txt"
_work_lock = threading.Lock()


def _note_work(work: Path, present: bool) -> None:
    with _work_lock:
        try:
            known = set(WORK_LIST.read_text(encoding="utf-8").splitlines()) \
                if WORK_LIST.is_file() else set()
            known.discard("")
            (known.add if present else known.discard)(str(work))
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            temporary = WORK_LIST.with_name(WORK_LIST.name + ".tmp")
            temporary.write_text("\n".join(sorted(known)), encoding="utf-8")
            temporary.replace(WORK_LIST)
        except OSError:
            # The folder is still cleaned after the run; only a crash would
            # leave it unswept. Said, never swallowed.
            print(f"Could not note the work folder {work} in {WORK_LIST.name}.")


def _work_folder(out_dir: Path, tool_id: str = "") -> Path:
    """A folder of this run's own, inside the user's folder.

    Watching the user's folder could not tell this tool's files from another
    download's running beside it: with 2 downloads at once, a tool that
    failed was shown "done" with the other job's video, and an MP3 job
    converted and deleted the other job's MP4 (2026-10-18). A tool writes
    here; what it finished is moved out (`_move_out`); the rest goes with
    the folder. Inside the user's folder, so the move is a rename on the
    same disk, never a copy.

    No dot or underscore in front: XHS-Downloader strips both from the
    folder name it is given (its own name cleaner, read in its code), and
    would have written beside our folder instead of inside it.
    """
    make_folder(out_dir)
    work = out_dir / f"teleloadzai-{uuid.uuid4().hex[:8]}"
    try:
        work.mkdir()            # a new name: never someone else's folder
    except OSError as problem:
        raise RunnerError(tr("{app} could not write in {folder}. Choose another folder. "
                             "(Windows says: {why})", folder=out_dir,
                             why=problem.strerror or problem)) from problem
    _note_work(work, True)
    try:
        # Which tool, for the start-up sweep after a crash.
        (work / f"{tool_id or 'tool'}.tool.mark").write_text(tool_id, encoding="utf-8")
    except OSError:
        pass
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.kernel32.SetFileAttributesW(str(work), 0x2)   # hidden
    return work


def _drop_work(work: Path) -> None:
    """Delete a work folder. One that cannot go yet (a file still held) stays
    on the list, and the next start deals with it."""
    shutil.rmtree(work, ignore_errors=True)
    if not work.exists():
        _note_work(work, False)


_JOB_MARK = "job.mark"       # a "*.mark": never taken for a download


def sweep_work_folders() -> list[tuple[str, Path]]:
    """At start: the work folders a crash left. Their finished files are put
    in the user's folder, never over one of his (a free name); the rest goes.
    A file that cannot be moved keeps its folder, never deleted with it
    (hunt of 2026-10-31): the next start tries again.
    Returns (row id or "", file) for each file saved -- the row it finishes
    is then no longer offered "Continue" -- and ("", folder) for each folder
    kept back, so both can be said."""
    if not WORK_LIST.is_file():
        return []
    saved: list[tuple[str, Path]] = []
    for line in WORK_LIST.read_text(encoding="utf-8").splitlines():
        work = Path(line)
        if not line or not work.name.startswith("teleloadzai-") or not work.is_dir():
            # Its folder cannot be opened (a USB drive unplugged): not gone, the
            # next start looks again (audit of 2026-12-22, a file forgotten).
            if not line or not work.name.startswith("teleloadzai-") or work.parent.is_dir():
                _note_work(work, False)
            continue
        # A normal N_m3u8DL-RE download cut off by a crash holds a half
        # file (the picture without its sound): nothing is rescued from it.
        # A live recording, or another tool's finished files, are.
        half = (work / "n-m3u8dl-re.tool.mark").is_file() and not (work / _LIVE_MARK).is_file()
        # yutto writes its MP4 straight under its final name and deletes its
        # pieces only after a good merge: a piece still here means the MP4 may
        # be cut (audit of 2026-12-22: a broken video, the row "done").
        half = half or ((work / "yutto.tool.mark").is_file() and any(work.rglob("*.m4s")))
        try:
            owner = (work / _JOB_MARK).read_text(encoding="utf-8").strip()
        except OSError:
            owner = ""
        stuck = False
        for path in ([] if half else work.iterdir()):
            if path.is_file() and not any(path.match(x) for x in (*_PIECES, "*.db")):
                stem, ending = path.stem, path.suffix.lstrip(".")
                target = work.parent / (free_name(work.parent, stem, ending) + path.suffix)
                try:
                    os.rename(path, target)
                    saved.append((owner, target))
                except OSError:
                    stuck = True
        if stuck:
            saved.append(("", work))
        else:
            _drop_work(work)
    return saved


def _finished(work: Path, recipe: Recipe, top_only: bool = False) -> list[Path]:
    """The files a tool finished in its work folder. Its bookkeeping, its
    clutter and its unfinished pieces are not downloads."""
    found = work.iterdir() if top_only else work.rglob("*")
    return sorted(p for p in found if p.is_file()
                  and not any(p.match(x) for x in (*recipe.ignore, *recipe.litter, *_PIECES)))


def _move_out(pairs: list[tuple[Path, str]], request: Request,
              own_names: bool) -> tuple[list[Path], list[str]]:
    """Move finished files from the work folder into the user's folder.

    Decision 24 decides what happens when the name is taken. Replaced only
    when the user asked: "Download again", or the very name he chose in
    "Save as" (Windows asked about that one, and only that one -- a post's
    other files keep the tool's names). Otherwise his file stays, and:
    ``own_names`` (streamlink, N_m3u8DL-RE: a name WE gave, from the title)
    -> the new file gets "name (2)" -- a second recording of a channel is not
    the first one; the post's own names (gallery-dl, XHS-Downloader) -> the
    same file is already there, and ours is dropped.
    When nobody asked, the move is a rename that REFUSES a taken name, so two
    jobs ending at the same moment cannot replace each other's file.
    Returns (files now in the user's folder, names that were already there).
    """
    moved: list[Path] = []
    already: list[str] = []
    for source, name in pairs:
        target = request.out_dir / name
        chosen = bool(request.out_file) and target.name == request.out_file
        replace = request.force or chosen
        if request.owner and not chosen:
            # Another link's file has this name: "name (2)", never lost, and
            # never replaced by this one's "Download again".
            stem, ending = Path(name).stem, target.suffix
            target = request.out_dir / (numbered(stem, copy_number(
                lambda n: [request.out_dir / (numbered(stem, n) + ending)], request.owner)) + ending)
        for _attempt in range(20):
            try:
                if replace:
                    os.replace(source, target)
                else:
                    os.rename(source, target)       # fails if the name is taken
                moved.append(target)
                break
            except FileExistsError:
                if not own_names:
                    already.append(name)
                    break
                target = request.out_dir / (free_name(request.out_dir, Path(name).stem,
                                                      target.suffix.lstrip(".")) + target.suffix)
            except OSError as problem:
                # The chosen name is held -- the old file open in a player.
                # The new one takes a free name beside it: a stopped live
                # recording was deleted with the work folder, and the row
                # said only "stopped" (round 5 of the hunt, 2026-10-18).
                spare = request.out_dir / (free_name(request.out_dir, Path(name).stem,
                                                     target.suffix.lstrip(".")) + target.suffix)
                try:
                    os.rename(source, spare)
                    moved.append(spare)
                    break
                except OSError:
                    pass
                failure = RunnerError(tr(
                    "“{name}” was downloaded, but could not be put in the folder: "
                    "{why}. It is moved there at the next start.",
                    name=name, why=problem.strerror or problem))
                failure.moves_later = True  # jobs.Job.moves_later
                failure.saved = moved       # the files before it ARE there: said
                failure.keep_work = True    # never deleted with the work folder
                raise failure from problem
    return moved, already


class _CookieStaysOnSite(urllib.request.HTTPRedirectHandler):
    """Follows redirects, but drops our Cookie header when the next address
    is not on `site`: Python copies every header onto a redirect, so a file
    link answering 302 to another host received the user's session cookie
    (round 26 of the final hunt, seen with two local servers; hard rule 1)."""

    def __init__(self, site: str) -> None:
        super().__init__()
        self.site = site.lower()

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None:
            parts = urllib.parse.urlsplit(new.full_url)
            host = (parts.hostname or "").lower()
            # And never in clear text: an https -> http redirect inside the
            # site sent the session cookie unencrypted (round 29).
            if parts.scheme != "https" or not (host == self.site or host.endswith("." + self.site)):
                new.remove_header("Cookie")
        return new


def _with_page_cookies(page: str, cookie: str) -> str:
    """Add the cookies TikTok hands out with the video's own page.

    Its file server wants `tt_chain_token`, measured 2026-09-24 with a 1 KB
    request: the video-page cookies -> 206; the same minus `tt_chain_token`
    -> 403. A log-in window closed on tiktok.com/login never gets that cookie,
    and a plain request for the video page does (seen twice the same day).
    So we do what a browser does: open the page, then fetch the file.

    ⚠️ The page must be asked WITH the cookies we hold. The token belongs to
    the visit that made it: measured the same day, held cookies + a token
    from an unrelated visit -> 403; held cookies + a token from a visit that
    carried them -> 206. The page goes to tiktok.com itself -- the same site
    those cookies came from.

    Only names we do not already hold are added -- a logged-in cookie is
    never replaced by a visitor's. Nothing here is written to disk; it lives
    for this one download (hard rule 1). If the page cannot be read, the held
    cookies go out unchanged and the fetch says what went wrong.
    """
    import http.cookiejar
    host = (urllib.parse.urlsplit(page).hostname or "").lower()
    if not (host == "tiktok.com" or host.endswith(".tiktok.com")):
        return cookie           # never send TikTok's cookies anywhere else
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar),
                                         _CookieStaysOnSite("tiktok.com"))
    headers = {"User-Agent": _BROWSER}
    if cookie:
        headers["Cookie"] = cookie
    try:
        with opener.open(urllib.request.Request(page, headers=headers), timeout=30) as answer:
            answer.read(1)
    except Exception:
        return cookie
    held = {part.split("=", 1)[0].strip() for part in cookie.split(";") if "=" in part}
    extra = [f"{c.name}={c.value}" for c in jar
             if c.name not in held and (c.domain.lstrip(".") == "tiktok.com"
                                        or c.domain.endswith(".tiktok.com"))]
    return "; ".join(p for p in [cookie.strip("; ")] + extra if p)


def _clean_name(data: dict) -> str:
    """A file name from what the site says, safe for Windows, or "".

    A caption ending in ".mp4" would give "….mp4.mp4" (dialogs.MEDIA_ENDING).
    """
    raw = without_media_ending(f"{data.get('nickname') or ''} {data.get('desc') or ''}".strip())
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", raw)[:120].strip().rstrip(".")


def _file_name(request: Request, found: str = "") -> str:
    """The file's base name, for the tools that let us choose it.

    The "Save as" choice first; then what the tool found in the post; then
    the title the card read; else "unknown" -- or "unknown (2)" when that is
    taken, so two videos without a title never share one name (asked by the
    user 2026-09-26). Until then a stream was always "stream.mp4", even
    when its title was on the card.
    """
    if request.out_name:
        # The user's own name is never cut: Windows asked about that one.
        if units(request.out_name) > name_room(request.out_dir):
            raise PathTooLong(tr(NAME_TOO_LONG))
        return request.out_name
    # Cut to what the folder leaves (a deep folder + a long caption went over
    # Windows' 260 characters, 2026-10-24).
    name = found or _clean_name({"desc": request.title})
    if name:
        return fit_name(request.out_dir, name)
    return free_name(request.out_dir, UNKNOWN, request.ending)


def _fetch(address: str, target: Path, site: str,
           on_progress: Callable[[int], None] | None, cookie: str = "",
           on_bytes: Callable[[int, int], None] | None = None,
           stop: threading.Event | None = None, keep_theirs: bool = False) -> None:
    """Download a direct link, reporting a real percentage.

    `keep_theirs`: a file that appeared under `target`'s name DURING the
    fetch is the user's, never written over -- the name was checked only
    before a fetch of a minute (round 3 of the hunt, 2026-11-22; decision 24).

    What the file servers demand, measured 2026-09-23 on a real TikTok video
    (a 1 KB range request each time):

        User-Agent + Referer             -> 403
        User-Agent + cookies             -> 403
        User-Agent + Referer + cookies   -> 206 video/mp4

    Douyin's server was content with the Referer alone; TikTok's wants both,
    exactly as a browser sends them.

    ⚠️ The cookie is sent ONLY when the file's server belongs to the same site
    (`v16-webapp-prime.tiktok.com` belongs to `tiktok.com`). A link handed to
    us can point anywhere, and a session cookie sent to a stranger's server is
    the account given away (hard rule 1).
    """
    headers = {
        "User-Agent": _BROWSER,
        "Referer": f"https://www.{site}/",
    }
    host = (urllib.parse.urlsplit(address).hostname or "").lower()
    # https only: an http:// file link on the site got the cookie in clear
    # text (round 29).
    if cookie and urllib.parse.urlsplit(address).scheme == "https" and (host == site or host.endswith("." + site)):
        headers["Cookie"] = cookie
    request = urllib.request.Request(address, headers=headers)
    make_folder(target.parent)
    partial = target.with_suffix(target.suffix + ".part")
    try:
        with urllib.request.build_opener(_CookieStaysOnSite(site)).open(request, timeout=60) as answer:
            # A page instead of the video ("log in", "not found", answered as
            # a success): 39 bytes were saved as an MP4, "Done" (2026-12-22).
            # Only when it says so: with no type given, Python answers "text/plain".
            if (answer.headers.get("Content-Type") or "").lower().startswith(("text/html", "application/json")):
                raise RunnerError(tr("The site sent a web page instead of the file. Nothing was saved: try again."))
            # Only videos and sounds come this way: a one-picture post was
            # saved as an MP4, "Done" (hunt of 2026-12-23).
            if (answer.headers.get("Content-Type") or "").lower().startswith("image/"):
                raise RunnerError(tr("This post is a picture, not a video. Nothing was saved."))
            total = int(answer.headers.get("Content-Length") or 0)
            done = 0
            with open(partial, "wb") as out:
                while True:
                    if stop is not None and stop.is_set():
                        raise RunnerError("Stopped.")   # the half file goes below
                    block = answer.read(256 * 1024)
                    if not block:
                        break
                    out.write(block)
                    done += len(block)
                    if on_progress and total:
                        on_progress(min(100, int(done * 100 / total)))
                    if on_bytes:
                        on_bytes(done, total)       # the size the site sent
        if partial.stat().st_size == 0:
            raise RunnerError(tr("The download came back empty."))
        # A connection that ends early is not an error to Python: the read
        # just returns nothing, and the loop ends as if the file were whole.
        # A server announcing 1,000,000 bytes and sending 300,000 gave a
        # 300,000-byte video under its real name, shown "done" (silent-
        # failure hunt, 2026-10-18).
        if total and done < total:
            raise RunnerError(tr(
                "The download was cut off at {done} MB of {total} MB. Nothing was kept: try again.",
                done=f"{done / 1048576:.1f}", total=f"{total / 1048576:.1f}"))
        if keep_theirs and target.exists():
            raise RunnerError(tr("“{name}” appeared in this folder during the download. "
                                 "It was kept, and nothing was saved over it. To replace it, press "
                                 "Retry, then Download again.", name=target.name))
        try:
            partial.replace(target)
        except PermissionError as problem:
            if target.exists():     # the user's file, held: not the folder's fault (round 6)
                raise RunnerError(_held_sentence(target)) from problem
            raise
    except urllib.error.HTTPError as problem:
        _drop(partial)
        # Its `reason` alone said "Forbidden": the 403 the user can search
        # for, or report, was dropped (round 28).
        raise RunnerError(tr("The video could not be downloaded: the server answered "
                             "HTTP {code} ({why}).", code=problem.code, why=problem.reason)) from problem
    except urllib.error.URLError as problem:
        _drop(partial)                      # never leave half a file behind
        raise RunnerError(tr("The video could not be downloaded: {why}", why=problem.reason)) from problem
    except (TimeoutError, ConnectionError, http.client.HTTPException, ssl.SSLError) as problem:
        # Cut DURING the fetch (Wi-Fi lost, the site closed the line): Python's
        # bare words reached the row, with no step (silent-failure hunt, 2026-11-22).
        _drop(partial)
        # Washed: http.client's InvalidURL quotes the signed file link, which
        # reached the row and jobs.json whole (round 29).
        raise RunnerError(tr("The connection was lost during the download ({why}). Nothing was kept: try again.",
                             why=cookies.redact(str(problem)) or type(problem).__name__)) from problem
    except OSError as problem:
        # The folder refused the file (read-only, a full disk): Windows' bare
        # "[Errno 13]" reached the row after a minute's wait (round 4 of the hunt).
        try:
            partial.unlink(missing_ok=True)
        except OSError:
            pass
        # The disk's refusals only; another OSError (a network code such as
        # WinError 10051) is the connection, not the folder (round 5 of the hunt).
        on_disk = (problem.errno in (errno.EACCES, errno.EPERM, errno.ENOSPC, errno.EROFS, errno.ENOENT,
                                     errno.EISDIR)
                   or getattr(problem, "winerror", None) in (3, 5, 32, 39, 112))
        if not on_disk:
            raise RunnerError(tr("The connection was lost during the download ({why}). Nothing was kept: try again.",
                             why=cookies.redact(str(problem)) or type(problem).__name__)) from problem
        raise RunnerError(tr("The video could not be saved in the folder ({why}). "
                             "Check that the folder can be written to and the disk has room.",
                             why=problem.strerror or problem)) from problem
    except Exception:
        _drop(partial)          # a held half file hid the said cut-off (round 60)
        raise


# What each tool REALLY does with the window's choices -- the window shows
# these and nothing else (the user, 2026-09-26: "don't fabricate something
# that does not exist"). Until then the Quality list was shown for every
# tool and only yt-dlp and streamlink ever received it.
#   "mp3" / "mp4": the button exists. Its value is the quality list the tool
#   takes ("kbps", "height"), or "" for none -- then "best" is sent.
#   "label": the MP4 button's words, where the tool hands back the post's own
#   files (pictures, videos) as they are, not an MP4 we chose.
#   "subs": the Subtitles row's choices reach it (Phase 2 item 7).
#   "tags": its MP4 can take a cover and an artist (`own_tags`) -- not
#   "Original files", which stay as they are. "picture": it gives the video's
#   own picture too.
# Read in each recipe on 2026-09-26; measured where a choice is passed on.
CHOICES: dict[str, dict] = {
    # Measured 2026-09-25/26 on real files: 2160/1080/720/480/360p and
    # 320/192/128 kbps each came out as asked. Subtitles probed 2026-10-25:
    # "In the video" = a mov_text track, nothing left beside it.
    "yt-dlp": {"mp3": "kbps", "mp4": "height", "subs": True, "tags": True, "picture": True},
    # Heights by its own ranks (_STREAMLINK_TOP), measured on a Twitch live, a
    # replay and a clip, 2026-12-23.
    # MP3, for the five below: the tool's video, then our FFmpeg keeps the
    # sound at the kbps asked (_to_mp3 / _sound_of). Measured 2026-09-26 with
    # ffprobe on real links, 128 and 320 each came out as asked.
    "streamlink": {"mp3": "kbps", "mp4": "height", "tags": True},
    "tiktokdownloader": {"mp3": "kbps", "mp4": "", "tags": True, "picture": True},
    "ks-downloader": {"mp3": "kbps", "mp4": "", "tags": True, "picture": True},
    # Neither the MP4 choice nor the quality reaches these: the post's own
    # files, as they are. gallery-dl makes no MP3.
    "gallery-dl": {"mp4": "", "label": N("Original files")},
    "xhs-downloader": {"mp3": "kbps", "mp4": "", "label": N("Original files")},
    # Subtitles: its -M / --select-subtitle, the three choices seen on the
    # disk 2026-10-25 (_n_m3u8dl_re).
    "n-m3u8dl-re": {"mp3": "kbps", "mp4": "", "label": N("Original file"), "subs": True},
    # MP4 only (the plan of 2026-11-09): MP3 and subtitles move the card to
    # yt-dlp. Heights seen 2026-11-09: 360p and 480p without a log-in, 1080p
    # with one -- capped by `top_height`.
    "yutto": {"mp4": "height", "tags": True, "picture": True},
}


# The formats in which a tool names its files itself, from the post: a name
# typed in "Save as" never reaches it (`_move_out` keeps the tool's names).
# XHS-Downloader's single MP3 is the exception -- ours, from its video
# (`_sound_of`). The window asks these for a FOLDER, not a name it would
# throw away (found 2026-10-24, checking "Choose for each" on every tool).
NAMES_ITSELF: dict[str, tuple[str, ...]] = {
    "gallery-dl": ("mp4", "mp3"),
    "xhs-downloader": ("mp4",),
}


def can_run(tool_id: str) -> bool:
    """True when we know how to drive this tool at all."""
    return tool_id in RECIPES or tool_id in ("yt-dlp", "tiktokdownloader", "ks-downloader")


# A tool can be installed and still be useless to us today. Offering it and
# failing on the button is a dead end, which decisions 6 and 15 forbid: a
# TikTok link proposed TikTokDownloader, looked ready, and answered "no
# runner" when pressed (found 2026-09-22 by the audit).
# Empty since f2 was removed (2026-09-26): kept for the next tool that is
# installed before we can drive it.
NOT_READY: dict[str, str] = {}


def unavailable_reason(tool_id: str) -> str | None:
    """Why this tool cannot be used right now, or None when it can."""
    if tool_id in NOT_READY:
        return NOT_READY[tool_id]
    if not can_run(tool_id):
        return tr("{app} cannot use this program yet")
    return None


# --------------------------------------------------------------------------
# the engine
# --------------------------------------------------------------------------

def _grown(folder: Path, before: dict[Path, tuple[int, float]],
           ignore: tuple[str, ...] = ()) -> int:
    """Bytes of the files that are new or changed since `before`.

    Only the folder itself and the folders that are new are opened: a user's
    Downloads folder can hold thousands of files, read once a second. A
    tool's own bookkeeping (`Recipe.ignore`) is not a download: without that,
    XHS-Downloader's 12 KB database read "12 KB so far" for 84 s while its
    video was being written elsewhere (seen 2026-09-26).
    """
    known = {path.parent for path in before}
    total = 0
    waiting = [folder]
    while waiting:
        current = waiting.pop()
        try:
            entries = list(os.scandir(current))
        except OSError:
            continue
        for entry in entries:
            try:
                path = Path(entry.path)
                if entry.is_dir(follow_symlinks=False):
                    if path not in known:
                        waiting.append(path)
                elif entry.is_file(follow_symlinks=False):
                    # The file itself, not the folder listing: Windows lists a
                    # file still being written at its old size -- gallery-dl's
                    # growing video read 0 bytes the whole way (2026-09-26).
                    info = path.stat()
                    if (before.get(path) != (info.st_size, info.st_mtime)
                            and not any(path.match(pattern) for pattern in ignore)):
                        total += info.st_size
            except OSError:
                continue            # a piece removed while we looked
    return total


def _child_environment(module: str, work: Path | None = None) -> dict:
    """UTF-8 forced, and our own package folder when we run a module."""
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    if module:
        libs = str(tools.libs_dir())
        # Never an empty entry: "pylibs;" ends with one, and Python reads it as
        # the folder the tool runs in. A Console command runs in the download
        # folder, and a json.py lying there was run instead of Python's own
        # (final hunt, 2026-12-02, seen). PYTHONSAFEPATH stops `-m` putting
        # that folder first too (Python 3.11+).
        env["PYTHONPATH"] = os.pathsep.join(
            part for part in [libs, *env.get("PYTHONPATH", "").split(os.pathsep)] if part)
        env["PYTHONSAFEPATH"] = "1"
        # Our Python read the user's own packages folder too (seen
        # 2026-12-14): one there could stand in for one missing from pylibs.
        env["PYTHONNOUSERSITE"] = "1"
    if module == "yutto" and work is not None:
        # yutto reads `yutto.toml` from where it runs, else from
        # XDG_CONFIG_HOME (or ~/.config) -- and its saved log-in from there
        # too (its 2.3.1 code). Pointed at our empty work folder, a yutto the
        # user set up outside Teleloadzai never changes our downloads, and
        # its log-in is never used without the user's "Use my log-ins".
        env["XDG_CONFIG_HOME"] = str(work)
    return env


def run(
    tool_id: str,
    request: Request,
    on_progress: Callable[[int], None] | None = None,
    on_start: Callable[[subprocess.Popen], None] | None = None,
    on_step: Callable[[str], None] | None = None,
    on_bytes: Callable[[int, int], None] | None = None,
    on_line: Callable[[str], None] | None = None,
) -> RunResult:
    """Run one specialist tool and report what it actually wrote."""
    if tool_id in ("tiktokdownloader", "ks-downloader"):
        try:
            if tool_id == "tiktokdownloader":
                # No command line exists for this one; it is driven over HTTP.
                return _tiktok(request, on_progress, on_start, on_step, on_bytes)
            return _kuaishou(request, on_progress, on_start, on_step, on_bytes)
        finally:
            _release(request)

    recipe = RECIPES.get(tool_id)
    if recipe is None:
        raise RunnerError(f"no recipe for {tool_id}")
    # A Bilibili language part yutto cannot read (decision 41's exception).
    from .detect import for_program
    fixed = for_program(request.url, tool_id)
    if fixed != request.url:
        if on_line:
            on_line(tr("{app}: link given to {tool} without its language part, "
                       "which {tool} cannot read yet: {url}", tool=tools.spec(tool_id).name, url=fixed))
        request = dataclasses.replace(request, url=fixed)

    if recipe.module:
        if tools.installed_path(tool_id) is None:
            raise RunnerError(_not_installed(tool_id))
        # Teleloadzai's own Python in bin\python (2026-12-14), the one pip
        # installed the package with -- never the Python running Teleloadzai:
        # packaged (step 6), that is Teleloadzai.exe itself, and "-m
        # gallery_dl" started a second app.
        python = tools.find_python()
        if python is None:
            raise RunnerError(tr("This program needs Python: see Programs."))
        exe = Path(python)
        head = [python, "-m", recipe.module]
    else:
        found = tools.installed_path(tool_id)
        if found is None:
            raise RunnerError(_not_installed(tool_id))
        exe, head = found, []

    # gallery-dl and XHS-Downloader name their files themselves, inside the
    # work folder ("teleloadzai-1a2b3c4d\", 21 more): a folder with no room
    # for a name is said in words BEFORE anything runs, not left to a raw
    # error. (Our own names are cut to fit: `_file_name`.)
    name_room(request.out_dir, NAME_ENDING + units("teleloadzai-00000000\\"))
    work = _work_folder(request.out_dir, tool_id)
    if request.job_id:
        try:
            (work / _JOB_MARK).write_text(request.job_id, encoding="utf-8")
        except OSError:
            pass            # only the crash sweep reads it
    keep = False
    try:
        if tool_id in cookies.AUTH_FILE_CAPABLE:
            # yutto: Bilibili's log-in in a file of its own, for this run
            # only, handed in as `cookie_file` (`_yutto`), gone afterwards.
            with cookies.yutto_auth(request.cookie_header) as auth:
                result = _run_in(work, recipe, exe, head, tool_id,
                                 dataclasses.replace(request, cookie_file=auth),
                                 on_progress, on_start, on_step, on_bytes, on_line)
                # No Bilibili log-in to give (none saved): yutto ran as a
                # visitor, whatever the switch said -- what needs.py learns
                # from this run must say so (hunt, 2026-11-15).
                result.no_login_given = auth is None
                return result
        return _run_in(work, recipe, exe, head, tool_id, request,
                       on_progress, on_start, on_step, on_bytes, on_line)
    except Exception as problem:
        # A finished file that could not be moved out stays in the work
        # folder, still listed: the next start puts it in the user's folder.
        keep = getattr(problem, "keep_work", False)
        raise
    finally:
        # What was finished has been moved out; what is left is the tool's
        # pieces and clutter, in a folder this run created.
        if not keep:
            _drop_work(work)


# N_m3u8DL-RE prints its messages one after another with no line break, each
# starting with its time: the whole run arrived as ONE line, cut at 200
# characters before the reason ("... 404") was reached (round 9 of the hunt).
# Its errors have no space before the ":" -- the reason stayed glued to the
# progress text and was cut before it (audit of 2026-12-22).
_STAMP = re.compile(r"(?=\d\d:\d\d:\d\d\.\d{3} (?:INFO|WARN|ERROR|DEBUG) ?:)")


def _lines(stream) -> Iterator[str]:
    """The tool's lines -- and, inside one, each message that starts with its
    time is a line of its own."""
    for raw in stream:
        for piece in _STAMP.split(raw.rstrip("\n")):
            yield piece


def _run_in(work: Path, recipe: Recipe, exe: Path, head: list[str], tool_id: str,
            request: Request,
            on_progress: Callable[[int], None] | None,
            on_start: Callable[[subprocess.Popen], None] | None,
            on_step: Callable[[str], None] | None,
            on_bytes: Callable[[int, int], None] | None,
            on_line: Callable[[str], None] | None = None) -> RunResult:
    """One tool run inside its work folder; finished files end in the user's."""
    # The tool is told the work folder. Names are still decided against the
    # user's folder when the files move out ("unknown (2)", decision 24).
    command = head + recipe.build(exe, dataclasses.replace(request, out_dir=work))
    tail: list[str] = []

    process = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,        # never wait for a human
        text=True,
        encoding=_encoding(recipe.encoding),
        errors="replace",
        bufsize=1,
        env=_child_environment(recipe.module, work),
        # A program run from our own folder drops its logs there: f2 wrote a
        # `logs/` folder straight into the project (2026-09-21). A module has
        # no folder of its own, so it works from the work folder instead.
        # A real program keeps its own folder, where its settings live.
        cwd=str(exe.parent) if not recipe.module else str(work),
        creationflags=_NO_WINDOW,
    )
    if on_start:
        on_start(process)

    # These tools never say a size, but what they write grows in the folder
    # (seen 2026-09-26: gallery-dl's file 6.5 -> 53.4 MB, streamlink's .ts,
    # N_m3u8DL-RE's pieces). Measured once a second, never guessed.
    # A live recording: what it wrote is kept on Stop (`LIVE_RECORDERS`).
    live = tool_id == "streamlink"
    stop_watching = threading.Event()
    if on_bytes:
        def watch() -> None:
            while not stop_watching.wait(1.0):
                grown = _grown(work, {}, (*recipe.ignore, "*.mark"))
                if grown:                   # nothing yet: "Working…" stays
                    on_bytes(grown, 0)
        threading.Thread(target=watch, daemon=True).start()

    assert process.stdout is not None
    no_login = preview = False
    lost: set[str] = set()
    for line in _lines(process.stdout):
        if not line.strip():
            continue
        # The Console page (2026-10-25): the tool's words, but not its
        # percentage lines -- N_m3u8DL-RE repaints them many times a second,
        # and the row already shows the progress.
        if on_line and not _PROGRESS_LINE.search(line):
            on_line(line)
        if on_progress:
            found_percent = _PERCENT.search(line)
            if found_percent:
                try:
                    on_progress(min(100, int(float(found_percent.group(1).replace(",", ".")))))
                except ValueError:
                    pass
        # A crash report is never the reason, and it is long: N_m3u8DL-RE
        # printed 64 lines when the network failed, the last 40 were all
        # stack frames, and the one line that said what happened (line 14)
        # was dropped before anyone read it (2026-09-23).
        if not line.strip().startswith(("at ", "--- End of")):
            tail.append(line)
            if len(tail) > 40:
                # The oldest line that does not look like an error goes: a
                # board of 100 pins printed a path each, the one "[error]"
                # line fell out, and the row's reason was a good pin's path
                # (round 10 of the hunt, 2026-11-22).
                drop = next((i for i, kept in enumerate(tail) if not _ERRORISH.search(kept)), 0)
                del tail[drop]
        # yutto's own words when it has no log-in ("未提供登录认证信息" -- "no
        # log-in information was provided"; with the file it says
        # "以非大会员身份登录", seen 2026-11-10). Said only when we GAVE it one:
        # "Forget them" at its start deletes the file, and it then gives 480p.
        if tool_id == "yutto" and request.cookie_file and _YUTTO_NO_LOGIN in line:
            no_login = True
        # "视频（…）是预览视频（疑似未登录或非大会员用户）": a VIP episode's first
        # minutes only, and the row said a plain "Done" (hunt of 2026-12-23).
        if tool_id == "yutto" and _YUTTO_PREVIEW in line:
            preview = True
        gap = recipe.lost.search(line) if recipe.lost else None
        if gap:
            lost.add(next(filter(None, gap.groups())))
        if recipe.live_sign and not live and recipe.live_sign in line:
            live = True
            try:
                (work / _LIVE_MARK).write_text("live", encoding="utf-8")
            except OSError:
                pass            # only the crash sweep reads it

    code = process.wait()
    stop_watching.set()
    holes = tr_n(len(lost), "{n} piece of the video did not come: a short part is missing.",
                 "{n} pieces of the video did not come: parts of it are missing.") if lost else ""
    # The tool's names, unless it is one whose name we chose from the title.
    own_names = tool_id in LIVE_RECORDERS

    if _stopped(request):
        # A live recording is the exception: Stop is how it ENDS ("no limit"
        # records until the disk is full). Round 1 of the hunt deleted it with
        # the work folder -- 2 hours of stream gone, the row said "stopped"
        # (round 2, 2026-10-18). What was recorded is kept, as before; FFmpeg
        # is not handed to Stop here, or the stopped job would end it at once.
        recorded = _finished(work, recipe, top_only=True)
        if not live and tool_id in _KEPT_ON_STOP and recorded:
            # A board stopped at 120 pins of 300 lost all 120 with the work
            # folder, the row saying only "Stopped" (round 15 of the hunt).
            # Decision 34: Stop removes only its own UNFINISHED pieces.
            try:
                kept, _ = _move_out([(p, p.name) for p in recorded], request, own_names)
            except RunnerError as failure:
                # A pin that could not be put in the folder: the work folder
                # is kept for the next start, and the move's own sentence is
                # said -- dropped here, the folder went with the unmoved pins
                # (round 16 of the hunt).
                failure.saved = getattr(failure, "saved", [])
                raise failure
            stopped = RunnerError("Stopped.")
            stopped.saved = kept            # "Saved before it stopped" on the row
            raise stopped
        if not live or not recorded:
            raise RunnerError("Stopped.")   # the pieces go with the work folder
        mp3_problem = ""
        if request.mode == "mp3":
            try:
                pairs = _sound_of(recorded, request, children.bind, on_step)
            except RunnerError as problem:
                pairs = [(p, p.name) for p in _finished(work, recipe, top_only=True)]
                # Said, as on yt-dlp's road (jobs._as_sound): a "Recorded" row
                # beside a .ts video, the reason dropped (round 33 of the hunt).
                mp3_problem = _sound_not_made(problem, request.named)
        else:
            if recipe.after is _repackage_to_mp4 or len(recorded) > 1:
                _say(on_step, tr("making the {format}", format="MP4"))     # as below (round 13)
            recorded, apart = _joined(recorded)
            holes = " ".join(filter(None, [holes, apart]))
            recorded = recipe.after(recorded) if recipe.after else recorded
            pairs = [(p, p.name) for p in recorded]
            if request.fmt:
                # Stop is pressed already: nothing could end a conversion of
                # hours. Copied, a recording takes seconds; else it stays.
                mp3_problem = tr("The recording was kept as an MP4: making a {format} takes long.",
                                 format=request.named)
                try:
                    if all(formats.only_copies(p, request.fmt) for p in recorded):
                        pairs = _films_of(recorded, dataclasses.replace(request, stop=None), children.bind, on_step)
                        mp3_problem = ""
                except (RunnerError, formats.FormatError) as problem:
                    pairs = [(p, p.name) for p in _finished(work, recipe, top_only=True)]
                    mp3_problem = _sound_not_made(problem, request.named)
        moved, _ = _move_out(pairs, request, own_names)
        # The stopped recording too (round 5 of the hunt): as the note below.
        stayed_ts = (recipe.after is _repackage_to_mp4 and request.mode != "mp3"
                     and _ts_alone(moved))
        return RunResult(moved, tail, note=" ".join(filter(None, [holes, tr(
            "The recording could not be turned into an MP4, so it was kept as a .ts file. It plays in VLC.")
            if stayed_ts else mp3_problem])))

    if code != 0:
        # A tool that failed is a failure, even when some files arrived (3
        # pictures of 8). Until 2026-10-18 any new file in the folder made it
        # "done" -- even another download's. Only complete files at the top
        # of the work folder are kept: N_m3u8DL-RE's pieces sit in a sub-
        # folder. They are said on the row, never claimed as the download.
        said = _short_error(tail)
        problem = explain.from_tool(RunnerError(said)) if said else \
            RunnerError(tr("{tool} stopped with code {code}", tool=tool_id, code=code))
        # The tool's own error comes first: a file that could not be moved
        # (open in a viewer) must not hide it. A normal N_m3u8DL-RE run keeps
        # nothing: what it merged before failing is the picture without its
        # sound -- "Saved before it failed" was a silent video (round 9).
        keepable = [] if recipe.live_sign and not live else _finished(work, recipe, top_only=True)
        try:
            moved, _ = _move_out([(p, p.name) for p in keepable], request, own_names)
        except RunnerError as failure:
            moved = getattr(failure, "saved", [])
            problem.keep_work = getattr(failure, "keep_work", False)
        problem.saved = moved
        raise problem

    # N_m3u8DL-RE merges into the top of the work folder and keeps its pieces
    # in a sub-folder: only the top counts, as on a failure -- an exit 0 with
    # no merge put dozens of pieces in the user's folder as "done" (round 35).
    written = _finished(work, recipe, top_only=tool_id == "n-m3u8dl-re")
    if recipe.reported:
        written = sorted(set(written) | set(recipe.reported(tail, work)))
    written = [p for p in written if p.stat().st_size]      # an empty file is no download (2026-12-23)

    if not written:
        reason = recipe.skipped(tail) if recipe.skipped else ""
        if reason:
            return RunResult([], tail, skip_reason=reason, skip_kind=recipe.skipped_kind)
        said = _short_error(tail)
        if said:
            raise explain.from_tool(RunnerError(said))      # its words (decision 38)
        raise RunnerError(tr("{tool} finished without downloading anything, "
                             "and gave no reason.", tool=tool_id))

    missing = recipe.partial(tail) if recipe.partial else ""
    if missing:
        # Not the whole post: a failure with its files kept and a Retry, as a
        # tool that says so with its exit code (above).
        problem = RunnerError(missing)
        try:
            problem.saved, _ = _move_out([(p, p.name) for p in written], request, own_names)
        except RunnerError as failure:
            problem.saved = getattr(failure, "saved", [])
            problem.keep_work = getattr(failure, "keep_work", False)
        raise problem

    if request.mode == "mp3" or request.fmt:
        # The sound only, straight from what the tool wrote: a .ts recording
        # is not repackaged to .mp4 first. The same for a video asked in
        # another format: it is made from the .ts itself.
        try:
            if request.mode == "mp3":
                pairs = _sound_of(written, request, on_start, on_step)
            else:
                if live and len(written) > 1:
                    written, apart = _joined(written)
                    holes = " ".join(filter(None, [holes, apart]))
                pairs = _films_of(written, request, on_start, on_step)
        except RunnerError as problem:
            # "The video is kept" must be true: the video sat in the work
            # folder and went with it (round 3, 2026-10-18). Not after a
            # Stop -- except a recording, which Stop never throws away.
            if _stopped(request) and not live:
                raise
            try:
                kept, _ = _move_out([(p, p.name) for p in _finished(
                    work, recipe, top_only=tool_id == "n-m3u8dl-re")], request, own_names)
            except RunnerError as failure:
                kept = getattr(failure, "saved", [])
                problem.keep_work = getattr(failure, "keep_work", False)
            if _stopped(request):
                return RunResult(kept, tail, note=_sound_not_made(problem, request.named))
            problem.saved = kept
            raise
    else:
        if live and len(written) > 1:
            _say(on_step, tr("making the {format}", format="MP4"))
            written, apart = _joined(written)
            holes = " ".join(filter(None, [holes, apart]))
        if recipe.after:
            # Up to 30 minutes for a long recording: the row said nothing and
            # kept its last speed (round 13 of the hunt; decision 33).
            if recipe.after is _repackage_to_mp4:
                _say(on_step, tr("making the {format}", format="MP4"))
            written = recipe.after(written)
        # A recording's name is the one we built ("Save as" or the title).
        pairs = [(p, p.name) for p in written]
    # A recording that ended by itself and is being repackaged when Stop
    # comes is kept, like one ended by Stop (round 4, 2026-10-18).
    if not live:
        _check_stop(request)
    moved, already = _move_out(pairs, request, own_names)
    if not moved:
        return RunResult([], tail, skip_kind="here", skip_reason=tr(
            "“{name}” is already in this folder.", name=already[0]))
    note = (tr("yutto said it had no Bilibili log-in, so this video is {size}p at most.",
               size=TOP_WITHOUT_LOGIN["yutto"]) if no_login else "")
    if preview:
        note = f"{tr('Bilibili gave only a preview of this video.')} {note}".strip()
    if already:
        # Some of the post was already there: said, not dropped -- the row
        # showed 5 files of 8 as a plain success (silent-failure hunt, 2026-11-22).
        kept = tr_n(len(already), "{n} file was already in this folder and not downloaded again (“{name}”).",
                    "{n} files were already in this folder and not downloaded again (“{name}”, …).",
                    name=already[0])
        note = f"{note} {kept}".strip()
    if recipe.after is _repackage_to_mp4 and not request.fmt and _ts_alone(moved):
        # The MP4 could not be made (FFmpeg missing or failed): the .ts was
        # kept with no word (round 4 of the hunt, 2026-11-22).
        note = " ".join(filter(None, [note, tr(
            "The recording could not be turned into an MP4, so it was kept as a .ts file. It plays in VLC.")]))
    return RunResult(moved, tail, note=" ".join(filter(None, [holes, note])))


# Python's last line of a crash report: "name.of.SomeError: the reason" (or
# the name alone). Seen 2026-11-16: "yaml.parser.ParserError: while parsing
# a flow mapping" (XHS-Downloader 2.8, a PyInstaller program).
_PY_EXCEPTION = re.compile(r"^[A-Za-z_][\w.]*(Error|Exception|Exit|Interrupt)(:|$)")


# The words `_short_error` takes a line's reason from: such lines are kept in a
# long run's tail before any other (round 10 of the hunt).
_ERRORISH = re.compile(r"error|exception|traceback|失败|错误", re.IGNORECASE)


def _short_error(tail: list[str]) -> str:
    """The line worth showing, washed of anything that could be a cookie.

    This returns raw output from somebody else's program straight onto the
    screen. Decision 34 wants those words; hard rule 1 forbids one kind of
    word inside them. `redact` is what lets both be true (added 2026-09-22).
    """
    # N_m3u8DL-RE's repainted progress, glued to its messages, and its last
    # line, a bare "ERROR: Failed": the reason is the one above it (2026-12-22).
    tail = [re.sub(r"(?:Vid|Aud|Sub) .*\d+/\d+ .*$", "", l) for l in tail
            if not re.search(r"\bERROR ?: Failed\s*$", l)] or tail
    # Lines that are never the reason, seen in step 5b (2026-09-23):
    #   "at ...InvokeAsync>d__0.MoveNext() + 0x1aa"  -- N_m3u8DL-RE's crash
    #       report; its real reason ("... 404 (Not Found)") comes before.
    #   "共处理 1 个作品，成功 0 个，失败 1 个..."    -- XHS-Downloader's summary;
    #       it contains 失败 (failed) but the reason is the line above it.
    useful = [l.strip() for l in tail
              if l.strip() and not l.strip().startswith(("at ", "--- End of", "共处理"))]
    # A Python crash report: its reason is the exception's own line, not a
    # quoted fragment under it. XHS-Downloader 2.8 on Xiaohongshu, 2026-11-16:
    # the row showed `... :null,"error":null},"translate":...` -- a piece of
    # the page that held the word "error" -- instead of
    # "yaml.parser.ParserError: while parsing a flow mapping".
    if any(l.startswith("Traceback (most recent call last)") for l in useful):
        raised = [l for l in useful if _PY_EXCEPTION.match(l)]
        if raised:
            return cookies.redact(raised[-1])[:200]
    # gallery-dl's reason comes before "Failed to download x.mp4" (explain.py).
    for line in useful:
        if "cannot import yt-dlp" in line.lower():
            return cookies.redact(line)[:200]
    # Washed THEN cut: cut first, a token across character 200 kept up to 23
    # of its characters, too short for redact to see (hunt, 2026-11-18).
    for clean in reversed(useful):
        if any(word in clean.lower()
               for word in ("error", "exception", "失败", "错误", "traceback")):
            return cookies.redact(clean.lstrip("-> "))[:200]
    return cookies.redact(useful[-1])[:200] if useful else ""
