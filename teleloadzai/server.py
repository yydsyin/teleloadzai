"""The window of Teleloadzai: a tiny local web server.

Two safety rules, because a web page is easy to reach by accident:

* the server listens on 127.0.0.1 only, never on the network;
* every ``/api/`` call must carry the secret token created at startup, so
  another site open in the same browser cannot drive Teleloadzai.
"""

from __future__ import annotations

import base64
import itertools
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import appupdate, commands, console, cookies, dialogs, explain, formats, login, needs, notify, runners, signs, texts, themes, toolservers, tools, ytdlp
from .config import APP_NAME, APP_REPO, APP_VERSION
from .detect import Detection, detect
from .jobs import CANCELLED, DONE, ERROR, Queue, SameVideoBusy, TargetInUse, target_clashes
from .paths import DATA_DIR, DEFAULT_DOWNLOAD_DIR, WEB_DIR, ensure_dirs
from .platforms import GUIDES, PLATFORMS, STREAM, tool_name
from .texts import tr, tr_n

SETTINGS_FILE = DATA_DIR / "settings.json"
_settings_lock = threading.Lock()
# One read-change-save at a time: a log-in saving "use my log-ins" while a
# settings change was saved could undo it -- each wrote back the file it had
# read (hunt of 2026-11-08). Never held around a window or the network.
_settings_change = threading.RLock()
# A damaged settings file, said once on the page (GET /api/settings).
settings_problem = ""
_settings_kept = False          # it says "the old file was kept as...": that stays true
_settings_stuck = False         # damaged and not set aside: never written over
# The last settings read whole: used while Windows refuses a read for a moment
# (round 28: a download started then took the default folder and log-ins off,
# and nothing said it -- the problem shows only when the page asks).
_last_stored: dict | None = None


def _set_aside_settings() -> dict:
    """A damaged settings file is kept under a name of its own and said,
    never read as "no settings" in silence: the next save wrote the defaults
    over every choice -- the folder, the log-ins switch (hunt of 2026-11-08,
    as needs.json and jobs.json on 2026-10-31). Called under the lock."""
    global settings_problem, _settings_kept
    aside, number = SETTINGS_FILE.with_name("settings (unreadable).json"), 2
    while aside.exists():
        aside, number = SETTINGS_FILE.with_name(f"settings (unreadable {number}).json"), number + 1
    global _settings_stuck
    try:
        os.replace(SETTINGS_FILE, aside)
    except OSError as problem:
        # Not set aside: then never written over either -- the old settings
        # would be lost for good (hunt of 2026-11-08). Tried again each read.
        _settings_stuck = True
        settings_problem = tr("Your settings file is damaged and could not be set aside "
                              "({why}): {app} uses its usual settings, and "
                              "changes are not saved until the file can be moved.", why=problem.strerror)
        _settings_kept = False
    else:
        _settings_stuck = False
        settings_problem = tr("Your settings file was damaged, so {app} went back to its "
                              "usual settings. The old file was kept as {file}.", file=aside.name)
        _settings_kept = True
    # The page says it, and its own messages reach the Console: added here
    # too, the Console showed it twice (seen).
    return {}
TOKEN = secrets.token_urlsafe(24)
# The installer's setup window (`Teleloadzai.exe --setup`, 2026-12-14): only
# "Which sites do you use?" is shown, and Done / Skip closes the window
# (__main__ sets both).
SETUP_ONLY = False
on_setup_finished = None

MAX_PARALLEL_DEFAULT = 2
MAX_PARALLEL_LIMIT = 5


# --------------------------------------------------------------------------
# settings
# --------------------------------------------------------------------------

def _settings_recovered() -> None:
    """A good file again, or none at all: saving comes back, and a problem
    that is no longer true stops being said -- the flag stayed on after the
    damaged file was deleted, and every change was dropped until a restart
    (hunt of 2026-11-08). "Was damaged, kept as …" stays: it still happened.
    Called under the lock."""
    global _settings_stuck, settings_problem
    _settings_stuck = False
    if settings_problem and not _settings_kept:     # (a flag: the sentence is in the user's language)
        settings_problem = ""


LIST_CLEAR = ("never", "close", "1", "7", "30")     # days, in the last three


def load_settings() -> dict:
    # Under the save's lock: on Windows a read during the save's replace is
    # refused (seen on this PC 2026-11-01), and a refused read would give the
    # DEFAULTS -- cookies off, the default folder -- for the next save to
    # write over every setting.
    global _settings_stuck, settings_problem, _settings_kept, _last_stored
    with _settings_lock:
        try:
            stored = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            if not isinstance(stored, dict):
                raise ValueError("not a table")
        except ValueError:
            stored = _set_aside_settings()
            _last_stored = json.loads(json.dumps(stored))
        except FileNotFoundError:
            stored = {}                 # the first start, or the file removed by hand
            _settings_recovered()
            _last_stored = {}
        except OSError as problem:
            # Held by another program (an antivirus, OneDrive): the defaults
            # for now, but never saved over the real file (hunt of 2026-11-08).
            _settings_stuck = True
            kept = _last_stored is not None
            settings_problem = (
                tr("Your settings file could not be read ({why}): {app} uses the settings it read last, "
                   "and changes are not saved until it can be read.", why=problem.strerror) if kept else
                tr("Your settings file could not be read ({why}): {app} uses its usual settings, "
                   "and changes are not saved until it can be read.", why=problem.strerror))
            _settings_kept = False
            stored = json.loads(json.dumps(_last_stored)) if kept else {}
        else:
            _settings_recovered()
            _last_stored = json.loads(json.dumps(stored))     # a copy: never changed through a caller
    # A value of the wrong kind (written by hand) is that setting's default:
    # `"record_minutes": "abc"` stopped the app at start, with no window
    # (hunt of 2026-11-08).
    # The page shows the value the app USES: "x" parallel downloads showed a
    # blank list while 2 ran, 5000 minutes a number the recorder cut to 1440.
    # 0 is a real value: "No limit". `or 60` made it 60, and a recording the
    # user set to never stop stopped at 1 hour (hunt of 2026-11-08).
    minutes = _number(stored.get("record_minutes", 60), 0, 24 * 60)
    minutes = 60 if minutes is None else minutes
    parallel = _number(stored.get("max_parallel", MAX_PARALLEL_DEFAULT), 1, MAX_PARALLEL_LIMIT)
    parallel = MAX_PARALLEL_DEFAULT if parallel is None else parallel
    choices = stored.get("tool_choice")
    folder = stored.get("download_folder")
    own_pictures = themes.own_list(stored)
    return {
        "download_folder": folder if isinstance(folder, str) and folder else str(DEFAULT_DOWNLOAD_DIR),
        "max_parallel": parallel,
        # Ask where to save each file, like a browser does. On by default.
        "ask_where": bool(stored.get("ask_where", True)),
        # False until the first-launch screen has been answered once.
        "setup_done": bool(stored.get("setup_done", False)),
        # The setup window ("Which sites do you use?") answered: Install or
        # Skip (2026-12-14). A settings file from before it, already in use
        # (setup_done), is never asked again.
        "sites_asked": bool(stored.get("sites_asked", stored.get("setup_done", False))),
        # A live stream never ends by itself: stop recording after this long.
        "record_minutes": minutes,
        # Log-in cookies. OFF by default (decision 9) -- they are as sensitive
        # as a password, and nothing here turns itself on.
        "cookies_enabled": bool(stored.get("cookies_enabled", False)),
        # "keep"  -- stay logged in, like a browser. The useful default once
        #            the user has taken the trouble to log in at all.
        # "once"  -- forget everything when Teleloadzai closes: the cookies
        #            AND the log-in window's profile. For a shared PC.
        "cookies_keep": "once" if stored.get("cookies_keep") == "once" else "keep",
        # The user's own default tool per site, {platform id: tool id}
        # (decision 13, first level). Only sites where he changed it.
        "tool_choice": {k: v for k, v in (choices if isinstance(choices, dict) else {}).items()
                        if isinstance(k, str) and isinstance(v, str)},
        # Decision 19: "ask" (a bar, and "Update and retry" on a failed row)
        # is the default; "auto" updates and retries once by itself;
        # "manual" only shows the badges in Settings -> Tools.
        "update_mode": stored.get("update_mode") if stored.get("update_mode")
                       in ("ask", "auto", "manual") else "ask",
        # "Skip this version": the version of Teleloadzai not to offer again.
        "app_skip": _version(stored.get("app_skip")),
        # A new version of Teleloadzai said in its own window when the app
        # opens; off, About alone says it (the user, 2026-12-20).
        "app_tell": bool(stored.get("app_tell", True)),
        # yt-dlp's release channel: "stable", or "preview" (nightly builds).
        "ytdlp_channel": "preview" if stored.get("ytdlp_channel") == "preview" else "stable",
        # Take a link the user copied when the window comes to the front
        # (Phase 2 item 3, 2026-10-24). On by default, as in Open Video
        # Downloader; only the links ever leave `clipboard_links`.
        "use_clipboard": bool(stored.get("use_clipboard", True)),
        # Read a link the moment it is pasted. OFF by default (the user,
        # 2026-10-26: a link to change was read before it could be changed);
        # off, the link waits in the box for Read or Enter.
        "auto_read": bool(stored.get("auto_read", False)),
        # Several links or a playlist: "same" (one set of choices for all) or
        # "each" (a row of choices per video). The user's own pick, kept
        # (asked 2026-10-24: "its users to choose what mode").
        "several_mode": "each" if stored.get("several_mode") == "each" else "same",
        # The Subtitles row's last choice (Phase 2 item 7): "" off by default.
        "subs_mode": stored.get("subs_mode") if stored.get("subs_mode") in ("embed", "file") else "",
        # A Windows message when a download ends and the window is not in
        # front (Phase 2 item 6). On by default; some people dislike them.
        "notify_done": bool(stored.get("notify_done", True)),
        # When finished downloads leave the list (the user, 2026-12-22): "close"
        # (Teleloadzai closes), "never", or that many days after each one
        # ended. Failed and unfinished ones always stay; no file is deleted.
        "list_clear": stored.get("list_clear") if stored.get("list_clear") in LIST_CLEAR else "close",
        # The app's language: Windows' own ("auto") until the user chooses
        # one; "pseudo" is the test language, set by hand, never offered.
        "language": stored.get("language") if stored.get("language")
                    in (*texts.LANGUAGES, texts.TEST_LANGUAGE) else texts.AUTO,
        # The look (the user, 2026-12-23): Picture with Lake Bondhus by default. The own
        # picture is a copy in data/, with the colours the page read in it.
        "theme": stored.get("theme") if stored.get("theme") in themes.THEMES else "picture",
        "picture": themes.chosen(stored, own_pictures),
        "own_pictures": own_pictures,
    }


# The programs' logos the page may load from web/logos/ -- an allow-list of
# exact names and their types, nothing else under that folder is served.
_LOGO_FILES = {
    "yt-dlp.ico": "image/x-icon",
    "streamlink.svg": "image/svg+xml",
    "tiktokdownloader.png": "image/png",
    "ks-downloader.png": "image/png",
    "xhs-downloader.png": "image/png",
    "yutto.svg": "image/svg+xml",
    "n-m3u8dl-re.jpg": "image/jpeg",
}

# Subtitle files beside a video ("Separate file"): never opened in its place.
_SUBTITLE_ENDINGS = (".srt", ".vtt", ".ass")

# The same link shape as the page's `linksIn`.
_LINK = re.compile(r"https?://[^\s\"'<>，。！？、；：（）【】「」《》”’]+", re.IGNORECASE)


def _links_in(text: str) -> list[str]:
    """Every link of a text, without the sentence's own signs stuck to its
    end ("(https://…/)", "see https://…/abc."), as `allLinks` on the page."""
    found = []
    for link in _LINK.findall(text):
        while link[-1] in ".,;:!?" or any(link[-1] == shut and link.count(shut) > link.count(opens)
                                          for opens, shut in ("()", "[]", "{}")):
            link = link[:-1]
        found.append(link)
    return found


def clipboard_count() -> int:
    """Windows' own count of copies: another number, something new was copied.
    Nothing of the clipboard is read to know it. 0 when Windows refuses."""
    if sys.platform != "win32":
        return 0
    import ctypes
    return int(ctypes.windll.user32.GetClipboardSequenceNumber())


# What a copied image or file puts there: CF_BITMAP, CF_DIB, CF_HDROP, CF_DIBV5.
_PICTURE_OR_FILE = (2, 8, 15, 17)


