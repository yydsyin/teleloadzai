"""The Tool Manager: know, install, update and remove the download tools.

Nothing else in the app may guess whether a tool is present (CLAUDE.md,
hard rule 3) -- everything asks this module.

Version questions to GitHub are cached for 24 hours (decision 18), because
GitHub only answers 60 questions per hour from one computer.

Three kinds of tool:

* ``exe`` -- one program file, taken straight from a GitHub release.
* ``zip`` -- a release archive; either a few files we pull out, or a whole
  folder with its helper files kept together.
* ``pip`` -- a Python package, installed inside our own folder (decision 27)
  by Teleloadzai's own Python, in bin\\python (decision 26, changed
  2026-12-14: never the user's Python).
"""

from __future__ import annotations

import contextlib
import errno
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Iterable

from . import children
from .config import APP_NAME
from .paths import BIN_DIR, DATA_DIR, ensure_dirs
from .texts import N, tr, tr_n

CACHE_FILE = DATA_DIR / "tools.json"
_cache_lock = threading.RLock()
# bin/pylibs: a pip install and the clean-up of unused packages must not
# overlap (hunt, 2026-11-15). The lock covers only the counter and the
# clean-up's quick file work, never pip's minutes (a lock around something
# slow is what the grids' pass 2 forbids).
_pylibs_lock = threading.Lock()
_pip_running = 0
# One pip at a time in bin/pylibs: gallery-dl and yutto installed together
# both replaced the packages they share (round 28). This lock only makes a
# second INSTALL wait, said on its row -- no reader ever waits on it.
_pip_lock = threading.Lock()
# Decision 18, changed by the user 2026-10-21: every 6 hours, not 24. A site
# that breaks gets its fix in yt-dlp within hours, and the app knew of it a
# day later. 8 tools x 4 checks = 32 requests a day; GitHub allows 60 an hour.
CACHE_HOURS = 6
PYTHON_LIBS = "pylibs"                # where pip packages land, inside bin/
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_USER_AGENT = "Teleloadzai tool manager"

# (what is happening, 0-100), and during a download a third one: (bytes
# here, bytes in all -- 0 when the site does not say). No third one = a step
# with no measure: the setup page then shows no percentage (2026-12-16).
ProgressFn = Callable[..., None]


# --------------------------------------------------------------------------
# what we know about each tool
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class ToolSpec:
    id: str
    name: str
    repo: str                       # GitHub "owner/name", for versions
    kind: str                       # "exe" | "zip" | "pip"
    what_for: str = ""              # shown in the Tools page
    essential: bool = False         # base tools, always installed
    # exe / zip
    exe_name: str = ""              # the program we run afterwards
    exe_also: tuple[str, ...] = ()  # the names it had in its other versions
    asset_keywords: tuple[str, ...] = ()     # all must appear in the file name
    asset_exclude: tuple[str, ...] = ()      # none may appear
    extract_only: tuple[str, ...] = ()       # pull out just these, flattened
    # The release (GitHub's own tag) we saw working: installed when nothing is
    # here yet and the newest one cannot be installed (2026-12-28).
    tested: str = ""
    # pip
    pip_name: str = ""
    module: str = ""                # run with: python -m <module>
    needs_python: bool = False
    # The oldest Python it installs on (its own "Requires-Python"), said on
    # the Programs row and checked before pip runs: () = any.
    python_min: tuple[int, ...] = ()
    version_args: tuple[str, ...] = ("--version",)
    # Shown to the user BEFORE he installs, never discovered afterwards.
    requires: tuple[str, ...] = ()
    # A second release channel the user may choose (Settings -> Tools):
    # yt-dlp's preview builds get fixes for broken sites days earlier.
    preview_repo: str = ""
    # Shown on the About page (2026-11-21): the program's licence and where
    # to read it. Each read that day from GitHub's own record of the
    # project (`/repos/<repo>/license`), FFmpeg's from the program itself
    # (`ffmpeg -L`). A fact about somebody else's project: re-read on a
    # change of repository (docs/BELIEFS.md).
    licence: str = ""
    licence_url: str = ""
    # The report icon on a failed row (the user's model A, 2026-12-08): where
    # its authors take reports (not always `repo`, where we download it --
    # Streamlink's builds live apart), and what their own form asks, read
    # that day from each project's .github/ISSUE_TEMPLATE. "" = no icon.
    issues_repo: str = ""
    report_ask: str = ""
    # The Console can run it alone (commands.RUNNABLE), so "works there?
    # then it is Teleloadzai's problem" can be checked.
    report_alone: bool = False
    # The form's language when it is not English, said in the first sentence
    # (decision 44: at most 3 short sentences in a hover box).
    report_form_lang: str = ""
    # The program's own page, for About's "Project" column (model A,
    # 2026-12-08): its GitHub project unless it lives elsewhere (FFmpeg).
    homepage: str = ""


SPECS: tuple[ToolSpec, ...] = (
    ToolSpec("yt-dlp", "yt-dlp", "yt-dlp/yt-dlp", "exe",
             what_for=N("Downloads from almost every site."), essential=True,
             exe_name="yt-dlp.exe", asset_keywords=("yt-dlp.exe",), tested="2026.12.12",
             requires=("FFmpeg",),       # for MP3, and to join video with sound
             # Read 2026-10-21: its latest release holds a plain yt-dlp.exe.
             preview_repo="yt-dlp/yt-dlp-nightly-builds",
             licence="Unlicense", licence_url="https://github.com/yt-dlp/yt-dlp/blob/master/LICENSE",
             report_alone=True,
             report_ask=N("First update yt-dlp, then try the link with yt-dlp -v in the Console.")),

    ToolSpec("ffmpeg", "FFmpeg", "GyanD/codexffmpeg", "zip",
             what_for=N("Makes the format you choose, and joins picture and sound."), essential=True,
             exe_name="ffmpeg.exe", asset_keywords=("essentials_build.zip",),
             # "full": twice the size, and the only zip there while a release
             # is still being filled -- never taken for a renamed one.
             asset_exclude=("shared", "full"), extract_only=("ffmpeg.exe", "ffprobe.exe"), tested="9.1",
             # The build's repository has no licence file (GitHub: 404); the
             # program says "GNU General Public License ... version 3 of the
             # License, or (at your option) any later version" (9.0.2).
             licence="GPL-3.0 or later", licence_url="https://ffmpeg.org/legal.html", homepage="https://ffmpeg.org"),

    ToolSpec("n-m3u8dl-re", "N_m3u8DL-RE", "nilaoda/N_m3u8DL-RE", "zip",
             what_for=N("Stream links (.m3u8, .mpd)."),
             exe_name="N_m3u8DL-RE.exe", asset_keywords=("win-x64",),
             extract_only=("N_m3u8DL-RE.exe",), tested="v0.6.0-beta",
             licence="MIT", licence_url="https://github.com/nilaoda/N_m3u8DL-RE/blob/main/LICENSE",
             report_alone=True,
             report_ask=N("First try the link with N_m3u8DL-RE --log-level DEBUG in the Console.")),

    # No command line at all: `--help` opens a language menu (checked 2026-09-21).
    # version_args empty = never start it just to read a version.
    ToolSpec("tiktokdownloader", "TikTokDownloader", "JoeanAmier/TikTokDownloader", "zip",
             # "without the watermark" until 2026-09-25: on the same TikTok
             # video neither this tool nor yt-dlp had one (decision 38).
             what_for=N("TikTok and Douyin."),
             # "X64": the release has an ARM64 twin, listed first -- with
             # "Windows" alone, Update fetched the ARM64 build (found by the
             # silent-failure hunt, 2026-10-18; both names read from the 5.8
             # release the same day).
             # `main.exe` until 5.7 (its zips read 2026-12-28).
             exe_name="DouK-Downloader.exe", exe_also=("main.exe",), asset_keywords=("Windows", "X64"), tested="5.8",
             version_args=(),
             licence="GPL-3.0", licence_url="https://github.com/JoeanAmier/TikTokDownloader/blob/master/license",
             report_ask=N("Paste this row's report, and say what you expected."), report_form_lang=N("Chinese")),

    # The same author's Kuaishou tool, driven the same way (by its server).
    # Its program was `main.exe` until 1.6 and is `KS-Downloader.exe` since 1.7
    # (2026-12-28: every update and every new install was refused that day);
    # the release has an ARM64 twin, hence "x64". Never started for a version:
    # without `api` it opens its own menu.
    ToolSpec("ks-downloader", "KS-Downloader", "JoeanAmier/KS-Downloader", "zip",
             what_for=N("Kuaishou."),
             exe_name="KS-Downloader.exe", exe_also=("main.exe",), asset_keywords=("Windows", "X64"), tested="1.7",
             version_args=(),
             licence="GPL-3.0", licence_url="https://github.com/JoeanAmier/KS-Downloader/blob/master/LICENSE",
             report_ask=N("Paste this row's report, and say what you expected."), report_form_lang=N("Chinese")),

    # Ships two programs; the plain one is the command-line one. Without
    # exe_name we picked XHS-Downloader-GUI.exe, the graphical one.
    ToolSpec("xhs-downloader", "XHS-Downloader", "JoeanAmier/XHS-Downloader", "zip",
             what_for=N("Xiaohongshu, video and photos."),
             # "X64" for the same reason as TikTokDownloader (2.8 release).
             exe_name="XHS-Downloader.exe", asset_keywords=("Windows", "X64"), tested="2.9",
             licence="GPL-3.0", licence_url="https://github.com/JoeanAmier/XHS-Downloader/blob/master/LICENSE",
             report_ask=N("Paste this row's report, and say what you expected."), report_form_lang=N("Chinese")),

    ToolSpec("streamlink", "Streamlink", "streamlink/windows-builds", "zip",
             what_for=N("Records live streams."),
             exe_name="streamlink.exe", asset_keywords=(".zip",), tested="8.6.3-1",
             # The program's own licence; its Windows builds' repository has
             # the same one (both BSD-2-Clause, read 2026-11-21).
             licence="BSD-2-Clause", licence_url="https://github.com/streamlink/streamlink/blob/master/LICENSE",
             issues_repo="streamlink/streamlink", report_alone=True,
             report_ask=N("First try the link with streamlink --loglevel debug in the Console.")),

    ToolSpec("gallery-dl", "gallery-dl", "mikf/gallery-dl", "pip",
             what_for=N("Instagram and Pinterest photos and videos."),
             pip_name="gallery-dl", module="gallery_dl", needs_python=True,
             licence="GPL-2.0", licence_url="https://github.com/mikf/gallery-dl/blob/master/LICENSE",
             report_alone=True,
             report_ask=N("First try the link with gallery-dl -v in the Console.")),

    # The second Bilibili tool, the user's choice 2026-11-09: with a log-in
    # it saved the whole 1080p video where yt-dlp's "Best" got a file
    # Bilibili's main server cuts. Needs Python 3.11 or newer (its own
    # "Requires-Python", read from 2.3.1).
    ToolSpec("yutto", "yutto", "yutto-dev/yutto", "pip",
             what_for=N("Bilibili: 1080p with your log-in, 480p without."),
             pip_name="yutto", module="yutto", needs_python=True,
             python_min=(3, 11),
             licence="GPL-3.0", licence_url="https://github.com/yutto-dev/yutto/blob/main/LICENSE",
             report_alone=True,
             report_ask=N("First check your internet, then try the link with yutto --debug in the Console."), report_form_lang=N("Chinese")),

)