def clipboard_links(asked: bool = True) -> list[str]:
    """The links in the Windows clipboard -- and NOTHING else of it.

    A clipboard can hold a password or a private message: its text never
    leaves this function, is never stored and never printed. Read with
    Windows' own functions (ctypes, standard library: decision 20), only
    when the page asks -- the window came to the front, or Paste was pressed.
    Raises OSError when another program holds the clipboard.

    Not `asked` (offered by itself): an image or a file copied last is not a
    link, though many programs put a text beside it, like the page's address
    (the user, 2026-12-23). The Paste button still takes it.
    """
    if sys.platform != "win32":
        return []
    import ctypes
    from ctypes import wintypes
    user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
    user32.GetClipboardData.restype = wintypes.HANDLE
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    kernel32.GlobalLock.restype = wintypes.LPVOID
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    for _ in range(10):                 # another program may hold it a moment
        if user32.OpenClipboard(None):
            break
        time.sleep(0.05)
    else:
        raise OSError(tr("another program is using the clipboard"))
    try:
        if not asked and any(user32.IsClipboardFormatAvailable(kind) for kind in _PICTURE_OR_FILE):
            return []
        handle = user32.GetClipboardData(13)        # CF_UNICODETEXT
        if not handle:
            return []                               # a picture, a file, nothing
        pointer = kernel32.GlobalLock(handle)
        if not pointer:
            # Text there, not readable: "No link in what you copied" was false
            # (round 44). Said like a held clipboard (the route says it).
            raise OSError(tr("the copied text could not be read just now"))
        try:
            text = ctypes.wstring_at(pointer)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()
    return list(dict.fromkeys(_links_in(text)))


def usable_tools(platform, url: str = "") -> list:
    """The tools we can drive for this site, the user's choice first.

    Order is the whole mechanism: the first one is what the download page
    picks. A saved choice that is no longer usable (removed from the table,
    or blocked) is ignored rather than obeyed into a dead end. With a link,
    a tool known not to read it (yutto on bilibili.tv) is left out.
    """
    offered = [o for o in platform.tools if runners.unavailable_reason(o.tool_id) is None
               and (not url or runners.reads_link(o.tool_id, url))]
    chosen = load_settings()["tool_choice"].get(platform.id)
    return sorted(offered, key=lambda o: o.tool_id != chosen)


def tool_choices() -> list[dict]:
    """Every site with a usable tool, and its tools. A choice exists only
    where there are two or more; the page draws a list there and the
    program's name elsewhere (Settings -> Sites, 2026-10-22: one row per
    site, its program and its log-in)."""
    rows = []
    for platform in PLATFORMS:
        offered = usable_tools(platform)
        if not offered:
            continue
        # The default the user really gets: our first USABLE tool. Weibo's
        # first is f2, which cannot run yet, so "(default)" was drawn on no
        # row at all (seen on screen 2026-09-24).
        usable_default = next(o.tool_id for o in platform.tools
                              if runners.unavailable_reason(o.tool_id) is None)
        rows.append({
            "id": platform.id, "name": tr(platform.name),
            "chosen": offered[0].tool_id,
            "default": usable_default,
            "tools": [{"id": o.tool_id, "name": tool_name(o.tool_id), "why": tr(o.why) if o.why else "",
                       # The warning sign of the reviewed download test, as on the card.
                       "fails_note": needs.fails_note(platform.id, o.tool_id),
                       "unstable": needs.unstable(platform.id, o.tool_id)}
                      for o in platform.tools
                      if runners.unavailable_reason(o.tool_id) is None],
        })
    return rows


def save_settings(settings: dict) -> bool:
    """To a temporary file first, then put in place: a reader meeting half a
    file got the defaults, and its next save wrote them over every setting
    (hunt of 2026-10-31). False when nothing was written (see below)."""
    ensure_dirs()
    with _settings_lock:
        if _settings_stuck:
            return False    # the file could not be read or set aside: said, kept
        temp = SETTINGS_FILE.with_name(SETTINGS_FILE.name + ".tmp")
        try:
            # This Windows' own Downloads is not written down: the zip taken
            # to another PC kept the first one's (hunt of 2026-12-23).
            if settings.get("download_folder") == str(DEFAULT_DOWNLOAD_DIR):
                settings = {**settings, "download_folder": ""}
            text = json.dumps(settings, indent=2)
            temp.write_text(text, encoding="utf-8")
            os.replace(temp, SETTINGS_FILE)
            # The copy used while a read is refused follows every save: left
            # behind, "Use my log-ins" switched off came back ON (round 29).
            global _last_stored
            _last_stored = json.loads(text)
        except OSError:
            # Refused by Windows: said by the caller, and no
            # "settings.json.tmp" left beside it (seen 2026-11-08).
            temp.unlink(missing_ok=True)
            raise
    return True


def _not_saved(problem: OSError | None = None) -> dict:
    """The answer to a settings change that could not be written: the page
    said "Saved: …" and showed the new folder while nothing changed (hunt of
    2026-11-08). `problem`: Windows refused the write itself."""
    said = (tr("Your settings could not be saved ({why}). Try again.", why=problem.strerror or problem)
            if problem else settings_problem or tr("Your settings could not be saved."))
    return {"error": said, "not_saved": True}


def _number(value, low: int, high: int) -> int | None:
    """A whole number in [low, high], or None: the page's list sends one,
    but a stored "x" showed a blank list while the app used 2."""
    if isinstance(value, bool):
        return None                 # true / false are not a number of anything
    try:
        return max(low, min(high, int(value)))
    except (TypeError, ValueError, OverflowError):     # 1e999 is infinity
        return None


def _version(value) -> str:
    """A version number, or ""."""
    return value if isinstance(value, str) and re.fullmatch(r"\d+(\.\d+){0,5}", value, re.ASCII) else ""


def tidy_list(between_runs: bool) -> int:
    """The Settings choice "Clear the downloads list": how many rows it
    removed. ``between_runs``: Teleloadzai closes or starts -- False for the
    look made each hour while it is open."""
    choice = load_settings()["list_clear"]
    # The usual choice only because the file could not be read: nothing goes
    # on a guess -- "Never" was chosen, and the rows left (audit of 2026-12-22).
    if settings_problem and "list_clear" not in (_last_stored or {}):
        return 0
    if choice == "close":
        return QUEUE.clear_finished(by_itself=True) if between_runs else 0
    return QUEUE.clear_finished(by_itself=True, days=int(choice)) if choice.isdigit() else 0


def _apply_settings(settings: dict, body: dict) -> None:
    """The settings page's changes, onto `settings` (POST /api/settings)."""
    folder = (body.get("download_folder") or "").strip()
    if folder:
        settings["download_folder"] = folder
    if body.get("max_parallel") and _number(body["max_parallel"], 1, MAX_PARALLEL_LIMIT) is not None:
        settings["max_parallel"] = _number(body["max_parallel"], 1, MAX_PARALLEL_LIMIT)
    if "ask_where" in body:          # False is a real value, not "missing"
        settings["ask_where"] = bool(body["ask_where"])
    if "setup_done" in body:
        settings["setup_done"] = bool(body["setup_done"])
    if "sites_asked" in body:
        settings["sites_asked"] = bool(body["sites_asked"])
    if "record_minutes" in body and _number(body["record_minutes"], 0, 24 * 60) is not None:
        settings["record_minutes"] = _number(body["record_minutes"], 0, 24 * 60)
    if body.get("list_clear") in LIST_CLEAR:
        settings["list_clear"] = body["list_clear"]
    if body.get("language") in (texts.AUTO, *texts.LANGUAGES):
        settings["language"] = body["language"]     # shown at the next page load
    if body.get("update_mode") in ("ask", "auto", "manual"):
        settings["update_mode"] = body["update_mode"]
    if "app_skip" in body:
        settings["app_skip"] = _version(body["app_skip"])
    if "app_tell" in body:           # False is a real value, not "missing"
        settings["app_tell"] = bool(body["app_tell"])
    if body.get("ytdlp_channel") in ("stable", "preview"):
        settings["ytdlp_channel"] = body["ytdlp_channel"]
        # tools.set_preview follows what is SAVED (the route, after the
        # write): set here, a refused save left Preview on in memory.
    if body.get("cookies_keep") in ("keep", "once"):
        settings["cookies_keep"] = body["cookies_keep"]
    if "use_clipboard" in body:      # False is a real value, not "missing"
        settings["use_clipboard"] = bool(body["use_clipboard"])
    if "auto_read" in body:
        settings["auto_read"] = bool(body["auto_read"])
    if body.get("several_mode") in ("same", "each"):
        settings["several_mode"] = body["several_mode"]
    if body.get("subs_mode") in ("", "embed", "file"):
        settings["subs_mode"] = body["subs_mode"]
    if body.get("theme") in themes.THEMES:
        settings["theme"] = body["theme"]
    if "picture" in body and body["picture"] in [*themes.PICTURES, *(own["file"] for own in settings["own_pictures"])]:
        settings["picture"] = body["picture"]
    if "notify_done" in body:        # False is a real value, not "missing"
        settings["notify_done"] = bool(body["notify_done"])
    if isinstance(body.get("tool_choice"), dict):
        # One site at a time from the page. Only a tool that site
        # really lists; choosing the default removes the entry, so
        # a later change of our default still reaches this user.
        for pid, tid in body["tool_choice"].items():
            platform = next((p for p in PLATFORMS if p.id == pid), None)
            if platform is None or tid not in [o.tool_id for o in platform.tools]:
                continue
            usable_default = next((o.tool_id for o in platform.tools
                                   if runners.unavailable_reason(o.tool_id) is None), None)
            if tid == usable_default:
                settings["tool_choice"].pop(pid, None)
            else:
                settings["tool_choice"][pid] = tid
    if "cookies_enabled" in body:
        # The switch can only be turned ON when a file is really here,
        # otherwise the card would claim cookies we do not have.
        settings["cookies_enabled"] = bool(body["cookies_enabled"]) and cookies.have_file()


def forget_if_once() -> bool:
    """On the way out, honour "forget when I close Teleloadzai".

    Called when the app shuts down. "Once" is worth nothing if it only means
    a label in the settings: the cookie file AND the log-in window's browser
    profile both have to go, or the next start opens still logged in.

    Returns True when something was really removed.
    """
    if load_settings()["cookies_keep"] != "once":
        return False
    gone = cookies.clear()
    try:
        login.forget_history()
    except OSError:
        # Held: its error skipped the rest, and the next start said the
        # log-ins "are still saved" though the cookies were gone (round 60;
        # "Forget them" in Sites already guarded it).
        pass
    # This runs after the window engine has stopped, which is the one moment
    # Windows lets the profile folder go (it stays locked while the app runs).
    if login.forget_browser() in ("now", "later"):
        gone = True
    with _settings_change:
        settings = load_settings()
        settings["cookies_enabled"] = False
        try:
            save_settings(settings)
        except OSError:
            # The log-ins ARE gone: a locked settings file made the start say
            # "They are still saved" (round 43). The switch left on has no
            # file behind it, so no download is given anything.
            pass
    return gone


def _login_saved(kept: int) -> str:
    """A log-in window saved cookies by itself: switch them on ("" when
    done, else what to say -- `login._report` hands it to the page).

    The same rule as the "I have logged in" button and the file import --
    logging in IS the consent. Without this, a window that finished on its
    own would leave the switch off, and the next download would run without
    the cookies the user has just logged in for.
    Turned on from OFF: said -- every site's log-ins are used from now on,
    and a window looked at and closed did it with no word (round 43).
    """
    was_on = bool(load_settings().get("cookies_enabled"))
    problem = _switch_cookies_on()
    if problem or was_on:
        return problem
    # No "again": a first log-in ever turns it on from off too (round 44).
    return tr("“Use my log-ins” is now on.")


def _switch_cookies_on() -> str:
    """Turn "Use my log-ins" on after cookies were saved. "" when done, else
    the sentence to show: the cookies were saved, the switch stayed off, and
    the next download ran without them in silence -- or the page called it
    "an unexpected problem" after the cookies were already kept (hunt of
    2026-11-08)."""
    with _settings_change:
        settings = load_settings()
        settings["cookies_enabled"] = True
        try:
            if save_settings(settings):
                return ""
            reason = tr("your settings cannot be saved now")
        except OSError as problem:
            reason = problem.strerror or str(problem)
    return tr("The cookies are saved, but “Use my log-ins” could not be switched on "
              "({why}). Go to the Sites page to switch it on.", why=reason)


login.on_saved = _login_saved


def _retry_folder(old) -> str:
    """The folder a Retry goes to: the first try's, when it still exists.
    A row from several links went to the folder chosen for them; its Retry
    must not land in the Settings folder instead (2026-10-24)."""
    return str(old.folder) if old.folder and Path(old.folder).is_dir() else ""