BY_ID: dict[str, ToolSpec] = {s.id: s for s in SPECS}

# The tools whose PREVIEW channel the user chose. Set by the server from the
# settings at start and when the setting changes.
PREVIEW: set[str] = set()


def set_preview(tool_id: str, on: bool) -> None:
    (PREVIEW.add if on else PREVIEW.discard)(tool_id)


def channel(tool_id: str) -> str:
    """"preview" or "stable" -- the channel this tool is fetched from."""
    tool = BY_ID.get(tool_id)
    return "preview" if tool and tool.preview_repo and tool_id in PREVIEW else "stable"


def _release_key(tool: ToolSpec) -> str:
    """Where a channel's release is remembered in the cache: the preview has
    an entry of its own, so switching back finds the stable answer intact."""
    return tool.id + "@preview" if channel(tool.id) == "preview" else tool.id


def spec(tool_id: str) -> ToolSpec | None:
    return BY_ID.get(tool_id)


# --------------------------------------------------------------------------
# is it here, and which version
# --------------------------------------------------------------------------

def libs_dir() -> Path:
    return BIN_DIR / PYTHON_LIBS


# --------------------------------------------------------------------------
# Teleloadzai's own Python (the user, 2026-12-14)
# --------------------------------------------------------------------------
# gallery-dl and yutto are Python programs. Until 2026-12-14 they ran on the
# user's own Python, and a PC without one got a "Python is needed" box and
# winget (decisions 26, 29). Now the app installs its own: python.org's
# "embeddable package", which lives only in bin\python -- not on the PATH,
# not in Windows' list of programs, seen by no other program. Tested
# 2026-12-14: gallery-dl and yutto installed by it into bin\pylibs, and each
# downloaded a real file (ffprobe: picture and sound).
# The NEWEST one at the moment it is installed (the user, 2026-12-15), from
# python.org's own list, which its install manager reads: address and
# fingerprint (sha256) of every Windows version. Never replaced afterwards.
# One branch only: yutto's compiled parts are built per branch, and a new
# branch is tested first. 3.14 has ready-made Windows files until October
# 2027; 3.13's ended with 3.13.17, while its fixes went on (2026-12-15).
PYTHON_BRANCH = "3.14"
PYTHON_LIST = "https://www.python.org/ftp/python/index-windows.json"
# The one we tested (docs/BELIEFS.md), taken when the list cannot be read.
PYTHON_TESTED = ("3.14.11",
                 "https://www.python.org/ftp/python/3.14.11/python-3.14.11-embeddable-amd64.zip",
                 "516a66eb4ac3e0ae7d3ec16ae637f7857b4e7e50bfd7655a66a3c483cfbc8c47")
# The package comes without pip. Its wheel is unpacked into it: pip refused
# to install itself from its own wheel there (seen 2026-12-14).
PIP_URL = ("https://files.pythonhosted.org/packages/81/58/"
           "267b69da183283de67d6f1567dca30b7725f556a5a96451a096e426097e4/pip-26.3.1-py3-none-any.whl")
PIP_SHA256 = "5a08f47025d7d2502ca1434017098ba9ad26ab253cbfde8065aa4accc0d22afb"
PIP_SIZE = 1951159
# Its own settings file (python314._pth), after its first line (its library,
# python314.zip). This Python reads no PYTHONPATH (proven 2026-12-14: a
# folder given that way was not on its path), so bin\pylibs is named here.
# `import site` makes it read Lib\site-packages, where pip lives.
_PTH_LINES = (".", "Lib\\site-packages", "..\\pylibs", "", "import site")
PYTHON_LICENCE = "PSF-2.0"
PYTHON_LICENCE_URL = "https://docs.python.org/3/license.html"

# One install of it at a time: gallery-dl and yutto installed together would
# both unpack it into the same folder.
_python_lock = threading.Lock()


def python_dir() -> Path:
    return BIN_DIR / "python"


def find_python() -> str | None:
    """Teleloadzai's own Python, or None when it is not installed yet. The
    user's Python is never used: the packages in bin\\pylibs are built for
    this one (a package with compiled parts, like yutto's pydantic_core, runs
    only on the Python version it was built for)."""
    program = python_dir() / "python.exe"
    return str(program) if program.is_file() else None


def python_state() -> dict:
    """For the page: is our Python here, which version, its licence (About)."""
    here = bool(find_python())
    version = ""
    if here:
        try:                # python.org's own note inside the package
            note = json.loads((python_dir() / "__install__.json").read_text(encoding="utf-8"))
            version = str(note.get("sort-version") or "")
        except (OSError, ValueError, AttributeError):
            pass            # the page says "version not known"
    return {"found": here, "version": version,
            "licence": PYTHON_LICENCE, "licence_url": PYTHON_LICENCE_URL}