def _folder_note(old, answer: dict) -> dict:
    """The first try's folder gone since: the Retry goes to the Settings
    folder, and the answer says so -- it went there without a word (hunt of
    2026-11-08)."""
    # A "Save as" path keeps its own folder (or is refused): never this note.
    # Nor when the gone folder IS the Settings folder (an unplugged drive):
    # "X no longer exists, so this download goes to X" (round 33 of the hunt).
    # The run itself then says to plug it back in.
    if (old.folder and not old.target and not answer.get("error") and not _retry_folder(old)
            and os.path.normcase(os.path.abspath(str(old.folder)))
            != os.path.normcase(os.path.abspath(str(download_folder())))):
        moved = tr("The folder “{old}” no longer exists, so this download goes to {new}.",
                   old=Path(old.folder).name or old.folder, new=download_folder())
        # Added to a note already there (what the new program drops, round 45).
        answer = {**answer, "note": f"{answer.get('note', '')} {moved}".strip()}
    return answer


def _has_recording(old) -> bool:
    """A live row, stopped or failed, that kept what it had recorded (its file,
    or a .part Windows would not rename). A new try gets a row of its own:
    replaced, nothing in the app named that recording any more (round 40 of
    the hunt; a failed one, 2026-12-23)."""
    return (old.state in ("cancelled", "error") and (old.live or old.tool in runners.LIVE_RECORDERS)
            and (any(Path(f).is_file() for f in old.files) or old.recording_held))


def _retry_target(old, replace_own: bool = False) -> str:
    """The "Save as" path a Retry or "Download again" may reuse.

    Windows asked about replacing that name BEFORE the first attempt. If the
    first attempt left a file under it -- a recording kept by Stop -- that
    file is not what Windows asked about: "Download again" replaced it
    without a word (round 4 of the hunt, 2026-10-18). Then the same folder,
    with the next free name ("my live (2).mp4").
    The same when ANOTHER download wrote that name since, or will: a failed
    "unknown.mp4", then a second untitled video saved as "unknown.mp4"
    (Windows could not ask, the first had left nothing), then Retry on the
    first -- the second video was replaced (hunt of 2026-10-31, round 2).
    `replace_own`: a FINISHED row's "Download again", confirmed by its second
    click ("Replace the file? Click again"), replaces that row's own file,
    as it says -- it made "name (2)" while saying "Replace" (same hunt).
    """
    if not old.target or (old.interrupted and old.made_whole):
        return old.target           # downloaded: only its cover was left (jobs.run_tool)
    chosen = Path(old.target)
    taken = QUEUE.targets_in_use(besides=old.id)
    mine = {os.path.normcase(os.path.abspath(f)) for f in old.files}
    if replace_own and old.state == DONE and not target_clashes(old.target, taken) \
            and os.path.normcase(os.path.abspath(chosen)) in mine:
        return old.target
    # The file this row was already allowed to replace, given back when its
    # try was stopped or failed: "name (2)" came beside it (tier A,
    # 2026-12-23). Not when another row's file has the name now.
    same = lambda f: os.path.normcase(os.path.abspath(f)) == os.path.normcase(os.path.abspath(chosen))
    if old.state in (ERROR, CANCELLED) and not old.files and any(map(same, old.replaces)) \
            and not target_clashes(old.target, taken) \
            and not any(same(f) for row in QUEUE.all() if row["id"] != old.id for f in row["files"]):
        return old.target
    # Its ".part" too: a live recording Windows would not let us rename after
    # a crash, and Continue's --force-overwrites restarted it from zero (round 39).
    # A LIVE recording only: a cut normal download's .part is its own pieces,
    # restarted under the same name -- a new name left the .part behind (round 41).
    live_part = ((old.live or old.tool in runners.LIVE_RECORDERS)
                 and chosen.with_name(chosen.name + ".part").exists())
    if not any(Path(f).is_file() for f in old.files) and not chosen.exists() and not live_part \
            and not target_clashes(old.target, taken):
        return old.target
    ending = chosen.suffix.lstrip(".")
    if live_part:
        # free_name looks for "name.mp4" only: it gave the same name back.
        taken = set(taken) | {os.path.normcase(os.path.abspath(chosen))}
    return str(chosen.with_name(dialogs.free_name(chosen.parent, chosen.stem, ending, taken)
                                + chosen.suffix))


def queue_download(url: str, mode: str, quality: str, title: str, target: str,
                   tool: str, platform: str, force: bool = False,
                   replace: str = "", folder: str = "",
                   subs: str = "", sub_lang: str = "",
                   cover: str = "", cover_file: str = "", artist: str | None = None,
                   items: list[str] | None = None,
                   group: tuple[str, str, int] | None = None, fmt: str = "") -> tuple[dict, int]:
    """Check a download request and put it in the queue. Returns (json, status).

    ``replace`` is the id of a finished job this one takes the place of --
    Retry, "Download again", "Try with another tool". The cookies are decided
    NOW, from the current settings, never copied from the old attempt: a job
    that failed with cookies off, followed by a log-in, must retry WITH them
    (found 2026-09-23 -- the old Retry copied the failed attempt's choice).
    """
    allowed = ytdlp.AUDIO_QUALITIES if mode == "mp3" else ytdlp.VIDEO_QUALITIES
    fmt = formats.clean(mode, fmt)
    if mode not in ("mp3", "mp4") or quality not in allowed or fmt is None:
        return {"error": "bad mode or quality"}, 400
    # Only a tool we know how to drive, and only one that is here.
    if not runners.can_run(tool):
        return {"error": f"no runner for {tool}"}, 400
    # Streamlink's limit depends on what the link is (runners.takes_limit): the
    # whole link, as the card saw it. "twitch.tv/videos/…" typed without
    # https, or a short link, was still cut (tier A, 2026-12-23).
    if tool == "streamlink":
        url = detect(url).final_url or url
    # Only a choice this tool really makes (runners.CHOICES). A quality it
    # never receives is not carried as if it were: "best" is what happens.
    can = runners.CHOICES.get(tool, {})
    if mode not in can:
        return {"error": tr("{tool} cannot make a sound file. Choose Video, or another program.",
                            tool=tool_name(tool))}, 400
    # What is dropped is said (the answer's note): "Try with yutto" on a
    # failed row lost its subtitles and its 720p with no word (round 45).
    lost_quality, lost_subs, lost_format, no_subs_inside = "", False, "", False
    if mode == "mp4" and fmt and can.get("label"):
        lost_format, fmt = formats.name(mode, fmt), ""  # the post's own files, as they are
    if mode == "mp3" and formats.ending(mode, fmt) in formats.NO_RATE:
        quality = "best"            # nothing is thrown away: a kbps would mean nothing
    if not can[mode]:
        if quality != "best":
            lost_quality = quality + ("p" if mode == "mp4" else " kbps")
        quality = "best"
    # A height the tool would silently lower (yutto without a log-in gives
    # 480p for 1080p): refused in words, never carried as if it would happen.
    top = runners.top_height(tool, login.logged_in(platform, bool(load_settings()["cookies_enabled"])))
    if mode == "mp4" and top and quality != "best" and int(quality) > top:
        return {"error": tr("{tool} gives {size}p at most without your log-in "
                            "to this site. Choose {size}p or less, or log in on the Sites page.",
                            tool=tool_name(tool), size=top)}, 400
    if not runners.reads_link(tool, url):
        return {"error": tr("{tool} cannot read this link. Choose another program.",
                            tool=tool_name(tool))}, 400
    if tools.installed_path(tool) is None:
        # Its name and a way out (decision 15): "gallery-dl is not installed"
        # was a dead end on a Retry (round 5 of the hunt, 2026-11-22).
        return {"error": tr("{tool} is not installed. Install it on the Programs page, "
                            "then try again.", tool=tool_name(tool))}, 400
    # Subtitles (Phase 2 item 7): only in MP4, only for a program that makes
    # them (runners.CHOICES "subs"), only a code shaped like one. Anything
    # else is dropped, never passed on as if it would happen.
    if subs in ("embed", "file") and mode == "mp4" and not can.get("subs"):
        lost_subs = True
    if subs not in ("embed", "file") or mode != "mp4" or not can.get("subs") \
            or not ytdlp.SUB_LANG.fullmatch(sub_lang or ""):
        subs, sub_lang = "", ""
    if subs == "embed" and formats.ending(mode, fmt) not in formats.SUBS_INSIDE:
        subs, sub_lang, no_subs_inside = "", "", True
    # The file's cover and artist (an MP3's 2026-12-20, an MP4's 2026-12-22).
    # A picture moved since is not refused here: the run says it, and the
    # file still comes. "" is the usual: the video's picture. "video" is the
    # same on an MP4, pressed by the user: said when the program adds none.
    lost_cover = lost_artist = False
    if mode == "mp4" and not can.get("tags"):
        lost_cover, lost_artist = cover in ("video", "mine"), bool(artist)
        cover, cover_file, artist = "", "", None
    elif cover not in ("", "none", "mine", *(("video",) if mode == "mp4" else ())) or (
            cover == "mine" and Path(cover_file).suffix.lower() not in runners.PICTURES):
        return {"error": "bad cover"}, 400
    cover_file = cover_file if cover == "mine" else ""
    artist = runners.clean_artist(artist)
    # "Try with gallery-dl" on a row whose name was typed: it names its files
    # itself, and the name went with no word (hunt of 2026-12-23).
    lost_name = ""
    if target and mode in runners.NAMES_ITSELF.get(tool, ()):
        lost_name, folder, target = Path(target).stem, str(Path(target).parent), ""
    elif target and lost_format:        # the name Windows asked about was another file's
        chosen = Path(target)
        target = str(chosen.with_name(dialogs.free_name(
            chosen.parent, chosen.stem, mode, QUEUE.targets_in_use(besides=replace)) + f".{mode}"))
    # Several links go to ONE folder chosen in the Windows window (the user's
    # choice, 2026-10-24), and a Retry goes back to where its first try
    # went. Only a folder that exists: never one made up by a page.
    if folder and not Path(folder).is_dir():
        # The advice the run gives (paths.make_folder): a bare "does not
        # exist" for a stick just unplugged (round 42 of the hunt).
        return {"error": tr("The folder {folder} does not exist. If it was on a drive that was "
                            "removed, plug it back in; otherwise choose another folder.",
                            folder=folder)}, 400
    # Cookies, when the user has them on AND this tool can take them. `note`
    # is the sentence for the case where it cannot -- it travels with the job
    # so the row can say it instead of failing in silence.
    on = load_settings()["cookies_enabled"]
    # "" when nobody could read the title: the row says so, and the file is
    # named "unknown" -- never the raw link (the user, 2026-09-26).
    # A file another download in the list will write is refused (checked in
    # the same step as the add): Windows could not ask about it (not on the
    # disk yet), and the second would replace the first.
    try:
        job = QUEUE.add(url, mode, quality, title, Path(folder) if folder else download_folder(),
                        Path(target) if target else None, force=force, tool=tool,
                        limit_minutes=record_minutes(),
                        cookie_file=cookies.path_for(tool, on),
                        cookie_note=cookies.unusable_reason(tool, on) or "",
                        platform=platform,
                        # One site's cookies: a request body, or yutto's file.
                        cookie_header=on and cookies.takes_site_cookies(tool),
                        replace=replace, subs=subs, sub_lang=sub_lang, items=items,
                        cover=cover, cover_file=cover_file, artist=artist,
                        group=group, fmt=fmt)
    except TargetInUse as taken:
        return {"error": tr("Another download in the list is already saving to “{name}”. "
                            "Choose another name.", name=taken)}, 409
    except SameVideoBusy:
        return {"error": tr("This video is already downloading to this folder. Wait for it to end, "
                            "or choose another folder.")}, 409
    if job is None:
        return {"error": tr("that download is still running, or no longer exists")}, 409
    answer = job.as_dict()
    # Whole sentences, not pieces put together: a translation needs each whole.
    if lost_quality and lost_subs:
        answer["note"] = tr("{tool} cannot use your choice of {quality}, and it makes no subtitles. "
                            "The download starts without them.", tool=tool_name(tool), quality=lost_quality)
    elif lost_quality:
        answer["note"] = tr("{tool} cannot use your choice of {quality}. The download starts without it.",
                            tool=tool_name(tool), quality=lost_quality)
    elif lost_subs:
        answer["note"] = tr("{tool} makes no subtitles. The download starts without them.", tool=tool_name(tool))
    if lost_format:
        said = tr("{tool} gives the original files, so {format} is not used.", tool=tool_name(tool), format=lost_format)
        answer["note"] = f"{answer.get('note', '')} {said}".strip()
    if no_subs_inside:
        said = tr("An {format} cannot hold subtitles. The download starts without them.",
                  format=formats.name(mode, fmt))
        answer["note"] = f"{answer.get('note', '')} {said}".strip()
    if lost_cover or lost_artist:
        # A typed artist left out was never said (audit of 2026-12-22).
        said = (tr("{tool} gives the original files, so no cover or artist is added.", tool=tool_name(tool))
                if lost_cover and lost_artist else
                tr("{tool} gives the original files, so no cover is added.", tool=tool_name(tool))
                if lost_cover else
                tr("{tool} gives the original files, so no artist is added.", tool=tool_name(tool)))
        answer["note"] = f"{answer.get('note', '')} {said}".strip()
    if lost_name:
        said = tr("{tool} names its files itself, so “{name}” is not used.", tool=tool_name(tool), name=lost_name)
        answer["note"] = f"{answer.get('note', '')} {said}".strip()
    return answer, 200


def other_tool(job: dict) -> dict | None:
    """The next tool worth trying on a failed job, or None.

    Only a tool the platform lists, that we can drive, and that is installed
    -- offering one that cannot run would be the dead end decision 15
    forbids, dressed up as a way out.
    """
    if job.get("state") != "error" or not job.get("platform"):
        return None
    platform = next((p for p in PLATFORMS if p.id == job["platform"]), None)
    if platform is None:
        return None
    for option in platform.tools:
        tid = option.tool_id
        if (tid != job.get("tool") and runners.unavailable_reason(tid) is None
                and tools.installed_path(tid) is not None
                and runners.reads_link(tid, job.get("url", ""))
                # a sound is never asked of a tool that makes none
                and job.get("mode") in runners.CHOICES.get(tid, {})):
            return {"id": tid, "name": tool_name(tid)}
    return None


def download_folder() -> Path:
    return Path(load_settings()["download_folder"])


# The folder last used in a "Save as" or folder window, and the Settings
# folder of that moment: the next window opens there, until Teleloadzai
# closes or the Settings folder changes (the user, 2026-12-22). Never saved.
_last_folder: tuple[Path, str] | None = None


def window_folder() -> Path:
    """Where a "Save as" or folder window opens."""
    if _last_folder and _last_folder[1] == str(download_folder()) and _last_folder[0].is_dir():
        return _last_folder[0]
    return download_folder()


def _folder_used(folder: Path) -> None:
    global _last_folder
    _last_folder = (folder, str(download_folder()))


def record_minutes() -> int:
    """How long a live recording may last. 0 means no limit, at the user's risk."""
    try:
        value = int(load_settings()["record_minutes"])
    except (TypeError, ValueError):
        return 60
    return max(0, min(24 * 60, value))


def max_parallel() -> int:
    try:
        value = int(load_settings()["max_parallel"])
    except (TypeError, ValueError):
        return MAX_PARALLEL_DEFAULT
    return max(1, min(MAX_PARALLEL_LIMIT, value))


# The list survives closing (Phase 2 item 2, 2026-10-24): data/jobs.json,
# in the folder .gitignore already keeps out of git. Loaded by __main__
# AFTER the port is claimed (decision 21), never at import.
QUEUE = Queue(max_parallel, store=DATA_DIR / "jobs.json")
# The end-of-download message asks the setting at the moment it would show,
# so switching it off works at once.
notify.enabled = lambda: load_settings()["notify_done"]
# ...and only once nothing waits or runs: one message for a whole playlist.
notify.busy = lambda: QUEUE.unfinished() > 0
tools.set_preview("yt-dlp", load_settings()["ytdlp_channel"] == "preview")
# The language too, before the kept list is read at start (its sentences are
# ours). A language that cannot be read is said by start_background.
texts.set_language(load_settings()["language"])


# --------------------------------------------------------------------------
# installing a tool, watched from the Tools page
# --------------------------------------------------------------------------

_installs: dict[str, dict] = {}
_installs_lock = threading.Lock()


def _set_install(tool_id: str, **fields) -> None:
    # Washed like its Console line: pip's last words can hold a proxy's
    # "user:pass@" (final hunt, 2026-12-02; decision 37). (Until 2026-12-14
    # a python.org link was kept whole here; no install sentence names one
    # since our own Python came: the link's removal broke every failed
    # install's row, tier A of that day.)
    if isinstance(fields.get("error"), str):
        fields["error"] = cookies.redact(fields["error"])
    with _installs_lock:
        _installs.setdefault(tool_id, {}).update(fields)


def _short_version(text: str) -> str:
    """The page's shortVersion: "0.6.0" out of "0.6.0+df70f0b3…"."""
    number = re.search(r"\d+(?:\.\d+)+", text or "")
    return number.group(0) if number else (text or "")[:24]


def start_install(tool_id: str) -> dict:
    """Install one tool in the background so the window stays alive."""
    with _installs_lock:
        current = _installs.get(tool_id)
        if current and current.get("state") == "running":
            return dict(current)        # a copy: the live one changes while it is sent (round 25)
        _installs[tool_id] = {"state": "running", "stage": tr("starting"),
                              "percent": 0, "error": ""}

    # The Console shows installs and updates too (the user, 2026-10-26): a
    # title line, each step once (never every percent), then the result.
    line_id = f"install-{tool_id}-{next(_read_numbers)}"
    spec = tools.spec(tool_id)
    name = spec.name if spec else tool_id
    said = {"stage": ""}

    def step(stage: str, pct, size: tuple[int, int] = (0, 0)) -> None:
        # The sizes are a download's; every other step clears them.
        _set_install(tool_id, stage=stage, percent=pct, done_bytes=size[0], total_bytes=size[1])
        if stage and stage != said["stage"]:
            said["stage"] = stage
            console.add(line_id, stage[:1].upper() + stage[1:] + "…")

    def work() -> None:
        # An update or a first install: the failure says which (round 9 of the hunt).
        updating = False
        try:
            updating = tools.status(tool_id, check_online=False)["installed"]
            console.add(line_id, tr("Updating {tool}", tool=name) if updating
                        else tr("Installing {tool}", tool=name), "head")
            # Never while this tool downloads (decision 19): it waits, and
            # says so. Its new downloads do not start meanwhile.
            # Held FIRST, then the wait: a Console command checks `held`, so
            # none can start between the wait and the install (hunt,
            # 2026-11-15; the route also checks again after starting).
            QUEUE.hold(tool_id)
            try:
                while QUEUE.busy(tool_id) or commands.busy(tool_id):
                    count = QUEUE.busy(tool_id)
                    _set_install(tool_id, stage=tr_n(
                        count, "waits for {n} download to finish", "waits for {n} downloads to finish")
                        if count else tr("waits for the Console's command to finish"), percent=0)
                    time.sleep(2)
                before = tools.status(tool_id, check_online=False)
                had_ffmpeg = tools.installed_path("ffmpeg") is not None
                tools.install(tool_id, step)
                after = tools.status(tool_id, check_online=False)
            finally:
                QUEUE.release(tool_id)
            # "Updated" only when the version really changed: read from the
            # tool itself, or the release we installed when it prints none.
            old = before["version"] or before["release_installed"]
            new = after["version"] or after["release_installed"]
            changed = old != new
            # Replaced, but its version could not be noted: "did not change"
            # was said of a program that had (audit of 2026-12-22, round 6).
            lost = before["installed"] and not after["version"] and tool_id in tools.unrecorded
            newest = tools.newest_refused.get(tool_id, "")
            # FFmpeg, brought by this install in an older version: its own sentence.
            also = ""
            if tool_id != "ffmpeg" and not had_ffmpeg and tools.newest_refused.get("ffmpeg"):
                also = tr("{tool} installed: {version}. The newest version, {newest}, cannot be installed yet.",
                          tool="FFmpeg", version=_short_version(tools.installed_version("ffmpeg")),
                          newest=_short_version(tools.newest_refused["ffmpeg"]))
                console.add(line_id, also)
            _set_install(tool_id, state="done", stage="done", percent=100,
                         before=old if before["installed"] else "", after=new,
                         unrecorded=lost,
                         # Installed in an older version: the newest could not be (2026-12-28).
                         newest=newest, also=also,
                         changed=(not before["installed"]) or old != new or lost
                         or before["channel"] != after["channel"],
                         switched=before["installed"] and before["channel"] != after["channel"],
                         channel=after["channel"])
            # Our words, the same as the page's (installSentence): "updated"
            # only when the version read really changed. The version as the
            # page shows it: whole, its long code ("0.6.0+df70f0b3…") was
            # washed as a secret, "[hidden] is kept" (2026-12-10).
            old, new = _short_version(old), _short_version(new)
            console.add(line_id, tr("{tool} installed: {version}. The newest version, {newest}, cannot be "
                                    "installed yet.", tool=name, version=new, newest=_short_version(newest))
                        if newest and not before["installed"]
                        else tr("{tool} installed: {version}.", tool=name, version=new)
                        if not before["installed"]
                        else tr("{tool} was updated, but its version number could not be saved. "
                                "The same update may be offered again.", tool=name) if lost
                        else tr("Updated: {before} → {after}.", before=old, after=new) if changed
                        else (tr("Switched to the Preview version: {version}.", version=new)
                              if after["channel"] == "preview"
                              else tr("Switched to the Stable version: {version}.", version=new))
                        if before["channel"] != after["channel"]
                        else tr("The update did not change {tool}: {version} is kept.",
                                tool=name, version=new), "end")
        except tools.InstallError as exc:
            _set_install(tool_id, state="error", error=str(exc), updating=updating)
            console.add(line_id, tr("Failed: {why}", why=exc), "err")
        except Exception as exc:
            _set_install(tool_id, state="error", error=f"{type(exc).__name__}: {exc}", updating=updating)
            console.add(line_id, tr("Failed: {why}", why=f"{type(exc).__name__}: {exc}"), "err")

    threading.Thread(target=work, daemon=True).start()
    with _installs_lock:
        return dict(_installs[tool_id])


def app_busy() -> str:
    """What must end before Teleloadzai closes to update itself, or ""."""
    downloads = QUEUE.unfinished()
    if downloads:
        # Whole sentences: "It {wait}. Then..." cannot be translated well.
        return tr_n(downloads, "Waiting for {n} download to finish. Then {app} closes and opens again.",
                    "Waiting for {n} downloads to finish. Then {app} closes and opens again.")
    with _installs_lock:
        if any(install.get("state") == "running" for install in _installs.values()):
            return tr("Waiting for a program's install to finish. Then {app} closes and opens again.")
    if commands.state()["running"]:
        return tr("Waiting for the Console's command to finish. Then {app} closes and opens again.")
    return ""


def install_progress() -> dict:
    with _installs_lock:
        return {k: dict(v) for k, v in _installs.items()}


# Sites where yt-dlp cannot read a link, so the title comes from the tool that
# downloads it (asked by the user 2026-09-26). Seen, not assumed: Douyin ->
# yt-dlp "Fresh cookies ... are needed" after 7.5 s; Kuaishou -> "Unsupported
# URL". Their own tools answered: 22 s and 12.5 s. Everywhere else yt-dlp
# reads faster and stays (the user's choice, the same day).
_READ_BY_TOOL = ("douyin", "kuaishou")

# Sites where yt-dlp is not a download tool but DOES read the title: the card
# said "no preview" there. Xiaohongshu, 2026-09-26, the user's own note: title
# read in 6.8 s, while XHS-Downloader downloaded it (198 MB, 1280p).
_READ_BY_YTDLP = ("xiaohongshu",)
# Except on this address: yt-dlp gets the log-in page there ("Unsupported
# URL", 2026-12-23), and the card said "nothing it can download" beside a
# Download that works. No title is read; the file has the post's own name.
_NO_TITLE_HOSTS = ("rednote.com",)