def python_environment() -> dict:
    """The environment every run of our Python gets. Without
    PYTHONNOUSERSITE it also read the user's own packages folder
    (%APPDATA%\\Python\\Python3xx\\site-packages, seen 2026-12-14): a package
    there could stand in for one missing from bin\\pylibs. UTF-8, or pip's and
    the programs' words came in the PC's code page (gbk here, seen)."""
    env = dict(os.environ)
    env.update(PYTHONNOUSERSITE="1", PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    return env


def _check_fingerprint(path: Path, expected: str, name: str) -> None:
    digest = hashlib.sha256()
    with path.open("rb") as data:
        for chunk in iter(lambda: data.read(1 << 20), b""):
            digest.update(chunk)
    if digest.hexdigest() != expected:
        raise InstallError(tr("the downloaded {file} is not the expected file (its fingerprint "
                              "differs), so it was not used. Try again.", file=name))


def _newest_python(on_progress: ProgressFn | None) -> tuple[str, str, str]:
    """(version, address, sha256) of the newest PYTHON_BRANCH on python.org.

    The list is data from outside: only an address on python.org of exactly
    this shape and a real sha256 are used. Anything else, or no answer: the
    version we tested, said on the row."""
    if on_progress:
        on_progress(tr("asking python.org for the newest Python"), 0)
    try:
        request = urllib.request.Request(PYTHON_LIST, headers={"User-Agent": _USER_AGENT})
        with urllib.request.urlopen(request, timeout=20) as response:
            versions = json.loads(response.read(5_000_000))["versions"]
        # The highest one, wherever it stands in the list (2026-12-15: the
        # list held one entry per branch; its order is not promised).
        found = []
        for entry in versions:
            if entry.get("id") != f"pythonembed-{PYTHON_BRANCH}-64":
                continue
            url, sha = str(entry["url"]), str(entry["hash"]["sha256"]).lower()
            shape = re.fullmatch(
                r"https://www\.python\.org/ftp/python/(" + re.escape(PYTHON_BRANCH) + r"\.\d+)/"
                r"python-\1-embeddable-amd64\.zip", url)
            if shape and re.fullmatch(r"[0-9a-f]{64}", sha):
                found.append((shape.group(1), url, sha))
        newest = max(found, key=lambda one: _numbers(one[0]))
        if _numbers(newest[0]) < _numbers(PYTHON_TESTED[0]):
            raise ValueError        # older than the tested one
        return newest
    except Exception:       # no internet, another shape, an entry gone
        if on_progress:
            on_progress(tr("python.org gave no usable answer: taking Python {version}",
                           version=PYTHON_TESTED[0]), 0)
        return PYTHON_TESTED


def install_python(on_progress: ProgressFn | None = None) -> None:
    """Our own Python into bin\\python, when it is not there. Made complete
    beside it first (bin\\python.new), tested, then put in place: a half-made
    Python is never used."""
    if not _python_lock.acquire(blocking=False):
        if on_progress:
            on_progress(tr("waiting for Python's install to finish"), 5)
        _python_lock.acquire()
    try:
        if not find_python():
            _install_python_now(on_progress)
    finally:
        _python_lock.release()


def _install_python_now(on_progress: ProgressFn | None) -> None:
    BIN_DIR.mkdir(parents=True, exist_ok=True)
    folder, fresh = python_dir(), BIN_DIR / "python.new"
    archive, wheel = BIN_DIR / "python.zip.part", BIN_DIR / "pip.whl.part"
    try:
        shutil.rmtree(fresh, ignore_errors=True)
        version, url, sha256 = _newest_python(on_progress)
        _download(url, archive, on_progress, tr("downloading Python {version} for {app}", version=version))
        _check_fingerprint(archive, sha256, "Python")
        _download(PIP_URL, wheel, on_progress, tr("downloading pip for Python"), PIP_SIZE)
        _check_fingerprint(wheel, PIP_SHA256, "pip")
        if on_progress:
            on_progress(tr("unpacking Python"), 50)
        with zipfile.ZipFile(archive) as zipped:
            zipped.extractall(fresh)
        with zipfile.ZipFile(wheel) as zipped:
            zipped.extractall(fresh / "Lib" / "site-packages")
        settings = next(fresh.glob("python*._pth"), None)
        if settings is None:
            raise InstallError(tr("Python's settings file is not in the downloaded package. "
                                  "Nothing was installed."))
        settings.write_text("\n".join((f"{settings.stem}.zip", *_PTH_LINES)) + "\n", encoding="utf-8")
        # Asked before it is put in place: it runs, and pip answers.
        try:
            test = subprocess.run([str(fresh / "python.exe"), "-m", "pip", "--version"],
                                  capture_output=True, text=True, encoding="utf-8", errors="replace",
                                  stdin=subprocess.DEVNULL, timeout=120,
                                  env=python_environment(), creationflags=_NO_WINDOW)
            said = (test.stderr or test.stdout or "").strip().splitlines()
            failed = test.returncode != 0
        except (OSError, subprocess.SubprocessError) as problem:
            said, failed = [f"{type(problem).__name__}: {problem}"], True
        if failed:
            raise InstallError(tr("Python was unpacked but does not run ({why}). Nothing was "
                                  "installed.", why=(said or [tr("no reason given")])[-1][:200]))
        # A folder with no python.exe in it (removed by hand, half deleted):
        # not a Python, so replaced.
        if folder.exists():
            shutil.rmtree(folder, ignore_errors=True)
        for attempt in range(10):
            try:
                fresh.rename(folder)
                break
            except OSError as problem:
                # An antivirus still reading the new files holds them a moment.
                if attempt == 9:
                    raise InstallError(tr("the new Python could not be put in place ({why}). "
                                          "Try again in a moment.",
                                          why=getattr(problem, "strerror", None) or problem)) from problem
                time.sleep(1)
    except zipfile.BadZipFile as problem:
        raise InstallError(tr("the downloaded Python file is damaged. Try again.")) from problem
    except OSError as problem:
        if problem.errno != errno.ENOSPC and getattr(problem, "winerror", None) not in (39, 112):
            raise
        raise InstallError(tr("there is not enough space on the disk to unpack Python. "
                              "Free some space and try again.")) from problem
    finally:
        for leftover in (archive, wheel):
            try:
                leftover.unlink(missing_ok=True)
            except OSError:
                pass
        shutil.rmtree(fresh, ignore_errors=True)
    if on_progress:
        on_progress(tr("Python is ready"), 100)


def installed_path(tool_id: str) -> Path | None:
    """Where the tool is, or None. Our own folder first, then the PATH."""
    tool = spec(tool_id)
    if tool is None:
        return None

    if tool.kind == "pip":
        marker = libs_dir() / tool.module
        if marker.is_dir() or (libs_dir() / f"{tool.module}.py").is_file():
            return libs_dir()
        return None

    if tool.exe_name:
        direct = BIN_DIR / tool.exe_name
        if direct.is_file():
            return direct
        inside = BIN_DIR / tool.id
        if inside.is_dir():
            found = _program_in_folder(tool, inside)
            if found:
                return found

    # A whole-folder tool and no name given: guess, but never blindly.
    # "Biggest .exe" alone chose XHS-Downloader-GUI.exe over the command-line
    # one (2026-09-21), so the graphical and helper programs are pushed last.
    # Only with NO name given: with one, a missing file (an antivirus took
    # streamlink.exe) made this pick ffmpeg.exe from the same folder -- the
    # row said "installed" and ran another program (round 23 of the hunt).
    inside = BIN_DIR / tool.id
    if inside.is_dir() and not tool.exe_name:
        exes = [p for p in inside.rglob("*.exe")
                if not any(word in p.stem.lower()
                           for word in ("gui", "setup", "install", "uninstall", "update"))]
        if exes:
            wanted = tool.id.replace("-", "").lower()
            exes.sort(key=lambda p: (p.stem.replace("-", "").lower() != wanted,
                                     -p.stat().st_size))
            return exes[0]

    # Never by `exe_also`: "main.exe" is any program's name, and one on the
    # PATH was shown as KS-Downloader, installed (audit of 2026-12-22).
    system = shutil.which(tool.exe_name or tool.id)
    return Path(system) if system else None


# --------------------------------------------------------------------------
# a program whose file got a new name (the user, 2026-12-28)
# --------------------------------------------------------------------------
# KS-Downloader 1.7 came with `KS-Downloader.exe` where 1.6 had `main.exe`:
# the update was refused, and a new user could not install it at all. The same
# author had done it to TikTokDownloader (5.7 -> 5.8). The name is a fact about
# somebody else's program, true for one version: looked for, not required.

# Written in the program's folder at the install when it was found under a name
# we do not know: read afterwards instead of guessing again -- a guess on an
# installed folder once ran ffmpeg.exe for a missing streamlink.exe (round 23).
_PROGRAM_NOTE = "teleloadzai-program.txt"
_NOT_THE_PROGRAM = ("gui", "setup", "install", "uninstall", "update")
# Other programs' own files, seen inside the zips we unpack (Streamlink, FFmpeg).
_COMPANIONS = {"python", "pythonw", "ffmpeg", "ffprobe", "ffplay"}


def _plain(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def choose_program(tool: ToolSpec, files: Iterable[str]) -> tuple[str, bool] | None:
    """Which of a zip's files is the program: (its path in the zip, whether
    its name is one we know). None = not there, or several could be it: never
    a guess between two."""
    exes = sorted((f for f in files if f.lower().endswith(".exe")), key=lambda f: f.count("/"))
    stem = {f: f.rsplit("/", 1)[-1][:-4] for f in exes}
    for name in (tool.exe_name, *tool.exe_also):
        for f in exes:
            if name and stem[f].lower() == name[:-4].lower():
                return f, True
    own = [f for f in exes if _plain(stem[f]) in (_plain(tool.id), _plain(tool.name))]
    if len(own) == 1:
        return own[0], False
    others = [f for f in exes if stem[f].lower() not in _COMPANIONS
              and not any(word in stem[f].lower() for word in _NOT_THE_PROGRAM)]
    return (others[0], False) if len(others) == 1 else None


def _program_in_folder(tool: ToolSpec, folder: Path) -> Path | None:
    """The program in its own folder: the name noted at the install, else a
    name we know."""
    try:
        noted = folder / (folder / _PROGRAM_NOTE).read_text(encoding="utf-8").strip()
        if noted.is_file() and noted.suffix.lower() == ".exe" and folder.resolve() in noted.resolve().parents:
            return noted
    except (OSError, ValueError):
        pass                    # no note: the usual case
    names = [name for name in (tool.exe_name, *tool.exe_also) if name]
    for name in names:          # at the top of the folder: no walk through its files
        if (folder / name).is_file():
            return folder / name
    for name in names:
        for found in folder.rglob(name):
            return found
    return None


def _file_stamp(path: Path) -> str:
    """Changes when the file changes, so a cached version can be trusted."""
    try:
        info = path.stat()
        return f"{info.st_size}-{int(info.st_mtime)}"
    except OSError:
        return ""


def installed_version(tool_id: str) -> str:
    """The version of the installed tool, asked once and remembered.

    Starting a program only to read its version is slow (yt-dlp alone needs
    more than a second), and the Tools page asks for all of them at once.
    So the answer is kept until the file itself changes.
    """
    tool = spec(tool_id)
    path = installed_path(tool_id)
    if tool is None or path is None:
        return ""

    stamp = _file_stamp(path if tool.kind != "pip" else libs_dir())
    cache = _load_cache()
    remembered = cache.get(tool_id, {}).get("installed", {})
    # An empty answer kept by an older version of this code is asked again.
    nothing_to_ask = tool.kind != "pip" and not tool.version_args
    if stamp and remembered.get("stamp") == stamp and (remembered.get("version") or nothing_to_ask):
        return remembered.get("version", "")

    version = _pip_version(tool) if tool.kind == "pip" else _ask_program(tool, path)

    # Only a real answer is kept. A version read that timed out was kept as
    # "no version" until the file changed: streamlink 8.6.2 answered in 3.6 s
    # when asked by hand, and the Tools page showed no version, so Update was
    # never offered (data/tools.json, 2026-10-18). A tool that has no version
    # to read (`version_args=()`) is never asked anyway.
    if version or nothing_to_ask:
        _change_cache(lambda cache: cache.setdefault(tool_id, {}).__setitem__(
            "installed", {"stamp": stamp, "version": version}))
    return version


def _ask_program(tool: ToolSpec, path: Path) -> str:
    """Ask a program its version, without ever letting it take over.

    Some tools have no command line: TikTokDownloader answers `--version` by
    opening its language menu, and we stored its banner ">>>>>>>>>>" as a
    version (2026-09-21). Two guards: `version_args=()` means never run it,
    and stdin is closed so a program waiting for a human cannot hold us.
    """
    if not tool.version_args:
        return ""
    try:
        finished = subprocess.run(
            [str(path), *tool.version_args],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            stdin=subprocess.DEVNULL,
            env=children.ytdlp_environment() if tool.id == "yt-dlp" else None,
            timeout=15, creationflags=_NO_WINDOW,
        )
        text = finished.stdout or finished.stderr or ""
    except subprocess.TimeoutExpired as late:
        # XHS-Downloader prints "XHS-Downloader V2.8 Stable" at once and then
        # never exits (seen 2026-10-18): what it said before the time limit
        # is its answer. Until then it was kept as "no version".
        text = late.stdout or late.stderr or ""
        if isinstance(text, bytes):
            text = text.decode("utf-8", "replace")
    except Exception:
        return ""

    text = text.strip()
    if not text:
        return ""
    first = text.splitlines()[0].strip()[:60]
    # A version has a digit in it. A menu, a banner or a box drawing does not.
    return first if any(c.isdigit() for c in first) else ""


def _pip_version(tool: ToolSpec) -> str:
    python = find_python()
    if not python:
        return ""
    environment = python_environment()
    try:
        finished = subprocess.run(
            [python, "-c",
             f"from importlib.metadata import version; print(version('{tool.pip_name}'))"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=25, env=environment, creationflags=_NO_WINDOW,
        )
    except Exception:
        return ""
    return (finished.stdout or "").strip()[:40]


# --------------------------------------------------------------------------
# the 24 hour cache
# --------------------------------------------------------------------------

def _load_cache(strict: bool = False) -> dict | None:
    # Under the save's lock: on Windows a read and a replace of the same file
    # refuse each other -- 16 of 3,000 saves refused while another thread
    # read, 0 with one lock (2026-11-01); a refused save left
    # `tools.json.<n>.tmp`, and a refused read gave {}.
    # The lock is this process's only: the quality check, another process,
    # saves this file too. A read it refused gave {}, and the next change
    # wrote {} + one entry over every record (round 16 of the hunt). Tried
    # again -- a change for a second, a plain read for 0.15 s (a second each
    # made the Programs list wait 8 s, round 17); a change still refused
    # gets None and writes nothing (`_change_cache` says it).
    tries = 20 if strict else 3
    with _cache_lock:
        for attempt in range(tries):
            try:
                return json.loads(CACHE_FILE.read_text(encoding="utf-8"))
            except PermissionError:
                if attempt < tries - 1:
                    time.sleep(0.05)
                    continue
                return None if strict else {}
            except ValueError as problem:
                return _set_aside(problem)
            except Exception:
                return {}
        return {}


def _set_aside(problem: Exception) -> dict:
    """A damaged tools.json: moved aside and said, then read as empty."""
    # Damaged: set aside and said, as the other data files. Read as {}
    # it was written over by the next change, and the release records
    # of TikTokDownloader and KS-Downloader vanished with no word
    # (silent-failure hunt, 2026-11-22).
    aside = CACHE_FILE.with_name(f"tools.bad-{time.strftime('%Y%m%d-%H%M%S')}.json")
    try:
        os.replace(CACHE_FILE, aside)
        text = tr("data/{file} could not be read ({why}); set aside as {aside}. "
                  "Program versions are asked again.", file=CACHE_FILE.name, why=problem, aside=aside.name)
    except OSError:
        text = tr("data/{file} could not be read ({why}); left as it is. "
                  "Program versions are asked again.", file=CACHE_FILE.name, why=problem)
    from . import console
    console.add("app", f"{APP_NAME}: {text}", "err")
    return {}


def _save_cache(cache: dict) -> bool:
    """To a temporary file first, then put in place: a reader never meets
    half a file (it read {} and the next save wrote over every record --
    `installed_from` is the only version TikTokDownloader and KS-Downloader
    have; hunt of 2026-10-31)."""
    ensure_dirs()
    temp = CACHE_FILE.with_name(f"{CACHE_FILE.name}.{threading.get_ident()}.tmp")
    # Never raised: the quality check (another process) reads this file, and
    # Windows refused the replace while it did -- a finished install said
    # "Failed: PermissionError", the Programs page answered 500, and the
    # .tmp stayed (round 29, probed). Tried again for a moment, else said.
    problem: OSError | None = None
    for attempt in range(3):
        try:
            temp.write_text(json.dumps(cache, indent=2), encoding="utf-8")
            os.replace(temp, CACHE_FILE)
            return True
        except OSError as refused:
            problem = refused
            time.sleep(0.2)
    try:
        temp.unlink(missing_ok=True)
    except OSError:
        pass
    from . import console
    console.add("app", f"{APP_NAME}: " + tr(
        "data/{file} could not be saved ({why}); a version record was not kept this time.",
        file=CACHE_FILE.name, why=problem.strerror or problem), "err")
    return False


# Programs just installed whose version could not be written down.
unrecorded: set[str] = set()


def _change_cache(change: Callable[[dict], None]) -> bool:
    """Read, change and write the cache as one step: "Update all" installs
    in parallel, and two of them could each write over the other's record."""
    with _cache_lock:
        cache = _load_cache(strict=True)    # never {} written over every record
        if cache is None:
            # Held by another program for a second: this change is not saved,
            # and said -- raised, it turned a finished install into "Failed:
            # PermissionError" (round 17 of the hunt). Asked again next time.
            from . import console
            console.add("app", f"{APP_NAME}: " + tr(
                "data/{file} is held by another program; a version record was not saved this time.",
                file=CACHE_FILE.name), "err")
            return False
        change(cache)
        return _save_cache(cache)


def _is_fresh(entry: dict, hours: float = CACHE_HOURS) -> bool:
    try:
        checked = datetime.fromisoformat(entry["checked_at"])
    except Exception:
        return False
    # A time in the future (the clock was ahead, then fixed) is not fresh: it
    # stayed "fresh" for the whole gap, no update looked for (round 23).
    age = datetime.now(timezone.utc) - checked
    return timedelta(0) <= age < timedelta(hours=hours)


def _github_problem(exc: Exception) -> str:
    """What went wrong with GitHub, as known. Every failure said "cannot reach
    GitHub (HTTPError)": a refusal read as a network fault (round 38 of the
    hunt). Its hourly limit only when GitHub itself says it is used up."""
    import urllib.error
    if isinstance(exc, urllib.error.HTTPError):
        headers = exc.headers or {}
        if exc.code in (403, 429) and headers.get("X-RateLimit-Remaining") == "0":
            try:
                opens = datetime.fromtimestamp(int(headers.get("X-RateLimit-Reset", "")))
                return tr("GitHub's hourly limit is used up (it opens again at {time})",
                          time=f"{opens:%H:%M}")
            except (TypeError, ValueError, OSError):
                return tr("GitHub's hourly limit is used up (try again in an hour)")
        return tr("GitHub answered with an error (HTTP {code})", code=exc.code)   # no cause guessed (decision 38)
    if isinstance(exc, ValueError):         # json.JSONDecodeError, a cut answer
        return tr("GitHub's answer could not be read")
    return tr("cannot reach GitHub ({why})", why=type(exc).__name__)


def latest_release(tool_id: str, force: bool = False,
                   max_age_hours: float | None = None, memory_only: bool = False) -> dict:
    """Latest version + the file to download, from the tool's chosen channel.
    Asks GitHub at most every CACHE_HOURS -- or every ``max_age_hours``: after
    a failed download the page asks with 1, so a fix released this morning is
    found at once, and never more than once an hour per tool.

    Returns ``{"version": str, "url": str, "size": int, "error": str}``.
    """
    tool = spec(tool_id)
    if tool is None:
        return {"error": "unknown tool"}
    key = _release_key(tool)
    repo = tool.preview_repo if key != tool.id else tool.repo

    cache = _load_cache()
    entry = cache.get(key, {})
    # A file remembered from before the asset rules changed is not trusted:
    # the ARM64 links of TikTokDownloader and XHS-Downloader sat in this cache
    # after "X64" was added to their rules (2026-10-18).
    usable = tool.kind == "pip" or _pick_asset(
        tool, [{"name": str(entry.get("url", "")).rsplit("/", 1)[-1]}]) is not None
    remembered = entry.get("version") and usable
    fresh = _is_fresh(entry, CACHE_HOURS if max_age_hours is None else max_age_hours)
    if not force and remembered and (fresh or _failed_lately(entry)):
        kept = {k: entry.get(k, "") for k in ("version", "url", "size")} | {"error": ""}
        # An answer GitHub failed to renew since is old, marked so, as below
        # (round 14). Judged by the failure's time, not by this caller's
        # age limit: a check (1 h) marked it, the Programs list (6 h) took
        # the mark away, and "already the newest version" came back (round 15).
        if _failed_lately(entry) and _failed_since_answer(entry):
            kept["stale"] = tr("cannot reach GitHub (tried less than an hour ago)")
        return kept
    if not force and _failed_lately(entry):
        return {"error": tr("cannot reach GitHub (tried less than an hour ago)")}
    if memory_only:
        # Tried by the background look a moment ago and still not renewed (a
        # release with no Windows file yet, a tools.json that would not save):
        # not "due" again for 10 minutes -- the page asked every 1.5 s and
        # each ask sent GitHub 7 requests (tier A, 2026-12-14, probed).
        tried, said = _background_tried.get(tool_id, (None, ""))
        if tried is not None and time.monotonic() - tried < 600:
            # What GitHub answered then is still said on the row ("no Windows
            # file in the release"), as the old direct ask did.
            return ({k: entry.get(k, "") for k in ("version", "url", "size")} if remembered else
                    {"version": "", "url": "", "size": 0}) | {"error": said}
        # The Programs list, at once (decision 8: never blocking): what is
        # remembered, even past its 6 hours, and "due" -- the GitHub look runs
        # in the background (refresh_in_background), then the page asks again.
        # It waited for 9 GitHub answers in a row (the user, 2026-12-14).
        old = {k: entry.get(k, "") for k in ("version", "url", "size")} if remembered else \
            {"version": "", "url": "", "size": 0}
        return old | {"error": "", "due": True}

    try:
        data = ask_release(repo)
    except Exception as exc:
        # The failure is remembered for an hour: without that, every pasted
        # link asked GitHub again for each tool it offered -- up to 20 s each
        # when GitHub hangs, and more requests spent when it refuses
        # (decision 18). Install and Update pass `force` and still ask.
        _change_cache(lambda cache: cache.setdefault(key, {}).__setitem__(
            "failed_at", datetime.now(timezone.utc).isoformat()))
        # Keep an old answer rather than nothing -- marked as old, so "Check
        # versions" can say GitHub did not answer (silent-failure hunt,
        # 2026-11-22: offline, the old versions came back as if new).
        why = _github_problem(exc)
        if remembered:
            return ({k: entry.get(k, "") for k in ("version", "url", "size")}
                    | {"error": "", "stale": why})
        return {"error": why}

    found = {"version": (data.get("tag_name") or "").lstrip("v"), "url": "", "size": 0}
    if tool.kind != "pip":
        asset = _pick_asset(tool, data.get("assets") or [])
        if asset is None:
            return {"error": tr("no Windows file in the {tool} release", tool=tool.name),
                    "unfit": found["version"] or "?"}
        found["url"], found["size"] = asset["browser_download_url"], asset.get("size", 0)

    # The entry is merged, not replaced: replacing it dropped the cached
    # installed version, so every check made the Tools page start each
    # program again to read it.
    def merge(cache: dict) -> None:
        kept = {k: v for k, v in cache.get(key, {}).items() if k != "failed_at"}
        cache[key] = kept | found | {"checked_at": datetime.now(timezone.utc).isoformat()}
    _change_cache(merge)
    return found | {"error": ""}


def ask_release(repo: str, tag: str = "") -> dict:
    """GitHub's own record of a release: the newest one, or the one named."""
    request = urllib.request.Request(
        f"https://api.github.com/repos/{repo}/releases/" + (f"tags/{tag}" if tag else "latest"),
        headers={"User-Agent": _USER_AGENT, "Accept": "application/vnd.github+json"},
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.loads(response.read().decode("utf-8"))


def _failed_since_answer(entry: dict) -> bool:
    """GitHub's last try failed after its last good answer."""
    try:
        return (datetime.fromisoformat(entry["failed_at"])
                > datetime.fromisoformat(entry["checked_at"]))
    except Exception:
        return False


def _failed_lately(entry: dict) -> bool:
    try:
        failed = datetime.fromisoformat(entry["failed_at"])
    except Exception:
        return False
    age = datetime.now(timezone.utc) - failed
    return timedelta(0) <= age < timedelta(hours=1)     # never from a future time (round 23)


def _pick_asset(tool: ToolSpec, assets: list[dict]) -> dict | None:
    for asset in assets:
        name = asset.get("name", "").lower()
        if all(k.lower() in name for k in tool.asset_keywords) and \
           not any(x.lower() in name for x in tool.asset_exclude):
            return asset
    # No name we know: the only file that can be ours, if there is only one
    # (2026-12-28). Its program is still checked before it replaces anything.
    ending = ".exe" if tool.kind == "exe" else ".zip"
    left = [asset for asset in assets
            if str(asset.get("name", "")).lower().endswith(ending)
            and not _ANOTHER_KIND.search(asset["name"].lower())
            and not any(x.lower() in asset["name"].lower() for x in tool.asset_exclude)]
    return left[0] if len(left) == 1 else None


# A release's files for another system, another processor, or another use.
_ANOTHER_KIND = re.compile(
    r"mac|darwin|osx|linux|android|ubuntu|debian|bsd|ios|arm|aarch|x86(?![_-]?64)|win(dows)?[_-]?(32|x86)(?![_-]?64)"
    r"|32[_-]?bit|i[36]86|nt6|gui|setup|install|source|src|debug|symbols|pdb")


# --------------------------------------------------------------------------
# install / remove
# --------------------------------------------------------------------------

class InstallError(RuntimeError):
    """`why`: a code word for our own code ("gone", "held", "unfit": this
    release is not one we can install), never the sentence: the sentence is in
    the user's language."""

    def __init__(self, words: str, why: str = "") -> None:
        super().__init__(words)
        self.why = why


DOWNLOAD_TRIES = 3


def _download(url: str, target: Path, on_progress: ProgressFn | None, label: str, expected: int = 0) -> None:
    """Fetch a file, retrying a broken connection.

    Streamlink died at 99% on a connection reset (2026-09-21) and the plain
    retry worked at once: the failure was a passing hiccup, but the user was
    told "install failed" with nowhere to go.

    A short read is also a failure. Without the size check a truncated file
    would land as a valid install and only break much later.
    """
    last_error: Exception | None = None

    for attempt in range(1, DOWNLOAD_TRIES + 1):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
            with urllib.request.urlopen(request, timeout=60) as response:
                total = int(response.headers.get("Content-Length") or 0)
                done = 0
                with target.open("wb") as out:
                    while True:
                        chunk = response.read(262144)
                        if not chunk:
                            break
                        out.write(chunk)
                        done += len(chunk)
                        whole = total or expected
                        if on_progress:
                            on_progress(label, min(100, int(done * 100 / whole)) if whole else 0, (done, whole))

            if total and done < total:
                raise InstallError(tr("received {done} bytes out of {total}", done=done, total=total))
            # The release's own size, from GitHub: with no Content-Length a
            # cut yt-dlp.exe (8 KB, a valid header) replaced the working one
            # and the row said "Updated" (round 30, probed).
            if expected and done != expected:
                raise InstallError(tr("received {done} bytes, the release has {total}",
                                      done=done, total=expected))

            if on_progress:
                on_progress(label, 100, (done, done))
            return

        except Exception as exc:
            last_error = exc
            # Never keep half a file -- but a half file an antivirus holds
            # raised here, hid the real error and skipped the retries
            # (round 59). The next try writes over it.
            try:
                target.unlink(missing_ok=True)
            except OSError:
                pass
            # The disk, not the connection: "Check the internet connection"
            # was said of a full disk (audit of 2026-12-22).
            if getattr(exc, "errno", None) == errno.ENOSPC or getattr(exc, "winerror", None) in (39, 112):
                raise InstallError(tr("there is not enough space on the disk. "
                                      "Free some space and try again.")) from exc
            if attempt < DOWNLOAD_TRIES:
                if on_progress:
                    on_progress(tr("{step} · connection lost, trying again ({this} of {total})",
                                   step=label, this=attempt + 1, total=DOWNLOAD_TRIES), 0)
                time.sleep(2 * attempt)

    # Windows' sentence for the reason, not Python's whole object ("<urlopen
    # error [WinError 10054] ...>" reached the row, round 9 of the hunt).
    reason = getattr(last_error, "reason", last_error)
    why = getattr(reason, "strerror", None) or str(reason) or type(last_error).__name__
    # Only opening the file here gives an error with a file name.
    if isinstance(last_error, OSError) and not isinstance(last_error, urllib.error.URLError) \
            and last_error.filename:
        raise InstallError(tr("Windows did not let {app} write {file} ({why}). "
                              "Try again in a moment.", app=APP_NAME, file=target.name, why=why))
    raise InstallError(tr("the download broke off {times} times ({why}). "
                          "Check the internet connection and try again",
                          times=DOWNLOAD_TRIES, why=why))


# One FFmpeg install at a time: two tools installed at once on a PC without
# it each installed it, into the same ffmpeg.zip.part -- one row said
# "damaged" or "not a Windows program" (round 26 of the final hunt).
_ffmpeg_lock = threading.RLock()


@contextlib.contextmanager
def _ffmpeg_turn(on_progress: ProgressFn | None):
    """The FFmpeg lock, taken ONCE and given back once; a wait for another
    install of it is said, not frozen. (Round 26 returned the lock taken and
    then entered it again: one release for two takes, the thread ended
    owning it, and every later FFmpeg install waited forever -- round 27.)"""
    if not _ffmpeg_lock.acquire(blocking=False):
        if on_progress:
            on_progress(tr("waiting for FFmpeg's install to finish"), 5)
        _ffmpeg_lock.acquire()
    try:
        yield
    finally:
        _ffmpeg_lock.release()


def install(tool_id: str, on_progress: ProgressFn | None = None) -> str:
    """Install or update one tool. Returns the version now installed."""
    if tool_id == "ffmpeg":
        with _ffmpeg_turn(on_progress):
            return _install(tool_id, on_progress)
    return _install(tool_id, on_progress)


def _install(tool_id: str, on_progress: ProgressFn | None = None) -> str:
    tool = spec(tool_id)
    if tool is None:
        raise InstallError("unknown tool")
    ensure_dirs()
    BIN_DIR.mkdir(parents=True, exist_ok=True)

    # FFmpeg is the base every download uses (decision 28). Its only way in
    # was the first-launch list; that list went on 2026-09-26 (decision 17:
    # tools are chosen in the installer), so the first tool a link installs
    # brings FFmpeg with it. Without this, a fresh PC got yt-dlp from
    # "Install and continue", then "ffmpeg is not installed" on Download.
    if tool_id != "ffmpeg" and installed_path("ffmpeg") is None:
        with _ffmpeg_turn(on_progress):
            # Installed meanwhile by the other one: not downloaded twice.
            if installed_path("ffmpeg") is None:
                try:
                    install("ffmpeg", on_progress)
                except InstallError as problem:
                    raise InstallError(tr("FFmpeg, which every download needs, could not be "
                                          "installed: {why}", why=problem)) from problem

    release: dict = {}
    chosen = refused = ""
    if tool.kind == "pip":
        _install_pip(tool, on_progress)
    else:
        # Read once, here: Stable chosen in Settings while the Preview file came
        # was recorded as Stable, with no way back offered (audit of 2026-12-22).
        chosen = channel(tool_id)
        release = latest_release(tool_id, force=True)
        if release.get("error") and not release.get("unfit"):
            raise InstallError(release["error"])
        try:
            if release.get("unfit"):
                raise InstallError(release["error"], why="unfit")
            _install_release(tool, release, on_progress)
        except InstallError as problem:
            # The newest one is not one we can install, and there is none here:
            # the last one we saw working, instead of nothing (the user,
            # 2026-12-28). With one here, it is kept and the reason is said.
            refused = release.get("unfit") or release.get("version", "")
            if problem.why != "unfit" or installed_path(tool_id) is not None:
                raise
            release = {} if not tool.tested or refused == tool.tested.lstrip("v") else _tested_release(tool)
            if not release:         # "the installed one was kept", with none (tier A, 2026-12-28)
                raise InstallError(tr("The newest version of {tool} cannot be installed yet. "
                                      "It was not installed.", tool=tool.name)) from problem
            chosen = "stable"
            _install_release(tool, release, on_progress)

    # Which release and channel is now here. TikTokDownloader and
    # KS-Downloader print no version, so this is the only way to know an
    # update worked -- and whether yt-dlp is the stable or the preview build.
    if _change_cache(lambda cache: cache.setdefault(tool_id, {}).__setitem__(
            "installed_from", {"channel": chosen or channel(tool_id), "release": release.get("version", "")})):
        unrecorded.discard(tool_id)
    else:
        unrecorded.add(tool_id)

    if refused:
        newest_refused[tool_id] = refused
    else:
        newest_refused.pop(tool_id, None)

    if on_progress:
        on_progress(tr("done"), 100)
    return installed_version(tool_id)


# Programs installed in an older version because the newest could not be:
# the newest one's number, for the sentence that says so.
newest_refused: dict[str, str] = {}


def _install_release(tool: ToolSpec, release: dict, on_progress: ProgressFn | None) -> None:
    size = release.get("size") if isinstance(release.get("size"), int) else 0
    (_install_exe if tool.kind == "exe" else _install_zip)(tool, release["url"], on_progress, size)


def _tested_release(tool: ToolSpec) -> dict:
    """The release we saw working (`tool.tested`); {} when its files are gone."""
    try:
        data = ask_release(tool.repo, tool.tested)
    except Exception as problem:
        raise InstallError(tr("The newest version of {tool} cannot be installed yet, and an older one "
                              "could not be found: {why}. Try again later.",
                              tool=tool.name, why=_github_problem(problem))) from problem
    asset = _pick_asset(tool, data.get("assets") or [])
    if asset is None:
        return {}
    return {"version": (data.get("tag_name") or "").lstrip("v"), "url": asset["browser_download_url"],
            "size": asset.get("size", 0)}


# What a Windows program says it runs on (its PE header's "machine" field).
# x64 runs here; 32-bit x86 too. ARM64 does not -- and it is what Update
# fetched for TikTokDownloader and XHS-Downloader (2026-10-18).
_RUNS_HERE = {0x8664, 0x014C}


def _check_program(path: Path, tool: ToolSpec) -> None:
    """Refuse a program that cannot run on this PC, BEFORE it replaces the
    working one. Read from the file, never from its name."""
    import struct
    try:
        with path.open("rb") as program:
            head = program.read(4096)
    except OSError as problem:
        # Not opened (gone, or held -- by an antivirus, for one) is not "not a
        # Windows program": Windows' reason is said instead (round 23).
        raise InstallError(tr("the downloaded {tool} could not be opened (Windows says: {why}); "
                              "the installed one was kept", tool=tool.name,
                              why=problem.strerror or problem)) from problem
    try:
        start = struct.unpack_from("<I", head, 0x3C)[0]
        machine = struct.unpack_from("<H", head, start + 4)[0]
        is_program = head[:2] == b"MZ" and head[start:start + 4] == b"PE\0\0"
    except struct.error:
        is_program, machine = False, 0
    if not is_program:
        raise InstallError(tr("the downloaded {tool} is not a Windows program; "
                              "the installed one was kept", tool=tool.name), why="unfit")
    if machine not in _RUNS_HERE:
        raise InstallError(tr("the downloaded {tool} is built for another kind of "
                              "processor (code {code}); the installed one was kept",
                              tool=tool.name, code=f"{machine:#06x}"), why="unfit")


def _install_exe(tool: ToolSpec, url: str, on_progress: ProgressFn | None, size: int = 0) -> None:
    target = BIN_DIR / tool.exe_name
    temporary = target.with_suffix(target.suffix + ".part")
    _download(url, temporary, on_progress, tr("downloading {tool}", tool=tool.name), size)
    try:
        _check_program(temporary, tool)
    except InstallError:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass                # the said reason below wins (round 59)
        raise
    _put_in_place(temporary, target, tool)


def _put_in_place(temporary: Path, target: Path, tool: ToolSpec) -> None:
    """`temporary` becomes `target`. A title read can hold yt-dlp.exe, a
    Console command ffmpeg.exe, for a few seconds: waited for rather than a
    raw "PermissionError" (FFmpeg had none of this until the silent-failure
    hunt of 2026-11-22)."""
    for attempt in range(10):
        try:
            temporary.replace(target)
            return
        except PermissionError:
            time.sleep(1)
        except FileNotFoundError:
            # The new file gone before it could be put in place (an antivirus
            # took it): Windows' bare "[WinError 2]" reached the row (round 36).
            # No cause given: none is known (decision 38).
            raise InstallError(tr("The new {tool} disappeared from the disk before it could be "
                                  "put in place. The installed one was kept: try again.",
                                  tool=tool.name), why="gone") from None
    # The new file itself may be what is held (an antivirus scanning it): its
    # removal raised Windows' "[WinError 5] Access is denied", and the
    # sentences below were never said (final hunt, 2026-12-02).
    # And that tells which file was held: the new one, not the installed one.
    try:
        temporary.unlink(missing_ok=True)
    except OSError:
        raise InstallError(tr("The new {tool} is held by another program and could not be "
                              "put in place. The installed one was kept: try again in a moment.",
                              tool=tool.name), why="held") from None
    # Our own daily check can hold it for minutes, not "a moment" (round 16).
    from . import paths
    if paths.quality_check_running():
        raise InstallError(tr("{tool} is in use by {app}'s quality check, running "
                              "right now. The installed one was kept: try again in a few minutes.",
                              tool=tool.name))
    raise InstallError(tr("{tool} is in use by another program. "
                          "The installed one was kept: try again in a moment.", tool=tool.name))


def wanted_files(tool: ToolSpec, files: list[str]) -> tuple[dict[str, str], list[str]]:
    """For a zip we take a few files from (`extract_only`): ({the name we give
    it: its path in the zip}, the ones not there). A zip of ONE program may
    name it anew; FFmpeg's names stay exact, it has three."""
    found: dict[str, str] = {}
    for name in tool.extract_only:
        path = next((f for f in files if f.rsplit("/", 1)[-1].lower() == name.lower()), "")
        if not path and tool.extract_only == (tool.exe_name,):
            path = (choose_program(tool, files) or ("", False))[0]
        if path:
            found[name] = path
    return found, [name for name in tool.extract_only if name not in found]


def _install_zip(tool: ToolSpec, url: str, on_progress: ProgressFn | None, size: int = 0) -> None:
    # A working copy stranded by a failed put-back (below) is put back
    # first, before anything can fail: the next install's rmtree took the
    # only copy (round 58 of the hunt).
    folder, old = BIN_DIR / tool.id, BIN_DIR / f"{tool.id}.old"
    if not tool.extract_only and old.exists() and not folder.exists():
        try:
            old.rename(folder)
        except OSError as problem:
            raise InstallError(tr(
                "your {tool} is saved as {folder} and could not be put back. "
                "Close {app}, rename that folder to {name}, and try again.",
                tool=tool.name, folder=f"bin\\{old.name}", name=tool.id)) from problem
    archive = BIN_DIR / f"{tool.id}.zip.part"
    _download(url, archive, on_progress, tr("downloading {tool}", tool=tool.name), size)
    if on_progress:
        on_progress(tr("unpacking {tool}", tool=tool.name), 0)

    # The working tool is never touched until its replacement is COMPLETE on
    # the disk. Until 2026-09-26 the old folder was deleted first and the new
    # one unpacked after, and FFmpeg was copied straight over itself -- an
    # unpacking that failed half-way (a full disk, a file held open) left the
    # user with no tool at all.
    try:
        with zipfile.ZipFile(archive) as zipped:
            if tool.extract_only:
                # All of them, or none: a zip with ffmpeg.exe and no ffprobe.exe
                # was installed as whole (2026-12-28).
                members, missing = wanted_files(tool, zipped.namelist())
                if missing:
                    raise InstallError(tr("{files} not found in the archive",
                                          files=", ".join(missing)), why="unfit")
                taken = []
                for name, member in members.items():
                    target = BIN_DIR / name
                    temporary = target.with_name(target.name + ".part")
                    with zipped.open(member) as source, temporary.open("wb") as out:
                        shutil.copyfileobj(source, out)
                    taken.append((temporary, target))
                for temporary, target in taken:
                    if target.suffix.lower() == ".exe":
                        _check_program(temporary, tool)
                done: list[str] = []
                for temporary, target in taken:     # only now, all of them complete
                    try:
                        _put_in_place(temporary, target, tool)
                    except InstallError as problem:
                        if not done:
                            raise               # nothing replaced: "the installed one was kept" is true
                        # ffmpeg.exe new, ffprobe.exe old: "kept" would be false
                        # (round 2 of the hunt, 2026-11-22).
                        # ...and the real reason: a new file gone from the disk is
                        # not "in use" (round 37 of the hunt).
                        # ...and the new file itself held is not the installed one
                        # "in use" (round 25: the wrong file was named).
                        # Read from its code word, never from its sentence: that one is in
                        # the user's language.
                        why = (tr("the new {file} disappeared from the disk before it could "
                                  "be put in place", file=target.name) if problem.why == "gone"
                               else tr("the new {file} is held by another program", file=target.name)
                               if problem.why == "held"
                               else tr("{file} is in use by another program", file=target.name))
                        raise InstallError(tr_n(
                            len(done), "{files} was updated, but {why}. Update {tool} again in a moment.",
                            "{files} were updated, but {why}. Update {tool} again in a moment.",
                            files=", ".join(done), why=why, tool=tool.name)) from problem
                    done.append(target.name)
            else:
                folder = BIN_DIR / tool.id
                fresh = BIN_DIR / f"{tool.id}.new"
                old = BIN_DIR / f"{tool.id}.old"
                shutil.rmtree(fresh, ignore_errors=True)
                shutil.rmtree(old, ignore_errors=True)     # put back first, at the top
                chosen = choose_program(tool, zipped.namelist())
                if tool.exe_name and chosen is None:
                    raise InstallError(tr("{file} is not in the downloaded archive; the installed {tool} "
                                          "was kept", file=tool.exe_name, tool=tool.name), why="unfit")
                zipped.extractall(fresh)            # complete, beside the working one
                # The program we will run must be in it, and run here --
                # checked before the working folder is moved away.
                if chosen:
                    program = fresh / chosen[0]
                    if not program.is_file():
                        # In the archive but not on the disk after unpacking
                        # is not "not in the archive" (round 23): something
                        # on this PC removed it; only that is known.
                        raise InstallError(
                            tr("{file} was in the downloaded archive but is not on the disk "
                               "after unpacking (something on this PC removed it); the installed "
                               "{tool} was kept", file=program.name, tool=tool.name))
                    _check_program(program, tool)
                    if not chosen[1]:           # a name we do not know: written down
                        (fresh / _PROGRAM_NOTE).write_text(chosen[0], encoding="utf-8")
                if folder.exists() and old.exists():
                    # An older copy Windows would not let go: every update
                    # said "in use by another program", a cause not known
                    # (round 59).
                    raise InstallError(tr("an older copy, {folder}, could not be deleted. "
                                          "The installed {tool} was kept: close {app}, "
                                          "delete that folder, and try again.",
                                          folder=f"bin\\{old.name}", tool=tool.name))
                if folder.exists():
                    try:
                        folder.rename(old)          # fails cleanly if the tool is in use
                    except OSError as problem:      # said in words, not Windows' raw ones
                        raise InstallError(tr("{tool} is in use by another program. The "
                                              "installed one was kept: try again in a moment.",
                                              tool=tool.name)) from problem
                try:
                    fresh.rename(folder)
                except OSError as problem:
                    if old.exists() and not folder.exists():
                        try:
                            old.rename(folder)      # put the working one back
                        except OSError:
                            # Its own error hid the first, and the program
                            # looked gone (round 58): where it is, said.
                            raise InstallError(tr(
                                "the new {tool} could not be put in place, and the "
                                "installed one could not be put back: it is saved as "
                                "{folder}. Close {app}, rename that folder to "
                                "{name}, and try again.", tool=tool.name,
                                folder=f"bin\\{old.name}", name=tool.id)) from problem
                    raise InstallError(tr("the new {tool} could not be put in place ({why}). The "
                                          "installed one was kept: try again in a moment.",
                                          tool=tool.name, why=problem.strerror or problem)) from problem
                shutil.rmtree(old, ignore_errors=True)
    # Said in words, as every other install failure: these two reached the
    # Programs row as "BadZipFile: File is not a zip file" and "[Errno 28]"
    # (round 16 of the hunt). The working tool is untouched in both.
    except zipfile.BadZipFile as problem:
        raise InstallError(tr("the downloaded {tool} file is damaged or is not a zip "
                              "(something on the network may have answered instead of GitHub). "
                              "The installed one was kept: try again.", tool=tool.name)) from problem
    except OSError as problem:
        if problem.errno != errno.ENOSPC and getattr(problem, "winerror", None) not in (39, 112):
            raise
        raise InstallError(tr("there is not enough space on the disk to unpack {tool}. "
                              "The installed one was kept: free some space and try again.",
                              tool=tool.name)) from problem
    finally:
        # Each guarded: an antivirus still scanning the archive raised here,
        # in place of the install's own result -- a done update said
        # "[WinError 5]" (round 58). A stale archive is written over next time.
        for leftover in [archive] + [BIN_DIR / (Path(name).name + ".part")
                                     for name in tool.extract_only or ()]:
            try:
                leftover.unlink(missing_ok=True)
            except OSError:
                pass
        for leftover in BIN_DIR.glob(f"{tool.id}.new"):
            shutil.rmtree(leftover, ignore_errors=True)

    if on_progress:
        on_progress(tr("unpacking {tool}", tool=tool.name), 100)


_PYTHON_VERSIONS: dict[str, tuple[float, tuple[int, ...]]] = {}


def python_version(python: str) -> tuple[int, ...]:
    """(3, 13) for that Python, () when it cannot say. Asked once per file
    (its date): a new Python installed over it is asked again."""
    try:
        stamp = os.stat(python).st_mtime
    except OSError:
        return ()
    known = _PYTHON_VERSIONS.get(python)
    if known and known[0] == stamp:
        return known[1]
    try:
        said = subprocess.run([python, "-c", "import sys; print(*sys.version_info[:2])"],
                              capture_output=True, text=True, timeout=20,
                              creationflags=_NO_WINDOW).stdout.split()
        version = tuple(int(part) for part in said[:2])
    except (OSError, subprocess.SubprocessError, ValueError):
        version = ()
    _PYTHON_VERSIONS[python] = (stamp, version)
    return version


def _install_pip(tool: ToolSpec, on_progress: ProgressFn | None) -> None:
    # Our own Python comes with the first Python program, as FFmpeg comes
    # with the first program (2026-12-14).
    install_python(on_progress)
    python = find_python()
    if not python:
        raise InstallError(tr("Python for {app} is not there after its install. Try again."))
    # Too old: said in words before pip runs -- pip's own answer was "No
    # matching distribution found" (yutto needs 3.11; decision 28). Ours is
    # newer: this guards a change of PYTHON_BRANCH.
    have = python_version(python)
    if tool.python_min and have and have < tool.python_min:
        raise InstallError(tr(
            "{tool} needs Python {need} or newer, and {app}'s Python is {have}.",
            tool=tool.name, need=".".join(map(str, tool.python_min)), have=".".join(map(str, have))))
    if not _pip_lock.acquire(blocking=False):
        if on_progress:
            on_progress(tr("waiting for another program's pip install to finish"), 5)
        _pip_lock.acquire()
    try:
        _install_pip_now(tool, python, on_progress)
    finally:
        _pip_lock.release()


def _install_pip_now(tool: ToolSpec, python: str, on_progress: ProgressFn | None) -> None:
    """pip itself, with `_pip_lock` held by the caller."""
    if on_progress:
        on_progress(tr("installing {tool} with pip", tool=tool.name), 10)

    global _pip_running
    with _pylibs_lock:                  # waits only for a clean-up's file work
        _pip_running += 1
    try:
        try:
            finished = subprocess.run(
                [python, "-m", "pip", "install", "--upgrade", "--no-input",
                 "--target", str(libs_dir()), tool.pip_name],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=900, env=python_environment(), creationflags=_NO_WINDOW,
            )
        except subprocess.TimeoutExpired as problem:
            # Python's own words, with the whole command line, reached the
            # row (silent-failure hunt, 2026-11-22).
            raise InstallError(tr("pip took more than 15 minutes to install {tool} and was "
                                  "stopped. Check the internet connection and try again.",
                                  tool=tool.name)) from problem
        if finished.returncode != 0:
            # pip's "[notice] A new release of pip…" comes after its error
            # (its version check runs at the end): never the reason (round 25).
            last = [line for line in (finished.stderr or finished.stdout or "").strip().splitlines()
                    if line.strip() and not line.lstrip().startswith("[notice]")]
            # ...but pip's own crash is "ERROR: Exception:" then a traceback whose
            # last line is the reason: that one, not the bare heading (round 26).
            errors = [line for line in last if line.lstrip().startswith("ERROR:")
                      and not line.strip().endswith("Exception:")]
            words = (errors or last or [tr("pip failed")])[-1]
            # What pip says when it cannot reach its list: as if the program
            # did not exist (seen 2026-12-23). Its words, then our advice.
            if "No matching distribution found" in words or "Could not find a version" in words:
                words = f"{words.rstrip('.')}. {tr('Check the internet connection and try again.')}"
            raise InstallError(words)
        _drop_old_records()
    finally:
        with _pylibs_lock:
            _pip_running -= 1


def _drop_old_records() -> None:
    """Keep only the newest version record of EACH package in our folder.

    `pip install --target --upgrade` replaces a package but ADDS its new
    record (`gallery_dl-1.32.14.dist-info`) beside the old one
    (`gallery_dl-1.32.13.dist-info`), and Python then reads the old one: the
    code was 1.32.14, the Tools page said 1.32.13 with "update", and pressing
    Update seemed to do nothing (seen 2026-09-28). The packages a tool brings
    along do the same: charset_normalizer had 3.5.1 and 3.5.2 side by side
    (grids of 2026-10-18), when only the tool's own records were cleaned.
    Only `<package>-<version>.dist-info` folders inside `libs_dir()` are
    touched, and only when a newer record of the same package is there.
    """
    by_package: dict[str, list] = {}
    for folder in libs_dir().glob("*.dist-info"):
        name, _, version = folder.name[: -len(".dist-info")].rpartition("-")
        if name and _numbers(version):
            key = re.sub(r"[-_.]+", "_", name).lower()
            by_package.setdefault(key, []).append((_numbers(version), folder))
    for records in by_package.values():
        for _, folder in sorted(records)[:-1]:
            try:
                shutil.rmtree(folder)
            except OSError:
                pass    # the version shown stays old; the package itself is new


# The app's own packages in bin/pylibs (requirements.txt, decision 20): kept
# whatever the tools need.
APP_PACKAGES = ("pywebview",)

_MARKER_TOKEN = re.compile(
    r"""\(|\)|"[^"]*"|'[^']*'|===|==|!=|<=|>=|~=|<|>|not\s+in\b|in\b|and\b|or\b"""
    r"""|[A-Za-z_][A-Za-z0-9_.]*""")


def _marker_env() -> dict[str, str]:
    """This PC, as a package's requirement conditions name it."""
    import platform
    return {"sys_platform": sys.platform, "os_name": os.name,
            "platform_system": platform.system(), "platform_machine": platform.machine(),
            "python_version": "%d.%d" % sys.version_info[:2],
            "python_full_version": platform.python_version(),
            "implementation_name": sys.implementation.name,
            "platform_python_implementation": platform.python_implementation(),
            "extra": ""}


def _marker_true(marker: str, env: dict[str, str]) -> bool:
    """A requirement's condition (`sys_platform == "win32"`, `extra == "dev"`,
    `python_version < "3.9"`), for this PC. Raises ValueError on anything it
    does not understand -- the caller then KEEPS the package: a wrong answer
    here may only keep files, never delete one that is needed."""
    tokens, pos, text = [], 0, marker.strip()
    while pos < len(text):
        if text[pos].isspace():
            pos += 1
            continue
        found = _MARKER_TOKEN.match(text, pos)
        if not found:
            raise ValueError(marker)
        tokens.append(found.group())
        pos = found.end()
    at = 0

    def value(token: str) -> str:
        if token[:1] in "\"'":
            return token[1:-1]
        if token in env:
            return env[token]
        raise ValueError(token)

    def compare() -> bool:
        nonlocal at
        if tokens[at] == "(":
            at += 1
            result = either()
            if tokens[at] != ")":
                raise ValueError(marker)
            at += 1
            return result
        left, op, right = value(tokens[at]), " ".join(tokens[at + 1].split()), value(tokens[at + 2])
        at += 3
        if op in ("in", "not in"):
            return (left in right) == (op == "in")
        if op in ("==", "!=") and not (left[:1].isdigit() and right[:1].isdigit()):
            return (left == right) == (op == "==")
        a, b = _numbers(left), _numbers(right)
        if not a or not b or op not in ("==", "!=", "<", "<=", ">", ">="):
            raise ValueError(marker)
        size = max(len(a), len(b))
        a, b = a + (0,) * (size - len(a)), b + (0,) * (size - len(b))
        return {"==": a == b, "!=": a != b, "<": a < b, "<=": a <= b,
                ">": a > b, ">=": a >= b}[op]

    def both() -> bool:
        nonlocal at
        result = compare()
        while at < len(tokens) and tokens[at] == "and":
            at += 1
            result = compare() and result
        return result

    def either() -> bool:
        nonlocal at
        result = both()
        while at < len(tokens) and tokens[at] == "or":
            at += 1
            result = both() or result
        return result

    try:
        result = either()
    except IndexError:
        raise ValueError(marker) from None
    if at != len(tokens):
        raise ValueError(marker)
    return result


def _package_key(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _pip_packages() -> dict:
    """The packages in bin/pylibs, by normalised name."""
    from importlib.metadata import distributions
    return {_package_key(d.metadata["Name"]): d
            for d in distributions(path=[str(libs_dir())]) if d.metadata["Name"]}


def unneeded_packages() -> list[str]:
    """The packages in bin/pylibs that neither Teleloadzai nor any installed
    pip tool needs, following each package's own requirements. Removing a
    pip tool used to remove its own package only: f2's 43 stayed for weeks,
    94 MB (found 2026-11-10)."""
    packages = _pip_packages()
    installed = [t.pip_name for t in SPECS if t.kind == "pip" and installed_path(t.id)]
    # An installed program with no record (its install cut short): what it
    # needs is unknown, so nothing is deleted -- its packages went, and it
    # broke (round 11 of the hunt, 2026-11-22).
    if any(_package_key(name) not in packages for name in installed):
        from . import console
        console.add("app", f"{APP_NAME}: " + tr(
            "unused packages were kept: a program's install record is missing, so what it "
            "needs is not known. Remove that program and install it again to tidy up."), "note")      # said, not silent (round 12 of the hunt)
        return []
    roots = [*APP_PACKAGES] + installed
    env = _marker_env()
    needed: set[str] = set()
    waiting = [_package_key(r) for r in roots]
    while waiting:
        key = waiting.pop()
        if key in needed or key not in packages:
            continue
        needed.add(key)
        for line in packages[key].requires or []:
            requirement, _, marker = line.partition(";")
            name = re.match(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)", requirement)
            if not name:
                continue
            try:
                if marker.strip() and not _marker_true(marker, env):
                    continue            # another system, an old Python, an extra
            except ValueError:
                pass                    # not understood: kept
            waiting.append(_package_key(name.group(1)))
    return sorted(packages[k].metadata["Name"] for k in set(packages) - needed)


def _record_entries(package) -> list[str]:
    """Every path in the package's RECORD, as written. Not `package.files`:
    Python 3.13 drops the entries whose file is not at the recorded place, and
    `../../bin/biliass.exe` read from bin/pylibs is not there -- 19 lines, 18
    entries, the launcher never deleted (seen 2026-11-10)."""
    import csv
    import io
    text = package.read_text("RECORD") or ""
    return [row[0] for row in csv.reader(io.StringIO(text)) if row and row[0]]


def _package_files(package) -> list[Path]:
    """The files of one installed package, from its own file list -- each one
    where our `pip install --target` really put it, and ONLY inside
    bin/pylibs. Its list names the launchers and manual pages
    `../../bin/x.exe` and `../../share/…`, from pip's temporary folder; read
    from bin/pylibs that is Teleloadzai's own bin/ -- where yt-dlp.exe lives.
    `pip uninstall` deleted a file there (a dummy, on a copy, 2026-11-10) and
    left the real launchers in bin/pylibs/bin. Anything else outside is kept."""
    libs = libs_dir().resolve()
    found: list[Path] = []
    for entry in _record_entries(package):
        text = entry.replace("\\", "/")
        for outside in ("../../bin/", "../../share/"):
            if text.startswith(outside):
                text = text[len("../../"):]
        path = (libs / text).resolve()
        if path != libs and path.is_relative_to(libs):
            found.append(path)
            if path.suffix == ".py":        # its compiled copies, made later
                found.extend(path.parent.glob(f"__pycache__/{path.stem}.*.pyc"))
    return found


def _record_folder(package) -> Path | None:
    """The package's `<name>-<version>.dist-info`, directly in bin/pylibs."""
    libs = libs_dir().resolve()
    for entry in _record_entries(package):
        parts = entry.replace("\\", "/").split("/")
        if len(parts) == 2 and parts[0].endswith(".dist-info"):
            folder = (libs / parts[0]).resolve()
            if folder.parent == libs:
                return folder
    return None


def _delete_package(package) -> bool:
    """Delete one package's files and its record, inside bin/pylibs only.
    True when its record is gone (it no longer counts as installed)."""
    record = _record_folder(package)
    held = False
    for path in _package_files(package):
        # The record's own files (METADATA, RECORD) go last, with the record,
        # only if nothing was held: deleted here they broke a kept record.
        if record is not None and record in path.parents:
            continue
        try:
            path.unlink(missing_ok=True)
        except OSError:
            held = True                 # held by Windows (a program using it)
    if record is None:
        return False
    if held:
        # Its record stays, so it still counts as installed and a later
        # Remove tries again. Deleting the record anyway left orphan files no
        # list could ever name again, and said "removed" (hunt, 2026-11-15).
        return False
    shutil.rmtree(record, ignore_errors=True)
    return not record.exists()


def _drop_empty_folders() -> None:
    """The empty folders pip leaves behind (protobuf left `google/`, empty,
    2026-11-10). `os.rmdir` refuses a folder with anything in it."""
    for entry in libs_dir().iterdir():
        if entry.is_dir() and not entry.is_symlink():
            for root, _dirs, _files in os.walk(entry, topdown=False):
                try:
                    os.rmdir(root)
                except OSError:
                    pass                # not empty: kept


def remove_unneeded() -> list[str]:
    """Delete what `unneeded_packages` names, each from its own file list and
    only inside bin/pylibs (`_delete_package` -- never `pip uninstall`, which
    follows `../../bin/` out of it). Returns the names really gone, judged by
    what is left."""
    with _pylibs_lock:                  # fast file work only, never pip itself
        if _pip_running:
            # A pip install is filling bin/pylibs: the packages it has put
            # there are not yet named by any record, and would look unneeded
            # (hunt, 2026-11-15).
            from . import console
            console.add("app", f"{APP_NAME}: " + tr(
                "a program is installing, so unused packages are kept for now. "
                "They go the next time a program is removed."), "note")
            return []
        return _remove_unneeded()


def _remove_unneeded() -> list[str]:
    names = unneeded_packages()
    if not names:
        return []
    packages = _pip_packages()
    for name in names:
        package = packages.get(_package_key(name))
        if package is not None:
            _delete_package(package)
    left = _pip_packages()
    gone = [n for n in names if _package_key(n) not in left]
    _drop_empty_folders()
    from . import console
    if gone:
        console.add("app", f"{APP_NAME}: " + tr_n(
            len(gone), "removed {n} package no program needs any more: {names}",
            "removed {n} packages no program needs any more: {names}", names=", ".join(gone)), "end")
    if len(gone) < len(names):
        console.add("app", f"{APP_NAME}: " + tr(
            "these packages no program needs could not be removed: {names}",
            names=", ".join(n for n in names if n not in gone)), "err")
    return gone


def remove(tool_id: str) -> bool:
    """Delete a tool from our folder. Never touches anything outside it."""
    tool = spec(tool_id)
    if tool is None:
        return False

    if tool.kind == "pip":
        # Its own files from its own list, inside bin/pylibs only -- not
        # `pip uninstall`, which follows `../../bin/` into Teleloadzai's bin/
        # (`_package_files`, 2026-11-10).
        package = _pip_packages().get(_package_key(tool.pip_name))
        # No package, or one whose record cannot be found: the leftovers by
        # the module's name are all there is to delete (hunt round 2).
        gone = (_delete_package(package)
                if package is not None and _record_folder(package) is not None else True)
        # Its leftovers only once it is really gone: the glob also matches its
        # record (`gallery_dl-1.32.19.dist-info`), and deleting that while a
        # file was held made the package an orphan (hunt, 2026-11-15).
        if gone:
            for leftover in libs_dir().glob(f"{tool.module}*"):
                try:            # a held file raised past "could not be removed" (round 59)
                    shutil.rmtree(leftover, ignore_errors=True) if leftover.is_dir() else leftover.unlink(missing_ok=True)
                except OSError:
                    pass        # judged below by what is left
        # And what it brought with it, if nothing else needs it now.
        if installed_path(tool_id) is None:
            remove_unneeded()
        # Judged by what is left, not by what this loop found: pip had
        # already deleted f2, the loop found nothing, and a real removal
        # answered False (seen 2026-09-26).
        return installed_path(tool_id) is None

    # Running now (a title being read, the daily check): nothing is touched.
    # Deleted file by file, it lost all but its exe and still said "installed"
    # (audit of 2026-12-22). Windows refuses to open a running program for
    # writing -- but not to rename its folder (seen that day).
    folder = BIN_DIR / tool.id
    ours = [BIN_DIR / name for name in (tool.exe_name, *tool.extract_only) if name]
    inside = _program_in_folder(tool, folder) if folder.is_dir() else None
    for program in [*ours, *([inside] if inside else ())]:
        try:
            if program.is_file():
                with open(program, "r+b"):
                    pass
        except OSError:
            return False
    for name in (tool.exe_name, *tool.extract_only):
        try:
            if name:
                (BIN_DIR / name).unlink(missing_ok=True)
        except OSError:
            pass                # still running: said below, never a crash
    if folder.is_dir():
        shutil.rmtree(folder, ignore_errors=True)
    # An update's older copy too: left, the next install put a removed
    # program back from it (round 59).
    shutil.rmtree(BIN_DIR / f"{tool.id}.old", ignore_errors=True)
    # What is left in OUR folder decides -- `ignore_errors` hides a folder
    # Windows keeps locked. Not `installed_path`: it also looks at the PATH,
    # and a copy installed elsewhere on the PC is not ours to remove.
    return not any(path.exists() for path in [*ours, folder])


# --------------------------------------------------------------------------
# what the Tools page shows
# --------------------------------------------------------------------------

_VERSION_NUMBER = re.compile(r"\d+(?:\.\d+)*")


def _numbers(text: str) -> tuple[int, ...]:
    """The first plain number of a version string, as numbers.

    Every project writes versions its own way -- ``0.6.0-beta``,
    ``0.6.0+df70f0b3``, ``ffmpeg version 8.0.1-essentials_build``. Comparing
    the raw text says "update available" when nothing changed, so only the
    numbers are compared.
    """
    found = _VERSION_NUMBER.search(text or "")
    return tuple(int(part) for part in found.group().split(".")) if found else ()


def _is_newer(latest: str, here: str) -> bool:
    """True only when we are sure the release is newer than what is installed."""
    new, old = _numbers(latest), _numbers(here)
    if not new or not old:
        return False            # cannot tell -- never nag the user for nothing
    size = max(len(new), len(old))
    return new + (0,) * (size - len(new)) > old + (0,) * (size - len(old))


def status(tool_id: str, check_online: bool | str = True) -> dict:
    tool = spec(tool_id)
    if tool is None:
        return {"error": "unknown tool"}

    path = installed_path(tool_id)
    here = installed_version(tool_id) if path else ""
    release = (latest_release(tool_id, memory_only=True) if check_online == "memory" else
               latest_release(tool_id) if check_online else {"version": "", "error": ""})
    latest = release.get("version", "")
    installed_from = _load_cache().get(tool_id, {}).get("installed_from", {}) if path else {}

    # A tool with no readable version is compared by the release we installed.
    update = _is_newer(latest, here or installed_from.get("release", ""))
    # yt-dlp installed from the other channel: "Update" switches it over --
    # a preview build is newer than stable, so numbers alone would never
    # take the user back to stable.
    # Only when the channel it came from is KNOWN: a tools.json lost or reset
    # read as "stable", and a user on Preview was offered a false Update
    # (seen in a fresh test copy, 2026-11-10) -- decision 30: no proof, say
    # nothing.
    came_from = installed_from.get("channel", "")
    switch = bool(path) and bool(tool.preview_repo) and bool(came_from) \
        and came_from != channel(tool_id)

    return {
        "id": tool.id,
        "name": tool.name,
        "what_for": tr(tool.what_for),
        "licence": tool.licence,
        "licence_url": tool.licence_url,
        # The failed row's report icon (model A, 2026-12-08): no sentence, no icon.
        "issues_url": f"https://github.com/{tool.issues_repo or tool.repo}/issues" if tool.report_ask else "",
        "report_ask": tr(tool.report_ask) if tool.report_ask else "",
        "report_alone": tool.report_alone,
        "report_form_lang": tr(tool.report_form_lang) if tool.report_form_lang else "",
        "project_url": tool.homepage or f"https://github.com/{tool.issues_repo or tool.repo}",
        "essential": tool.essential,
        "kind": tool.kind,
        "needs_python": tool.needs_python,
        "python_min": ".".join(map(str, tool.python_min)),
        # What this tool cannot work without, shown BEFORE the user installs.
        "requires": list(tool.requires),
        # Installed, but our Python is gone (removed by hand, or installed
        # before 2026-12-14 with the user's Python): the Programs page offers
        # to install it again. Not installed: Install brings it.
        "blocked": tool.needs_python and bool(path) and not find_python(),
        "installed": bool(path),
        "path": str(path) if path else "",
        "outside": bool(path) and BIN_DIR not in path.parents,
        "version": here,
        "release_installed": installed_from.get("release", ""),
        "latest": latest,
        "update_available": update or switch,
        "channel_change": switch,
        "channel": channel(tool_id) if tool.preview_repo else "",
        "size": release.get("size", 0),
        "error": release.get("error", ""),
        "stale": release.get("stale", ""),     # GitHub did not answer: an old answer
        "due": bool(release.get("due")),        # GitHub is being asked now, in the background
    }


_refresh_lock = threading.Lock()
_refreshing = threading.Event()
_background_tried: dict[str, tuple[float, str]] = {}   # tool id -> (when the background look asked, its error)


def refreshing() -> bool:
    return _refreshing.is_set()


def refresh_in_background() -> None:
    """Ask GitHub, in a thread, for every program whose 6 hours have passed
    (latest_release's own rules: its cache, its hour after a failure). One
    look at a time: a second call while one runs does nothing."""
    if not _refresh_lock.acquire(blocking=False):
        return
    _refreshing.set()

    def work() -> None:
        try:
            for tool in SPECS:
                _background_tried[tool.id] = (time.monotonic(), "")
                try:
                    said = latest_release(tool.id).get("error", "")
                except Exception as problem:
                    said = str(problem)[:200]
                _background_tried[tool.id] = (_background_tried[tool.id][0], said)
        finally:
            _refreshing.clear()
            _refresh_lock.release()
    try:
        threading.Thread(target=work, daemon=True).start()
    except RuntimeError:            # no thread could start: the next look tries again
        _refreshing.clear()
        _refresh_lock.release()


def status_all(check_online: bool | str = True) -> list[dict]:
    return [status(s.id, check_online) for s in SPECS]