def _no_title(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    return any(host == h or host.endswith("." + h) for h in _NO_TITLE_HOSTS)


_read_numbers = itertools.count(1)


def _console_read(read_id: str, answer: dict) -> None:
    """How a title read by the site's own tool ended, in the Console: the
    title or the error (its first line is written as the read starts)."""
    if answer.get("error"):
        console.add(read_id, tr("Could not read the title: {why}", why=answer["error"]), "err")
    else:
        console.add(read_id, tr("Title: {title}", title=answer["title"]) if answer.get("title")
                    else tr("No title in the answer."), "end")


_pictures_folder: Path | None = None      # where the last cover was taken


def _pictures_start() -> Path:
    """Where a picture window opens (a cover, the theme's own picture)."""
    start = _pictures_folder or Path.home() / "Pictures"
    return start if start.is_dir() else download_folder()


def _pick_picture() -> tuple[dict, int]:
    global _pictures_folder
    try:
        chosen = dialogs.open_file(tr("Choose the cover picture"), _pictures_start(), "picture")
    except dialogs.DialogError as problem:
        return {"error": str(problem)}, 500
    if chosen is None:
        return {"cancelled": True}, 200
    _pictures_folder = chosen.parent
    try:
        small = runners.cover_jpeg(chosen, side=160)
    except runners.RunnerError as problem:
        return {"error": tr("“{name}” cannot be a cover: {why}", name=chosen.name, why=problem)}, 400
    except OSError as problem:
        return {"error": tr("“{name}” cannot be a cover: {why}", name=chosen.name,
                            why=problem.strerror or problem)}, 400
    return {"path": str(chosen), "name": chosen.name,
            "preview": "data:image/jpeg;base64," + base64.b64encode(small).decode("ascii")}, 200


def tool_probe(platform_id: str, url: str) -> dict:
    """The card's title, picture and length, read by the site's own tool."""
    cookies_on = bool(load_settings()["cookies_enabled"])
    if platform_id == "douyin":
        server, name = toolservers.TIKTOK, "TikTokDownloader"
        read = lambda: toolservers.detail(url, True, cookies.header_for("douyin.com", cookies_on))
        fields = ("desc", "nickname", "static_cover")
    else:
        server, name = toolservers.KS, "KS-Downloader"
        read = lambda: toolservers.ks_detail(url, cookies.header_for("kuaishou.com", cookies_on))
        fields = ("caption", "name", "coverUrl")
    try:
        server.start()
        try:
            data = read()
        finally:
            server.release()      # its door is 0.0.0.0: open only while used
    except Exception as exc:
        said = cookies.redact(str(exc))
        return {"error": said, "kind": "probe_failed",
                "explain": explain.explain(said, server.tool_id),
                "from_tool": explain.said_by_tool(exc)}
    seconds = None
    try:                          # both say "00:04:46"
        h, m, s = (int(x) for x in str(data.get("duration", "")).split(":"))
        seconds = h * 3600 + m * 60 + s
    except ValueError:
        pass
    title, uploader, picture = (data.get(f) or "" for f in fields)
    return {"title": title, "uploader": uploader, "artist": uploader, "duration": seconds,
            "thumbnail": picture, "extractor": name, "is_playlist": False, "entries": 0}


# --------------------------------------------------------------------------
# JSON shapes
# --------------------------------------------------------------------------

def _lock_note(platform, tool_id: str, cookies_on: bool, site_logged_in: bool) -> str:
    """Why the sizes above this program's top are locked on the card, or ""
    when nothing is (the user, 2026-11-16: shown grey, with the log-in that
    unlocks them). yutto without a log-in gives 480p (runners.TOP_WITHOUT_LOGIN)."""
    top = runners.top_height(tool_id, site_logged_in)
    if not top:
        return ""
    if login.site_state(platform.id) == "logged_in" and not cookies_on:
        return tr("Above {size}p, {tool} needs your log-in: "
                  "turn on “Use my log-ins” on the Sites page.", size=top, tool=tool_name(tool_id))
    return tr("Above {size}p, {tool} needs your {site} log-in. Log in on the Sites page.",
              size=top, tool=tool_name(tool_id), site=tr(platform.name))


def links_help() -> dict:
    """The help page "Which links work": every site and the forms of its links
    (platforms.py), a site whose every program fails now said with it, and the
    sites that never work."""
    rows = []
    for p in (*PLATFORMS, STREAM):
        if not p.is_supported:
            continue
        fails = [needs.fails_note(p.id, option.tool_id) for option in p.tools]
        rows.append({"id": p.id, "name": tr(p.name), "links": list(p.links),
                     "note": tr(p.links_note) if p.links_note else "",
                     "fails": fails[0] if all(fails) else ""})
        guide = GUIDES.get(p.id)
        if guide:
            rows[-1]["guide"] = {"open": tr(guide.open), "must": list(guide.must), "bar": guide.bar,
                                 "share": guide.share, "app": guide.app, "avoid": tr(guide.avoid),
                                 "all_of_it": guide.all_of_it}
    return {"sites": rows, "never": [tr(p.name) for p in PLATFORMS if not p.is_supported]}


def detection_json(result: Detection) -> dict:
    platform = result.platform
    # The user's saved choice first: the page picks the first one.
    offered = usable_tools(platform, result.final_url)
    cookies_on = bool(load_settings()["cookies_enabled"])
    site_logged_in = login.logged_in(platform.id, cookies_on)
    blocked = [
        {"name": tool_name(o.tool_id), "why": runners.unavailable_reason(o.tool_id)}
        for o in platform.tools if runners.unavailable_reason(o.tool_id) is not None
    ]

    # A platform whose tools all exist but none of which we can drive is not
    # "supported": saying so would promise a download we cannot make.
    note = tr(platform.note) if platform.note else ""
    if platform.tools and not offered:
        note = (note + " " if note else "") + " · ".join(
            f"{b['name']}: {b['why']}" for b in blocked)

    return {
        # A brand's name is never translated; these two are words.
        "platform": tr(platform.name),
        "platform_id": platform.id,
        "supported": bool(offered),
        "note": note,
        "blocked": blocked,
        # Who reads the title for the card: yt-dlp where it is one of the
        # site's tools, the site's own tool on Douyin and Kuaishou, nobody
        # elsewhere (Xiaohongshu: not tested).
        "read_by": ({"id": "yt-dlp", "name": "yt-dlp"}
                    if any(o.tool_id == "yt-dlp" for o in offered)
                    or (platform.id in _READ_BY_YTDLP and not _no_title(result.final_url))
                    else {"id": offered[0].tool_id, "name": tool_name(offered[0].tool_id)}
                    if offered and platform.id in _READ_BY_TOOL else None),
        "final_url": result.final_url,
        "was_shortened": result.was_shortened,
        "redirect_error": result.redirect_error,
        # FFmpeg is every download's base (decision 28): missing, the card
        # offers it like a missing tool -- never a Download that must fail.
        "ffmpeg_missing": tools.installed_path("ffmpeg") is None,
        # Sizes from memory: GitHub slow or blocked held the card for up to
        # 20 s per program (hunt of 2026-12-23). It is asked in the background.
        "ffmpeg_size": (tools.latest_release("ffmpeg", memory_only=True).get("size", 0)
                        if tools.installed_path("ffmpeg") is None else 0),
        "tools": [
            {
                "id": option.tool_id,
                "name": tool_name(option.tool_id),
                "why": tr(option.why) if option.why else "",
                # So the window can offer to install it instead of refusing
                # (decision 6). Never a dead end.
                "installed": tools.installed_path(option.tool_id) is not None,
                "size": tools.latest_release(option.tool_id, memory_only=True).get("size", 0),
                "needs_python": bool(getattr(tools.spec(option.tool_id), "needs_python", False)),
                # A log-in or a visit this tool needs here, said BEFORE the
                # download (the 2026-09-26 audit). None when nothing is proven.
                "need": login.need(platform.id, option.tool_id, cookies_on),
                # Used only once the site refused this link for want of a
                # log-in, where nothing is needed normally (YouTube).
                "if_refused": login.if_refused(platform.id, cookies_on),
                # The buttons the window may show for this tool, and no other.
                "choices": runners.CHOICES.get(option.tool_id, {"mp4": ""}),
                # It records this link up to a time limit: the card's line.
                "limit": runners.takes_limit(option.tool_id, result.final_url),
                # The highest height it can give NOW (yutto: 480 without a
                # log-in), 0 for no limit known: the Quality list stops there.
                "top": runners.top_height(option.tool_id, site_logged_in),
                # What a log-in does not unlock here, from the reviewed
                # quality check, with its date ("" for nothing known).
                "quality_note": needs.quality_note(platform.id, option.tool_id) if platform else "",
                # The reviewed download test saw it fail here: a warning sign
                # on its button, never a block (the user, 2026-11-16).
                "fails_note": needs.fails_note(platform.id, option.tool_id),
                # On some days only: the wave sign, not the triangle (2027-01-01).
                "unstable": needs.unstable(platform.id, option.tool_id),
                # Why the sizes above `top` are locked (grey, not selectable).
                "lock_note": _lock_note(platform, option.tool_id, cookies_on, site_logged_in),
                # Formats where it names the file itself: asked a folder.
                "names_itself": list(runners.NAMES_ITSELF.get(option.tool_id, ())),
            }
            for option in offered
        ],
    }


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    server_version = f"{APP_NAME}/{APP_VERSION}"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):      # keep the console quiet
        pass

    # -- helpers -----------------------------------------------------------

    def _send(self, body: bytes, content_type: str, status: int = 200) -> None:
        self._answered = True
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, payload: dict, status: int = 200) -> None:
        self._send(json.dumps(payload).encode("utf-8"), "application/json; charset=utf-8", status)

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return {}
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except Exception:
            return {}

    def _drop_body(self) -> None:
        """Take a refused request's body off the line, unread. Left there,
        Windows cut the connection before our answer arrived (26 of 3,000
        refusals, 2026-12-23). Never more than 64 KB or one second."""
        end = time.monotonic() + 1
        try:
            left = min(int(self.headers.get("Content-Length") or 0), 65536)
            while left > 0 and (wait := end - time.monotonic()) > 0:
                self.connection.settimeout(wait)
                got = self.rfile.read1(left)
                if not got:
                    break
                left -= len(got)
            self.connection.settimeout(1)       # for the answer
        except (OSError, ValueError):
            pass                # not sent, or not a number: refused all the same

    def _asked_here(self) -> bool:
        return (self.headers.get("Host") or "").split(":")[0] in ("127.0.0.1", "localhost")

    def _authorised(self) -> bool:
        """Local host + secret token. Blocks other pages and DNS rebinding."""
        return self._asked_here() and secrets.compare_digest(self.headers.get("X-App-Token", ""), TOKEN)

    # -- routes ------------------------------------------------------------

    def do_GET(self) -> None:
        """Every request gets an answer, as do_POST: an error in a GET route
        (the Programs list, the downloads) closed the connection with none,
        and the page stayed stale with no word (silent-failure hunt, 2026-11-22)."""
        self._answered = False
        try:
            # The page itself holds the token: another website's name pointed at
            # this PC got it (the grids, 2026-12-23; the API refused it already).
            if self._asked_here():
                self._do_get()
            else:
                self._json({"error": "forbidden"}, 403)
        except (BrokenPipeError, ConnectionError):
            pass                # the page went away: nobody to tell
        except Exception as problem:
            traceback.print_exc()
            if not self._answered:
                words = cookies.redact(str(problem))[:300]
                self._json({"error": tr("{app} hit an unexpected problem ({kind}: {words}).",
                                        kind=type(problem).__name__, words=words)}, 500)

    def _do_get(self) -> None:
        path = urlsplit(self.path).path

        if path == "/":
            page = (WEB_DIR / "index.html").read_text(encoding="utf-8")
            # The app name lives only in config.py (decision 1), so it is
            # injected here instead of being written inside the page.
            # A first start opens ON the setup window: written in the page, so
            # it is the first thing drawn. Asked by the page, the main page
            # showed first, 5 to 10 s from a slow USB key (the user, 2026-12-24).
            card = "card=update" in urlsplit(self.path).query
            first = not card and (SETUP_ONLY or not load_settings()["sites_asked"])
            page = (page.replace("__APP_BODY__", "setup" if first else "")
                    .replace("__APP_SHOWING__", "setup" if first else "main")
                    .replace("__APP_TOKEN__", TOKEN).replace("__APP_NAME__", APP_NAME)
                    .replace("__APP_VERSION__", APP_VERSION)
                    .replace("__APP_REPO__", APP_REPO)
                    .replace("__APP_THEME__", json.dumps(themes.at_start(load_settings())).replace("<", "\\u003c")))
            # The texts last: a translation is data, never read for the
            # names above. Every "<" is written <, so no text can end
            # the script ("</script>") or open a comment ("<!--").
            problem = texts.set_language(load_settings()["language"])
            if problem:
                console.add("texts", problem, "err")
            page = page.replace("__APP_TEXTS__", json.dumps(texts.page_table(), ensure_ascii=False)
                                .replace("<", "\\u003c"))
            self._send(page.encode("utf-8"), "text/html; charset=utf-8")
            return

        # The programs' own logos (web/logos/, each with its licence in
        # LICENCES.md; the user's choice, 2026-11-27): only these exact names,
        # never a path the request builds.
        if path.startswith("/logos/") and path[len("/logos/"):] in _LOGO_FILES:
            name = path[len("/logos/"):]
            self._send((WEB_DIR / "logos" / name).read_bytes(), _LOGO_FILES[name])
            return

        # The theme's ready-made pictures, the same way (web/pictures/).
        if path.startswith("/pictures/") and path[len("/pictures/"):] in themes.FILES:
            name = path[len("/pictures/"):]
            self._send((WEB_DIR / "pictures" / name).read_bytes(), themes.FILES[name])
            return

        if path.startswith("/api/"):
            if not self._authorised():
                self._json({"error": "not allowed"}, 403)
                return

            if path == "/api/theme/picture":
                # The user's own picture: only with the token, never to
                # another page open in the user's browser.
                found = themes.read((parse_qs(urlsplit(self.path).query).get("file") or [""])[0])
                if found is None:
                    self._json({"error": "not there"}, 404)
                else:
                    self._send(*found)
                return

            if path == "/api/settings":
                settings = load_settings()
                # Not one of the settings: never saved back with them.
                self._json({**settings, "load_problem": settings_problem} if settings_problem else settings)
                return

            if path == "/api/cookies":
                self._json({
                    "cookies": cookies.state(load_settings()["cookies_enabled"]),
                    "login_platforms": login.choices(),
                    # Why the in-app log-in cannot run, when it cannot. Said,
                    # not hidden behind a button that does nothing.
                    "login_blocked": login.unavailable_reason(),
                    # What each site needs per program, last seen (needs.py).
                    "needs": needs.all_needs(),
                })
                return

            if path == "/api/tool-choices":
                self._json({"sites": tool_choices()})
                return

            if path == "/api/setup":
                # The setup window (2026-12-14): every site the installer can
                # serve, with ALL its programs (setup_tools' rule, the user's
                # "include the second choice"), each saying whether it is here
                # and whether it is a Python program (our Python comes with it).
                from . import setup_tools
                installed: dict[str, bool] = {}

                def program(tool_id: str) -> dict:
                    spec = tools.spec(tool_id)
                    if tool_id not in installed:
                        installed[tool_id] = tools.installed_path(tool_id) is not None
                    return {"id": tool_id, "name": spec.name if spec else tool_id,
                            "installed": installed[tool_id],
                            "needs_python": bool(spec and spec.needs_python)}
                rows = [{"id": site_id, "name": tr(name),
                         "tools": [program(t) for t in setup_tools.tools_for([site_id])[0]]}
                        for site_id, name in setup_tools.installer_sites()]
                ffmpeg = tools.spec("ffmpeg")
                self._json({"sites": rows, "only": bool(SETUP_ONLY),
                            "python": bool(tools.find_python()),
                            "ffmpeg": {"name": ffmpeg.name if ffmpeg else "FFmpeg",
                                       "installed": tools.installed_path("ffmpeg") is not None}})
                return

            if path == "/api/sites":
                # The empty main screen said nothing about which sites work
                # (review of 2026-09-27). Counted from the table, never
                # written by hand.
                self._json({"sites": [tr(p.name) for p in PLATFORMS
                                      if p.is_supported and p.domains]})
                return

            if path == "/api/links":
                self._json(links_help())
                return

            if path == "/api/qualities":
                self._json({
                    "formats": formats.for_page(),
                    "mp3": list(ytdlp.AUDIO_QUALITIES),
                    "mp4": list(ytdlp.VIDEO_QUALITIES),
                })
                return

            if path == "/api/app":
                # Teleloadzai's own new version (appupdate.py): from memory,
                # GitHub asked in the background when its 6 hours have passed.
                appupdate.look_soon()
                self._json(appupdate.status(load_settings()["app_skip"]))
                return

            if path == "/api/console":
                # The Console page (2026-10-25): the lines since `since`, and
                # what runs now, for its state line. Washed when kept.
                try:
                    start = int(parse_qs(urlsplit(self.path).query).get("since", ["0"])[0])
                except ValueError:
                    start = 0
                lines, upto = console.since(start)
                running = [{"title": j["title"] or j["url"], "tool": tool_name(j["tool"])}
                           for j in QUEUE.all() if j["state"] == "running"]
                self._json({"lines": lines, "next": upto, "running": running,
                            "command": commands.state()})
                return

            if path == "/api/console/tools":
                # The command box's list: the tools it can run now (decision 42).
                self._json({"tools": commands.available()})
                return

            if path == "/api/jobs":
                jobs = QUEUE.all()
                for job in jobs:
                    job["other_tool"] = other_tool(job)
                    # Said with its real name: rows read "Update
                    # tiktokdownloader" (review of 2026-09-28).
                    job["tool_name"] = tool_name(job["tool"])
                self._json({"jobs": jobs, "load_problem": QUEUE.load_problem,
                            "save_problem": QUEUE.save_problem})
                return

            if path == "/api/tools":
                # The sign list from GitHub, with the update check: in the
                # background, at most every 6 hours (signs.py).
                signs.refresh_soon()
                # At once, from memory; GitHub is asked in the background when
                # its 6 hours have passed, and the page asks again while
                # "checking" (decision 8: never blocking -- the list waited for
                # 9 GitHub answers in a row, the user, 2026-12-14).
                rows = tools.status_all("memory")
                if any(row.get("due") for row in rows):
                    tools.refresh_in_background()
                self._json({
                    "tools": rows,
                    "python": tools.python_state(),
                    "progress": install_progress(),
                    "checking": tools.refreshing(),
                })
                return

            if path == "/api/signs":
                # What changed in the sign list since the user's last OK (model
                # A, 2026-11-20); asking also fetches it when due (signs.py).
                signs.refresh_soon()
                # Why the last fetch failed, for the Sites page (round 17).
                self._json({**signs.changes(), "problem": signs._state.get("problem", "")})
                return

            if path == "/api/tools/progress":
                self._json({"progress": install_progress()})
                return

        self._json({"error": "not found"}, 404)

    def do_POST(self) -> None:
        """Every request gets an answer. An unexpected error used to close
        the connection with none, and the button pressed did nothing, with
        no word (decision 34; hunt of 2026-10-31: a damaged cookie store
        under "Import")."""
        self._answered = False
        try:
            self._do_post()
        except (BrokenPipeError, ConnectionError):
            pass                # the page went away: nobody to tell
        except Exception as problem:
            traceback.print_exc()
            if not self._answered:
                words = cookies.redact(str(problem))[:300]
                self._json({"error": tr("{app} hit an unexpected problem ({kind}: {words}).",
                                        kind=type(problem).__name__, words=words)}, 500)

    def _do_post(self) -> None:
        path = urlsplit(self.path).path
        if not path.startswith("/api/") or not self._authorised():
            # Its body is never used: the connection is closed, or those bytes
            # began the next request on it ('{"asked":false}GET' -> 501), and
            # a tab holding an old token showed an empty list (2026-10-31).
            self.close_connection = True
            self._drop_body()
            self._json({"error": "not allowed"}, 403)
            return

        body = self._body()

        if path == "/api/detect":
            url = (body.get("url") or "").strip()
            if not url:
                self._json({"error": "no link"}, 400)
                return
            self._json(detection_json(detect(url)))
            return

        if path == "/api/probe":
            url = (body.get("url") or "").strip()
            platform_id = detect(url).platform.id
            # The Console shows title reads too, not only downloads (the
            # user, 2026-10-26): a failed read kept only one line on the card.
            read_id = f"read-{next(_read_numbers)}"
            if platform_id in _READ_BY_TOOL:
                # The line first, as for yt-dlp: these reads take 12-22 s,
                # and the Console said nothing until the end (grids of
                # 2026-10-26).
                name = "TikTokDownloader" if platform_id == "douyin" else "KS-Downloader"
                console.add(read_id, tr("Reading the title · {tool} · {link}", tool=name, link=url), "head")
                answer = tool_probe(platform_id, url)
                _console_read(read_id, answer)
                self._json(answer)
                return
            console.add(read_id, tr("Reading the title · {tool} · {link}", tool="yt-dlp", link=url), "head")
            try:
                # A private post has no readable title without the cookies,
                # and the window would show "(no title)" with no reason why.
                # A copy of the cookie file, like every run: yt-dlp writes
                # its jar back when it exits (cookies.for_one_run).
                with cookies.for_one_run(cookies.path_for(
                        "yt-dlp", load_settings()["cookies_enabled"])) as run_cookies:
                    # Kept for its download, which then starts in about 1 s
                    # instead of reading the link again (ytdlp._keep_read).
                    info = ytdlp.probe(url, cookie_file=run_cookies,
                                       keep_key=(run_cookies is not None, login.site_state(platform_id)),
                                       # A row of the several-videos card is one
                                       # part already: no list of its parts.
                                       list_parts=not body.get("row"))
            except ytdlp.ToolMissing as exc:
                console.add(read_id, tr("Could not read the title: {why}", why=exc), "err")
                self._json({"error": str(exc), "kind": "tool_missing"})
                return
            except Exception as exc:
                said = cookies.redact(str(exc))
                console.add(read_id, tr("Could not read the title: {why}", why=said), "err")
                self._json({"error": said, "kind": "probe_failed",
                            "explain": explain.explain(said, "yt-dlp"),
                            "from_tool": explain.said_by_tool(exc)})
                return
            console.add(read_id, tr("Title: {title}", title=info.title) if info.title
                        else tr("No title in the answer."), "end")
            self._json({
                "title": info.title, "uploader": info.uploader, "artist": info.artist,
                "duration": info.duration, "thumbnail": info.thumbnail,
                "extractor": info.extractor, "is_playlist": info.is_playlist,
                "entries": info.entries, "max_height": info.max_height,
                "heights": list(info.heights),
                "items": [{"url": u, "title": t, "duration": d} for u, t, d in info.items],
                "subtitles": [{"code": c, "name": n, "auto": a} for c, n, a in info.subtitles],
                "language": info.language, "live": info.live,
                "part_of": list(info.part_of) if info.part_of else None,
                "parts_problem": cookies.redact(info.parts_problem),
            })
            return

        if path == "/api/tools/install":
            tool_id = (body.get("id") or "").strip()
            if tools.spec(tool_id) is None:
                self._json({"error": "unknown tool"}, 400)
                return
            self._json(start_install(tool_id))
            return

        if path == "/api/tools/remove":
            tool_id = (body.get("id") or "").strip()
            # Never under a running download, as Install and Update wait for
            # one: gallery-dl's files went from under it (round 5 of the hunt,
            # 2026-11-22). The page says "Close any download that uses it".
            # ...nor under a Console command, nor during its own install or
            # update -- the checks Install itself makes (round 6 of the hunt).
            with _installs_lock:     # an install just started holds its tool a moment later (round 7)
                installing = _installs.get(tool_id, {}).get("state") == "running"
            busy = ("downloading" if QUEUE.busy(tool_id) else "console" if commands.busy(tool_id)
                    else "updating" if QUEUE.held(tool_id) or installing else "")
            if busy:
                self._json({"removed": False, "busy": busy, "tool": tools.status(tool_id)})
                return
            removed = tools.remove(tool_id)
            with _installs_lock:
                _installs.pop(tool_id, None)
            self._json({"removed": removed, "tool": tools.status(tool_id)})
            return

        if path == "/api/tools/check":
            # After a failed download: is there a fix? GitHub is asked at
            # once if the last answer is over an hour old (decision 18).
            tool_id = (body.get("id") or "").strip()
            if tools.spec(tool_id) is None:
                self._json({"error": "unknown tool"}, 400)
                return
            checked = tools.latest_release(tool_id, max_age_hours=1)
            status = tools.status(tool_id)
            # The check's own problem is passed on: thrown away, the row went
            # on saying "already the newest version" from an answer hours old
            # that this check failed to renew (round 14 of the hunt).
            problem = checked.get("stale") or checked.get("error") or ""
            if problem:
                status = {**status, "stale": problem}
            self._json({"tool": status})
            return

        if path == "/api/signs/seen":
            shown = body.get("date")
            why = signs.mark_seen(shown if isinstance(shown, str) else None)
            if why == "changed":        # a newer list arrived while the box was up (round 17)
                self._json({"ok": False, "changed": True,
                            "error": tr("The list of warnings changed while you looked: here is the new one.")})
                return
            self._json({"ok": not why, "error": tr("Not saved: {why}.", why=why) if why else ""})
            return

        if path == "/api/tools/refresh":
            # What GitHub refused is said: status_all() below reads the cache,
            # and offline the old versions came back as if new (silent-
            # failure hunt, 2026-11-22).
            refused = ""
            for tool in tools.SPECS:
                answer = tools.latest_release(tool.id, force=True)
                error = answer.get("error", "")
                # Any reason, not only "cannot reach": a refusal, an answer
                # not read, a release with no Windows file (round 38).
                refused = refused or answer.get("stale", "") or error
            self._json({"tools": tools.status_all(), "python": tools.python_state(),
                        "github_problem": refused})
            return

        if path == "/api/save-as":
            # The "Save as" window. It runs when the job is ADDED, never when
            # it starts, so a queue left alone never blocks on a dialog.
            mode = body.get("mode") or "mp4"
            ending = formats.ending(mode, formats.clean(mode, body.get("format")) or "")
            try:
                chosen = dialogs.save_file(body.get("suggested") or "", ending, window_folder(),
                                           taken=QUEUE.targets_in_use())
            except dialogs.DialogError as problem:
                # Not a cancel. Until 2026-09-22 these looked identical.
                self._json({"error": str(problem)}, 500)
                return
            if chosen is not None:
                _folder_used(chosen.parent)
            self._json({"cancelled": True} if chosen is None else {"path": str(chosen)})
            return

        if path == "/api/app/update":
            self._json(appupdate.start(app_busy))
            return

        if path == "/api/app/check":
            appupdate.check()
            self._json(appupdate.status(load_settings()["app_skip"]))
            return

        if path == "/api/app/cancel":
            self._json({"ok": appupdate.cancel()})
            return

        if path == "/api/app/card":
            try:
                opened = appupdate.show_card()
            except Exception as problem:        # no second window here: the page draws it
                appupdate.make_card, opened = None, False
                console.add("app", f"{APP_NAME}: {type(problem).__name__}: {cookies.redact(str(problem))}", "err")
            self._json({"opened": opened})
            return

        if path == "/api/app/later":
            appupdate.put_off()
            self._json({"ok": True})
            return

        if path == "/api/setup/finish":
            # Install done or Skip: never asked again. In the installer's
            # window (`--setup`), the window then closes and the installer
            # goes on to its last page.
            settings = load_settings()
            settings["sites_asked"] = True
            try:
                saved = save_settings(settings)
            except OSError:         # Windows refused: said by the page
                saved = False
            self._json({"ok": True, "saved": saved, "closing": bool(SETUP_ONLY)})
            if SETUP_ONLY and on_setup_finished:
                threading.Timer(0.4, on_setup_finished).start()    # after this answer has left
            return

        if path == "/api/download":
            # "Read the link again" on a failed row (the user, 2026-10-26):
            # the card's Download takes that row's place, like Retry -- only
            # while the row is still there and still failed; else a new row.
            replace = (body.get("replace") or "").strip()
            old = QUEUE.get(replace) if replace else None
            if not str(body.get("url") or "").strip():      # an empty row could only fail (2026-12-23)
                self._json({"error": "no link"}, 400)
                return
            answer, status = queue_download(
                replace=replace if old is not None and old.state == ERROR and not _has_recording(old) else "",
                url=(body.get("url") or "").strip(),
                mode=body.get("mode") or "mp4", fmt=str(body.get("format") or ""),
                quality=str(body.get("quality") or "best"),
                title=body.get("title") or "",
                target=(body.get("target") or "").strip(),
                tool=(body.get("tool") or "yt-dlp").strip(),
                platform=(body.get("platform") or "").strip(),
                folder=(body.get("folder") or "").strip(),
                subs=str(body.get("subs") or ""),
                sub_lang=str(body.get("sub_lang") or ""),
                cover=str(body.get("cover") or ""), cover_file=str(body.get("cover_file") or ""),
                artist=body.get("artist"),
                # A playlist's titles as the card read them: each video is
                # listed on its row from the start (2026-10-31). Text only.
                items=[str(t) for t in body["items"]]
                      if isinstance(body.get("items"), list) else None,
                # A playlist's video: which playlist, its name, its place
                # (one row per video, 2026-11-01).
                group=(str(body["group"])[:64], str(body.get("group_title") or "")[:300],
                       int(body.get("group_index") or 0))
                      if body.get("group") and str(body.get("group_index") or "0").isdigit() else None,
            )
            if old is not None and _has_recording(old) and not answer.get("error"):
                QUEUE.keep_as_recorded(old.id)
            self._json(answer, status)
            return

        if path == "/api/clipboard":
            # Only links come back (clipboard_links). "asked" = the Paste
            # button: it works even with the switch off; the window coming to
            # the front only when the user left the switch on.
            # Each NEW copy is taken once ("seen" = the count of the last one),
            # and only with our window in front (the user, 2026-12-23: "sometimes
            # it works sometimes no" -- only a return to the window was looked at).
            count = clipboard_count()       # before the text: a copy made meanwhile is seen next time
            if body.get("ours"):            # copied or pasted in this window: nothing to offer
                self._json({"links": [], "count": count})
                return
            if not body.get("asked"):
                if not count or count == body.get("seen") or not load_settings()["use_clipboard"]:
                    self._json({"links": [], "count": count})
                    return
                # In a browser tab (development) only the page can tell.
                in_tab = login.unavailable_reason() is not None
                if not (body.get("focused") if in_tab else notify.window_in_front()):
                    self._json({"links": [], "waiting": True, "count": count})
                    return
            try:
                self._json({"links": clipboard_links(bool(body.get("asked"))), "count": count})
            except OSError as problem:
                self._json({"links": [], "error": tr("The clipboard could not be read: {why}.", why=problem)})
            return

        if path == "/api/console/clear":
            console.clear()
            self._json({"ok": True})
            return

        if path == "/api/console/run":
            # One of our tools with the user's own arguments (decision 42):
            # no shell, split in commands.split, run in the download folder.
            tool_id = str(body.get("tool") or "")
            typed = str(body.get("args") or "")
            busy_words = tr("This program is being updated. Run the command when it is done.")
            if len(typed) > 8000:
                # Cut, it would run a different command than the one typed.
                self._json({"error": tr("This command is too long (8,000 characters at most).")}, 400)
                return
            if QUEUE.held(tool_id):
                self._json({"error": busy_words}, 400)
                return
            try:
                commands.run(tool_id, typed, download_folder())
            except commands.CommandError as problem:
                self._json({"error": str(problem)}, 400)
                return
            # An update that began in the instant between the check and the
            # start: the command gives way (the update holds first, then
            # waits for commands -- hunt, 2026-11-15).
            if QUEUE.held(tool_id):
                commands.stop()
                self._json({"error": busy_words}, 400)
                return
            self._json({"ok": True, "command": commands.state()})
            return

        if path == "/api/console/stop":
            self._json({"stopped": commands.stop()})
            return

        if path == "/api/console/note":
            # What the page itself said at the bottom of the window, so it
            # stays readable after it fades (the user, 2026-10-26). Washed by
            # console.add like every line; one line, 500 characters at most.
            text = " ".join(str(body.get("text") or "").split())[:500]
            if text:
                console.add("app", f"{APP_NAME}: {text}", "note")
            self._json({"ok": True})
            return

        if path == "/api/console/save":
            # "Save as file": the Windows window, then the lines the SERVER
            # kept (already washed) -- never text the page sends.
            if not console.since(0)[0]:
                # After Clear: a blank file and "Saved" (round 35 of the hunt).
                self._json({"error": tr("the Console is empty, so there is nothing to save")}, 400)
                return
            try:
                chosen = dialogs.save_file(tr("{app} console"), "txt", download_folder())
            except dialogs.DialogError as problem:
                self._json({"error": str(problem)}, 500)
                return
            if chosen is None:
                self._json({"cancelled": True})
                return
            lines, _ = console.since(0)
            text = "\n".join(time.strftime("%H:%M:%S", time.localtime(l["at"])) + "  " + l["text"]
                             for l in lines)
            try:
                chosen.write_text(text + "\n", encoding="utf-8")
            except OSError as problem:
                self._json({"error": tr("Windows could not write the file: {why}", why=problem)}, 500)
                return
            self._json({"path": str(chosen), "lines": len(lines)})
            return

        if path == "/api/pick-folder":
            # One folder for several links: the Windows window, and the answer
            # -- the Settings folder is NOT changed (Browse… does that).
            try:
                chosen = dialogs.pick_folder(window_folder())
            except dialogs.DialogError as problem:
                self._json({"error": str(problem)}, 500)
                return
            if chosen is not None:
                _folder_used(chosen)
            self._json({"cancelled": True} if chosen is None else {"folder": str(chosen)})
            return

        if path == "/api/pick-picture":
            # An MP3's own cover: the Windows window, then the picture as it
            # will look, small. Read here, so a file that is no picture is
            # said now, not after the download.
            self._json(*_pick_picture())
            return

        if path.startswith("/api/job/") and path.endswith("/switch"):
            # "Try with <another tool>" on a failed job (decision 15). It goes
            # through queue_download like a new download, because the cookie
            # road depends on the tool: yt-dlp takes a FILE, TikTokDownloader
            # a header. Copying the old job's cookie fields would hand the new
            # tool the wrong kind.
            old = QUEUE.get(path[len("/api/job/"):-len("/switch")])
            if old is None:
                self._json({"error": tr("that download no longer exists")}, 404)
                return
            answer, status = queue_download(
                url=old.url, mode=old.mode, fmt=old.fmt, quality=old.quality, title=old.title,
                target=_retry_target(old), tool=(body.get("tool") or "").strip(),
                platform=old.platform, replace="" if _has_recording(old) else old.id, folder=_retry_folder(old),
                subs=old.subs, sub_lang=old.sub_lang,
                cover=old.cover, cover_file=old.cover_file, artist=old.artist,
            )
            if _has_recording(old) and not answer.get("error"):
                QUEUE.keep_as_recorded(old.id)
            self._json(_folder_note(old, answer), status)
            return

        if path.startswith("/api/job/") and path.endswith("/cancel"):
            job_id = path[len("/api/job/"):-len("/cancel")]
            self._json({"cancelled": QUEUE.cancel(job_id)})
            return

        if path.startswith("/api/job/") and path.endswith("/remove"):
            job_id = path[len("/api/job/"):-len("/remove")]
            self._json({"removed": QUEUE.remove(job_id)})
            return

        if path.startswith("/api/job/") and path.endswith(("/open", "/reveal")):
            # Only a file this job itself saved -- never a path the page
            # sends, or any web page could make us open anything.
            job_id, _, action = path[len("/api/job/"):].rpartition("/")
            job = QUEUE.get(job_id)
            saved = [Path(f) for f in (job.files if job else []) if Path(f).is_file()]
            # A subtitle file never stands in for its video: the video
            # deleted, Open opened the .srt in Notepad with no word (round 54).
            if job and any(Path(f).suffix.lower() not in _SUBTITLE_ENDINGS for f in job.files):
                saved = [f for f in saved if f.suffix.lower() not in _SUBTITLE_ENDINGS]
            # A failed row with no file shows its unfinished pieces -- only
            # in the folder, never opened (they are half a video).
            if not saved and job and action == "reveal" and job.state == ERROR:
                saved = [Path(p) for p in job.pieces if Path(p).is_file()]
            if not saved:
                self._json({"error": tr("The file is no longer where it was saved: "
                                        "it may have been moved or deleted.")}, 404)
                return
            try:
                if action == "open":
                    os.startfile(saved[0])          # the program Windows uses for it
                else:
                    # One string, the path in its own quotes: as a list item
                    # the whole "/select,C:\Users\WINDOWS 10\..." got quoted,
                    # and Explorer opened Documents instead (seen 2026-09-26).
                    # A Windows path cannot contain a quote.
                    subprocess.Popen(f'explorer /select,"{saved[0]}"')
            except OSError as problem:
                self._json({"error": tr("Windows could not open it: {why}", why=problem)}, 500)
                return
            self._json({"ok": True})
            return

        if path.startswith("/api/job/") and path.endswith("/retry"):
            # Retry and "Download again" take the failed row's place instead
            # of stacking a new row under it (asked 2026-09-23).
            old = QUEUE.get(path[len("/api/job/"):-len("/retry")])
            if old is None:
                self._json({"error": tr("that download no longer exists")}, 404)
                return
            # A stopped or interrupted live row that kept a recording: "Record
            # again" / Continue get a row of their own. Replaced, a failed try
            # (the stream had ended) left no pointer to the first recording
            # (round 40 of the hunt).
            # ...or whose recording is a .part Windows would not rename (its
            # row names it on the error line, files empty): replaced, that
            # sentence went with the row (round 41 of the hunt).
            QUEUE.rescue_recording(old.id)
            recorded_before = _has_recording(old)
            # A "Download again" that was stopped or failed: its next try
            # replaces the old file too, which was given back meanwhile.
            force = bool(body.get("force")) or (old.force and old.state in (ERROR, CANCELLED))
            answer, status = queue_download(
                url=old.url, mode=old.mode, fmt=old.fmt, quality=old.quality, title=old.title,
                target=_retry_target(old, replace_own=force),
                tool=old.tool, platform=old.platform,
                force=force, replace="" if recorded_before else old.id,
                folder=_retry_folder(old), subs=old.subs, sub_lang=old.sub_lang,
                cover=old.cover, cover_file=old.cover_file, artist=old.artist,
            )
            if recorded_before and not answer.get("error"):
                QUEUE.keep_as_recorded(old.id)      # "Recorded", no more "Continue"
            self._json(_folder_note(old, answer), status)
            return

        if path == "/api/jobs/clear":
            self._json({"removed": QUEUE.clear_finished()})
            return

        if path == "/api/jobs/stop-all":
            self._json({"stopped": QUEUE.cancel_all()})
            return

        if path == "/api/jobs/clear-all":
            self._json({"removed": QUEUE.clear_all()})
            return

        if path == "/api/cookies/import":
            # The user points at the cookies.txt his browser extension wrote.
            try:
                chosen = dialogs.open_file(tr("Choose your cookies.txt"), download_folder())
            except dialogs.DialogError as problem:
                self._json({"error": str(problem)}, 500)
                return
            if chosen is None:
                self._json({"cancelled": True})
                return
            try:
                # Only the sites we download from are kept. "Keep every site"
                # was removed on 2026-10-23 (the user's decision): it saved a
                # whole browser export, bank and mail included, and the
                # start-up clean-up deleted what it kept anyway.
                summary = cookies.import_file(chosen)
            except cookies.CookieFileError as problem:
                # A refusal the user can act on, never a bare "failed".
                self._json({"error": cookies.redact(str(problem))}, 400)
                return
            switch_problem = _switch_cookies_on()      # importing IS the consent
            self._json({"switch_problem": switch_problem,
                        # Not the file's expired ones kept out (round 34).
                        "imported": summary["total"] - summary.get("newer_kept", 0),
                        "ignored": summary["ignored"],
                        "ignored_sites": summary["ignored_sites"],
                        "damaged": summary.get("damaged", 0),
                        "newer_kept": summary.get("newer_kept", 0),
                        "cookies": cookies.state(not switch_problem)})
            return

        if path == "/api/cookies/clear":
            try:
                removed = cookies.clear()
            except OSError as problem:
                # Windows refused (the file held by another program): nothing
                # was forgotten, and the page said "Cookies forgotten." with
                # the log-ins still used (silent-failure hunt, 2026-11-22).
                self._json({"error": tr("Your log-ins could not be forgotten ({why}). "
                                     "Close any download that uses them, then try again.",
                                     why=problem.strerror or problem),
                            "cookies": cookies.state(bool(load_settings().get("cookies_enabled")))})
                return
            try:
                login.forget_history()
            except OSError as problem:
                # The cookies ARE gone: the rest still runs, and this is said
                # (round 2 of the hunt, 2026-11-22: a raise here skipped the
                # switch and showed a bare "unexpected problem").
                console.add("app", tr("{app}: the list of past log-ins could not be cleared "
                                      "({why}); it is cleared at the next Forget.",
                                      why=problem.strerror or problem), "err")
            # The log-in window's folder is tidied too. It holds no log-in --
            # the window runs in private mode (found 2026-09-26) -- so this is
            # housekeeping, and the page no longer claims otherwise.
            wiped = login.forget_browser()       # "", "now", "later" or "kept"
            refused = None
            with _settings_change:
                settings = load_settings()
                settings["cookies_enabled"] = False
                try:
                    written = save_settings(settings)
                except OSError as problem:
                    written, refused = False, problem
            if not written:
                # The cookies ARE gone; only the switch could not be saved.
                self._json({**_not_saved(refused), "cookies": cookies.state(False)}, 409)
                return
            self._json({"removed": removed, "browser_wiped": wiped,
                        "copies_left": cookies.copies_left,     # held by a running tool (round 17)
                        "cookies": cookies.state(False)})
            return

        if path == "/api/login/open":
            try:
                self._json(login.open_for((body.get("platform") or "").strip()))
            except login.LoginError as problem:
                self._json({"error": str(problem)}, 400)
            return

        if path == "/api/login/finish":
            platform_id = login.state().get("platform", "")
            try:
                kept = login.finish()
            except login.LoginError as problem:
                self._json({"error": str(problem)}, 400)
                return
            except Exception as problem:
                # Never a silent failure here: the user has just typed a
                # password somewhere and is waiting to be told it worked.
                self._json({"error": cookies.redact(
                    tr("The log-in window could not be read: {why}", why=problem))}, 500)
                return
            # As a window that closes by itself (login._report): the switch
            # turned on is said, and "logged in" only when the site's sign is
            # green (audit of 2026-12-22).
            switch_problem = _login_saved(kept) if kept else ""
            try:
                signed = login.site_state(platform_id) if platform_id else "none"
            except Exception:
                signed = "none"
            self._json({"kept": kept, "cookies": cookies.state(bool(load_settings().get("cookies_enabled"))),
                        "switch_problem": switch_problem, "platform": platform_id, "signed": signed,
                        "knows": login.knows(platform_id)})
            return

        if path == "/api/login/state":
            # Polled by the page while a log-in window is open, so it can say
            # how it ended -- finished by itself, or closed by the user.
            self._json(login.state())
            return

        if path == "/api/login/cancel":
            self._json({"closed": login.close()})
            return

        if path == "/api/browse":
            try:
                chosen = dialogs.pick_folder(download_folder())
            except dialogs.DialogError as problem:
                self._json({"error": str(problem)}, 500)
                return
            if chosen is None:
                self._json({"cancelled": True})
                return
            refused = None
            with _settings_change:
                settings = load_settings()
                settings["download_folder"] = str(chosen)
                try:
                    written = save_settings(settings)
                except OSError as problem:      # Windows refused the write
                    written, refused = False, problem
            if written:
                # The write test too, as for a typed folder: C:\Windows picked
                # with Browse said "Folder saved." (round 38 of the hunt).
                from .paths import write_refused
                settings = {**settings, "folder_state": "refused" if write_refused(Path(chosen)) else "there"}
            self._json(settings if written else _not_saved(refused), 200 if written else 409)
            return

        if path == "/api/theme/pick":
            # Copied into data/ at once; the page then reads it (its colours)
            # and answers with /api/theme/own.
            if len(load_settings()["own_pictures"]) >= themes.MOST_OWN:
                self._json({"error": tr("You have {n} pictures already. Remove one first.", n=themes.MOST_OWN)})
                return
            try:
                chosen = dialogs.open_file(tr("Choose your picture"), _pictures_start(), "picture")
                self._json({"cancelled": True} if chosen is None else {"file": themes.take(chosen), "name": chosen.stem})
            except (dialogs.DialogError, themes.PictureError) as problem:
                self._json({"error": str(problem)})
            return

        if path == "/api/theme/own":
            # Added with its colours and chosen, or dropped when the page could
            # not read it. One of the list already: only its colours change.
            own, refused = themes.clean_own(body), None
            with _settings_change:
                settings = load_settings()
                kept = settings["own_pictures"]
                known = own is not None and any(o["file"] == own["file"] for o in kept)
                # "again": colours read again for one that was removed meanwhile.
                if own is None or not themes.there(own["file"]) or (body.get("again") and not known):
                    if not any(o["file"] == body.get("file") for o in kept):
                        themes.drop(str(body.get("file") or ""))
                    self._json({"dropped": True})
                    return
                if not known and len(kept) >= themes.MOST_OWN:      # added in another window
                    themes.drop(own["file"])
                    self._json({"error": tr("You have {n} pictures already. Remove one first.", n=themes.MOST_OWN)})
                    return
                if known:
                    settings["own_pictures"] = [{**own, "name": o["name"]} if o["file"] == own["file"] else o for o in kept]
                else:
                    settings.update(theme="picture", picture=own["file"], own_pictures=[*kept, own])
                try:
                    written = save_settings(settings)
                except OSError as problem:      # Windows refused the write
                    written, refused = False, problem
                # Under the lock: the files kept are the ones the settings name.
                # After a damaged settings file, none goes: it named them.
                if written and not settings_problem:
                    themes.keep_only([o["file"] for o in settings["own_pictures"]])
                elif not written and not known:
                    themes.drop(own["file"])
            self._json(settings if written else _not_saved(refused), 200 if written else 409)
            return

        if path == "/api/theme/remove":
            # Our copy only: the user's own file stays where it is.
            file, refused = str(body.get("file") or ""), None
            with _settings_change:
                settings = load_settings()
                settings["own_pictures"] = [o for o in settings["own_pictures"] if o["file"] != file]
                settings["picture"] = themes.chosen(settings, settings["own_pictures"])
                try:
                    written = save_settings(settings)
                except OSError as problem:      # Windows refused the write
                    written, refused = False, problem
                if written:
                    themes.drop(file)
            self._json(settings if written else _not_saved(refused), 200 if written else 409)
            return

        if path == "/api/settings":
            typed = (body.get("download_folder") or "").strip()
            if typed:
                # A typed folder must be a whole path: "Videos" or
                # "%USERPROFILE%\Videos" was saved as it was, and files went
                # to a folder of that name beside the app (round 4 of the
                # hunt, 2026-11-22). %VARIABLES% and ~ are expanded first.
                whole = os.path.expandvars(os.path.expanduser(typed))
                # A real % in a folder's name is allowed (round 5): an unknown
                # %VARIABLE% stays relative and is refused by isabs alone.
                if not os.path.isabs(whole):
                    self._json({"error": tr("Type the whole path of the folder, for example {example}, or press Browse….",
                                            example="C:\\Users\\you\\Videos"), "not_saved": True}, 409)
                    return
                # Windows' own spelling: "D:/Videos" stayed as typed while the
                # rows held "D:\Videos", and the page judged them different
                # folders (round 17 of the hunt).
                body["download_folder"] = os.path.normpath(whole)
            refused = None
            with _settings_change:
                settings = load_settings()
                _apply_settings(settings, body)
                try:
                    written = save_settings(settings)
                except OSError as problem:      # Windows refused the write
                    written, refused = False, problem
            # The yt-dlp channel in use = the one saved (silent-failure hunt,
            # 2026-11-22: a refused save showed Stable and fetched Preview).
            held = load_settings()
            tools.set_preview("yt-dlp", held["ytdlp_channel"] == "preview")
            if written and "max_parallel" in body:
                QUEUE.wake()            # more at once: the waiting rows start now (round 10)
            if written and "cookies_enabled" in body and not held["cookies_enabled"]:
                QUEUE.without_log_ins()     # off pauses both roads, for the waiting rows too (round 36)
            if written and typed:
                # Not a setting: whether the typed folder is there yet. A typo
                # ("D:\Vdeos") was saved as "Folder saved." and made in silence
                # at the first download (round 15 of the hunt).
                # A file of that name, or a drive not connected, is not "made
                # at the first download" (round 16): each said as it is.
                chosen = Path(held["download_folder"])
                # And a folder Windows refuses to write in (round 37 of the hunt).
                from .paths import write_refused
                state = (("refused" if write_refused(chosen) else "there") if chosen.is_dir()
                         else "file" if chosen.exists()
                         else "no_drive" if not Path(chosen.anchor or ".").exists() else "missing")
                held = {**held, "folder_state": state}
            self._json(held if written else _not_saved(refused), 200 if written else 409)
            return

        self._json({"error": "not found"}, 404)


class _OwnPort(ThreadingHTTPServer):
    """A server whose port is ours alone.

    Python's server asks for "reuse address", and on Windows that lets a
    SECOND program take a port already in use: a second Teleloadzai started
    without an error, and netstat showed two listeners on 8777 (seen
    2026-09-27). Windows' own option refuses it.
    """
    allow_reuse_address = False

    def server_bind(self) -> None:
        exclusive = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
        if exclusive is not None:
            self.socket.setsockopt(socket.SOL_SOCKET, exclusive, 1)
        super().server_bind()


def claim(port: int = 8777) -> ThreadingHTTPServer:
    """Take the port, or raise OSError when something else holds it.

    Done FIRST, before anything touches the data folder: a second copy used
    to run "forget the log-ins" at start, under the first copy's feet.
    """
    ensure_dirs()
    return _OwnPort(("127.0.0.1", port), Handler)


def holder_is_us(port: int) -> bool:
    """Is the program on this port another Teleloadzai? Asked, not guessed."""
    try:
        # This PC, never the user's proxy (toolservers.LOCAL).
        with toolservers.LOCAL.open(f"http://127.0.0.1:{port}/", timeout=2) as answer:
            return f"<title>{APP_NAME}".encode() in answer.read(4096)
    except Exception:
        return False


def start_background(port: int = 8777,
                     httpd: ThreadingHTTPServer | None = None) -> tuple[ThreadingHTTPServer, str]:
    """Start the server in a thread and return it with its address.

    The native window (see ``__main__``) needs the server running while it
    keeps the main thread for itself, so starting must not block.
    """
    httpd = httpd or claim(port)
    # The language before any sentence is made (a page load sets it again).
    problem = texts.set_language(load_settings()["language"])
    if problem:
        console.add("texts", problem, "err")
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, f"http://127.0.0.1:{httpd.server_address[1]}/"


def serve(port: int = 8777, open_browser: bool = True,
          httpd: ThreadingHTTPServer | None = None) -> None:
    """Run in a browser tab instead of the native window."""
    httpd, url = start_background(port, httpd)
    print(f"{APP_NAME} {APP_VERSION}")
    print(f"  open: {url}")
    print("  stop: Ctrl+C")
    if open_browser:
        import webbrowser

        threading.Timer(0.4, webbrowser.open, args=(url,)).start()
    try:
        # A sleep, not Event().wait(): on Windows Ctrl+C cannot break a lock
        # wait, so "stop: Ctrl+C" did nothing and the close never ran (round
        # 25, probed by the hunter).
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nstopped.")
    finally:
        httpd.shutdown()
        httpd.server_close()
