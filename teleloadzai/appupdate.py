"""Teleloadzai's own new version (the user, 2026-12-16).

The programs and the sign list updated; the app itself never looked, and a
user of the first release would not have heard of the second.

GitHub is asked for the newest release of APP_REPO with the programs' rhythm
(every 6 hours, in the background). A newer one is said in a small window of
its own (the card, the user 2026-12-20) when Teleloadzai opens, unless the
user switched that off in Settings, and always on About; nothing is ever
installed without the user's press on Update:

1. the setup is downloaded and its sha256 compared with the one GitHub gives
   for that file -- no fingerprint, no install: the page is opened instead;
2. downloads, installs and the Console's command end first;
3. the setup starts, asking nothing, with /RELAUNCH=<our program>; Teleloadzai
   closes;
4. the setup waits until we are gone, shows its small window (the user,
   2026-12-16: nothing was on the screen), installs, and opens Teleloadzai again --
   also when it failed, so nobody is left with a closed app and no word
   (dev/installer.iss, InitializeSetup and DeinitializeSetup);
5. the next start compares its own version with the note left in step 3 and
   says what really happened.

Only the installed app does this. The zip has no installer: its button opens
the release page. Run from the source code, nothing is asked.
"""
from __future__ import annotations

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
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from . import console, cookies, notify, tools
from .config import APP_NAME, APP_REPO, APP_VERSION
from .paths import DATA_DIR
from .texts import language, tr

API = f"https://api.github.com/repos/{APP_REPO}/releases/latest"
FILES = f"https://github.com/{APP_REPO}/releases/download/"      # the only place a setup is taken from
PAGE = f"https://github.com/{APP_REPO}/releases/latest"
SETUP = f"{APP_NAME}-setup.exe"
FOLDER = DATA_DIR / "app-update"            # the setup and its log, removed at the next start
NOTE = DATA_DIR / "app-update.json"         # {"from", "to"}: an install started, not yet judged
_CACHE_KEY = "@app"                         # beside the programs' entries in tools.json
CLOSE_WAIT = 150                            # seconds: the setup stops waiting for us after 120

# Set by __main__: closes the window as the user's X does.
close_window: Callable[[], None] | None = None
# Set by __main__: makes the card, a window of its own. None in a browser tab
# (development): the page then draws the card itself.
make_card: Callable[[], object] | None = None

_lock = threading.Lock()
_looking = threading.Lock()
# state: "" (nothing runs) · downloading · waiting · closing · error
_now: dict = {"state": "", "words": "", "error": "", "done_bytes": 0, "total_bytes": 0}
_cancel = threading.Event()
_card = None                                # the card's window, while it is open
_card_opening = _shut = False
_later = False                              # the card was closed: not shown again by itself
_result: dict = {}                          # what the last update did, until the page has shown it
# The newest version known once the look made at the opening has ended; None
# until then. The card offers only that one (the user, 2026-12-20: it comes
# "after opening the application"): a version found hours later waits on About
# for the next opening, never over the user's work.
_at_opening: str | None = None
_why = ""                                   # why the last look failed, in words


def kind() -> str:
    """"installed" (can update itself), "zip", or "source" (never asks)."""
    if not getattr(sys, "frozen", False):
        return "source"
    return "installed" if (Path(sys.executable).parent / "unins000.exe").is_file() else "zip"


def _plain(version: str) -> str:
    found = re.search(r"\d+(?:\.\d+)*", version or "")
    return found.group(0) if found else ""


def _read_release(data: dict) -> dict:
    """What we keep of GitHub's answer: data from outside, checked."""
    version = _plain(str(data.get("tag_name") or ""))
    found = {"version": version, "url": "", "size": 0, "sha256": ""}
    for asset in data.get("assets") or []:
        if not isinstance(asset, dict) or asset.get("name") != SETUP:
            continue
        url = str(asset.get("browser_download_url") or "")
        digest = re.fullmatch(r"sha256:([0-9a-f]{64})", str(asset.get("digest") or "").lower())
        size = asset.get("size")
        if (url.startswith(FILES) and ".." not in url and "?" not in url and url.endswith("/" + SETUP)
                and digest and isinstance(size, int) and size > 0):
            found.update(url=url, size=size, sha256=digest.group(1))
    return found


def _ask() -> dict:
    """GitHub's newest release, now; remembered. Raises InstallError."""
    try:
        request = urllib.request.Request(
            API, headers={"User-Agent": "Teleloadzai", "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(request, timeout=20) as response:
            data = json.loads(response.read(5_000_000).decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError
        found = _read_release(data)
    except urllib.error.HTTPError as problem:
        if problem.code != 404:
            _remember({"failed_at": _stamp()})
            raise tools.InstallError(tools._github_problem(problem)) from problem
        found = {"version": "", "url": "", "size": 0, "sha256": ""}      # no release yet
    except Exception as problem:
        _remember({"failed_at": _stamp()})
        raise tools.InstallError(tools._github_problem(problem)) from problem
    _remember({**found, "checked_at": _stamp(), "failed_at": ""})
    return found


def _stamp() -> str:
    return datetime.now(timezone.utc).isoformat()


def _remember(fields: dict) -> None:
    tools._change_cache(lambda cache: cache.setdefault(_CACHE_KEY, {}).update(fields))


def _known() -> dict:
    entry = (tools._load_cache() or {}).get(_CACHE_KEY)
    return entry if isinstance(entry, dict) else {}


def _age_hours(stamp) -> float:
    try:
        return (datetime.now(timezone.utc) - datetime.fromisoformat(str(stamp))).total_seconds() / 3600
    except (ValueError, TypeError):
        return 1e9


def _opening_seen() -> None:
    global _at_opening
    if _at_opening is None:
        _at_opening = str(_known().get("version") or "")


def check() -> None:
    """Check now, on About: GitHub asked at once. Why it failed is kept for
    the page (status)."""
    global _why
    if not _looking.acquire(timeout=30):
        return                                  # another look is still asking: its answer is the one
    try:
        _ask()
    except tools.InstallError as problem:
        _why = cookies.redact(str(problem))
    finally:
        _opening_seen()
        _looking.release()


def look_soon() -> None:
    """Asks GitHub in the background when 6 hours have passed (an hour after a
    failure), one look at a time. A failed look is said in the Console."""
    if kind() == "source":
        return
    known = _known()
    if 0 <= _age_hours(known.get("checked_at")) < tools.CACHE_HOURS or 0 <= _age_hours(known.get("failed_at")) < 1:
        if _looking.acquire(blocking=False):    # a look under way ends first
            _opening_seen()
            _looking.release()
        return
    if not _looking.acquire(blocking=False):
        return

    def work() -> None:
        global _why
        try:
            _ask()
        except Exception as problem:
            _why = cookies.redact(str(problem))
            console.add("app", f"{APP_NAME}: " + tr("its own new version could not be checked: {why}",
                                                    why=_why), "err")
        finally:
            _opening_seen()
            _looking.release()
    try:
        threading.Thread(target=work, daemon=True).start()
    except RuntimeError:
        _opening_seen()
        _looking.release()


def status(skipped: str = "") -> dict:
    """For the page, from memory: never waits for GitHub. `skipped`: the
    version the user pressed "Skip this version" on -- a newer one is said."""
    known, how = _known(), kind()
    version = str(known.get("version") or "")
    newer = how != "source" and tools._is_newer(version, APP_VERSION)
    with _lock:
        now, result, card, later = dict(_now), dict(_result), _card is not None, _later
    return {"here": APP_VERSION, "latest": version, "newer": newer, "page": PAGE,
            "skipped": bool(newer and skipped and not tools._is_newer(version, skipped)),
            # Known when Teleloadzai opened: the card may say it.
            "offer": bool(newer and version == _at_opening),
            # For About: where the checks are. A copy run from the source never looks.
            "looks": how != "source", "looking": how != "source" and _at_opening is None,
            "checked_at": str(known.get("checked_at") or ""),
            "failed": bool(known.get("failed_at")), "why": _why,
            # The zip, or a release with no setup or no fingerprint: the page.
            "can_install": bool(newer and how == "installed" and known.get("url") and known.get("sha256")),
            "window": make_card is not None, "card": card, "later": later,
            **now, "result": result}


def _set(**fields) -> None:
    with _lock:
        _now.update(fields)


def cancel() -> bool:
    """Only before the setup has started."""
    with _lock:
        if _now["state"] not in ("downloading", "waiting"):
            return False
        _cancel.set()           # under the lock: "closing" is set under it too
    return True


class _Cancelled(Exception):
    pass


def show_card() -> bool:
    """The card, in front; once. False: not now -- it never opens over
    another program (the page asks again), nor while Teleloadzai closes."""
    global _card, _card_opening
    with _lock:
        if _card is not None:
            return True
        if make_card is None or _card_opening or _shut:
            return False
        _card_opening = True
    card = None
    try:
        if notify.window_in_front():
            card = make_card()
    finally:
        with _lock:
            _card_opening = False
            closing = _shut
            if card is not None and not closing:
                _card = card
    if card is not None and closing:
        card.destroy()                  # the app closed meanwhile: never kept alive by it
        return False
    if card is not None:
        # After it is stored: closed at once, its "closed" came first and a
        # window already gone was kept as open (tier A, 2026-12-20).
        card.events.closed += _card_closed
        if card.events.closed.is_set():
            _card_closed()
    return card is not None


def _card_closed() -> None:
    """Later, Close or the window's X: what it said is seen. An update on its
    way goes on -- Cancel is what stops it."""
    global _card, _later
    with _lock:
        _card, _later = None, True
        _result.clear()
        if _now["state"] == "error":
            _now.update(state="", error="")


def put_off() -> None:
    """Later / Close pressed."""
    with _lock:
        card = _card
    if card is None:
        _card_closed()                  # a browser tab: no window to close
    else:
        threading.Timer(0.2, card.destroy).start()      # after the page's answer has left


def shut_card() -> None:
    """The app's window is gone: pywebview ends only with its last one."""
    global _shut
    with _lock:
        _shut, card = True, _card
    if card is not None:
        # Not here: this is the window engine's own thread, and destroy() waits
        # up to 20 s for a card still loading, which needs that same thread.
        threading.Thread(target=card.destroy, daemon=True).start()


def start(busy: Callable[[], str]) -> dict:
    """Update pressed. `busy` says in words what must end first, or ""."""
    global _later
    with _lock:
        if _now["state"] in ("downloading", "waiting", "closing"):
            return dict(_now)
        _now.update(state="downloading", words=tr("starting"), error="", done_bytes=0, total_bytes=0)
        _result.clear()
        _later = False
    _cancel.clear()

    def work() -> None:
        global _later
        try:
            _update(busy)
        except _Cancelled:
            _set(state="", words="", done_bytes=0, total_bytes=0)
        except Exception as problem:
            words = cookies.redact(str(problem) if isinstance(problem, tools.InstallError)
                                   else f"{type(problem).__name__}: {problem}")
            with _lock:
                _later = False          # said, also when the card was closed meanwhile
            _set(state="error", error=words, words="")
            console.add("app", f"{APP_NAME}: " + tr("the update was not installed: {why}", why=words), "err")
    threading.Thread(target=work, daemon=True).start()
    with _lock:
        return dict(_now)


def _step(words: str, percent=0, size: tuple[int, int] = (0, 0)) -> None:
    if _cancel.is_set():
        raise _Cancelled
    _set(words=words, done_bytes=size[0], total_bytes=size[1])


def _wait_for_quiet(busy: Callable[[], str]) -> None:
    """Twice in a row with nothing to wait for: a download that ends and the
    next of the list starting are not a quiet moment."""
    quiet = 0
    while quiet < 2:
        if _cancel.is_set():
            raise _Cancelled
        words = busy()
        quiet = 0 if words else quiet + 1
        if words:
            _set(state="waiting", words=words, done_bytes=0, total_bytes=0)
        time.sleep(0.5)


# The app's language -> the setup's own name for it (dev/installer.iss, [Languages]).
_SETUP_LANGUAGES = {"en": "english", "fr": "french", "zh": "chinesesimplified"}


def _card_place() -> list[str]:
    """Where the card is, for the setup's small window to take its place;
    nothing when it is closed: the setup then opens in the middle."""
    with _lock:
        card = _card
    try:
        import ctypes
        from ctypes import wintypes
        place = wintypes.RECT()
        if card is None or not ctypes.windll.user32.GetWindowRect(
                ctypes.c_void_p(int(card.native.Handle.ToInt64())), ctypes.byref(place)):
            return []
        return [f"/CARD={place.left},{place.top},{place.right - place.left},{place.bottom - place.top}"]
    except Exception:
        return []                       # only a place: never a reason not to update


def _stop_setup(started: subprocess.Popen) -> None:
    NOTE.unlink(missing_ok=True)
    # With its child: the setup's real part is a copy of itself in Temp.
    subprocess.run(["taskkill", "/T", "/F", "/PID", str(started.pid)], capture_output=True,
                   stdin=subprocess.DEVNULL, creationflags=0x08000000, timeout=30)


def _start_setup(setup: Path, version: str) -> subprocess.Popen:
    """The setup, started and waiting for us to close. Raises InstallError."""
    _end_other_copies()
    note = NOTE.with_name(NOTE.name + ".tmp")
    note.write_text(json.dumps({"from": APP_VERSION, "to": version}), encoding="utf-8")
    os.replace(note, NOTE)
    # PyInstaller's own variables reach the setup, then the new Teleloadzai
    # it starts: that one must not take the old one's folders for its own.
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("_PYI", "_MEI"))}
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    log = FOLDER / "setup.log"
    log.unlink(missing_ok=True)
    try:
        # Never bound to us (children.bind): it must outlive us.
        started = subprocess.Popen(
            # /SILENT, not /VERYSILENT: its small window is the only sign of
            # life while Teleloadzai is closed (dev/installer.iss, InitializeWizard).
            [str(setup), "/SILENT", "/NOCANCEL", "/SUPPRESSMSGBOXES", "/NORESTART",
             f"/RELAUNCH={sys.executable}", f"/LOG={log}",
             # The language chosen in the app, not Windows'.
             f"/LANG={_SETUP_LANGUAGES.get(language(), 'english')}", *_card_place()],
            cwd=str(FOLDER), env=env, close_fds=True,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=0x00000008 | 0x00000200)       # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    except OSError as problem:
        NOTE.unlink(missing_ok=True)
        raise tools.InstallError(tr("Windows could not start the setup ({why})",
                                    why=problem.strerror or problem)) from problem
    # We close only for a setup that really runs: its log is its first sign.
    # One stopped at once (an antivirus) left the app closed for nothing
    # (tested 2026-12-16).
    for _ in range(120):
        if log.is_file() or started.poll() is not None:
            break
        time.sleep(0.25)
    if not log.is_file() or started.poll() is not None:
        _stop_setup(started)
        raise tools.InstallError(tr("the setup was stopped as soon as it started (by an antivirus, for example)"))
    return started


def _update(busy: Callable[[], str]) -> None:
    if kind() != "installed":
        raise tools.InstallError(tr("only an installed {app} can update itself"))
    found = _ask()                      # the address and the fingerprint of now
    if not tools._is_newer(found["version"], APP_VERSION):
        raise tools.InstallError(tr("{app} is already the newest version"))
    if not (found["url"] and found["sha256"]):
        raise tools.InstallError(tr("GitHub gives no setup file with a fingerprint for this version"))
    FOLDER.mkdir(parents=True, exist_ok=True)
    setup = FOLDER / SETUP
    try:
        tools._download(found["url"], setup, _step, tr("downloading {tool}", tool=APP_NAME), found["size"])
    except tools.InstallError:
        if _cancel.is_set():            # our own stop, seen by the download as a failure
            raise _Cancelled from None
        raise
    while True:
        _wait_for_quiet(busy)
        # Checked last, just before it runs: what is started is what was checked.
        tools._check_fingerprint(setup, found["sha256"], SETUP)
        with _lock:
            if _cancel.is_set():
                raise _Cancelled
            _now.update(state="closing", words="")
        started = _start_setup(setup, found["version"])
        if not busy():
            break
        # A download began while the setup started (a slow PC: up to 30 s).
        # The setup only waits for us by now: ended, and tried again later.
        _stop_setup(started)
        _set(state="waiting", words=busy())
    time.sleep(1.2)                     # the page shows "closes now" first
    if close_window is not None:
        close_window()
    # Still here: the user answered No to "Close anyway?", or no window to
    # close. The setup gives up after 2 minutes without touching anything.
    time.sleep(CLOSE_WAIT)
    NOTE.unlink(missing_ok=True)
    raise tools.InstallError(tr("{app} was not closed, so nothing was changed"))


def _end_other_copies() -> None:
    """A second copy of this very program only shows "already open" and waits
    for OK (the port lets no second one work): its box kept the .exe in use,
    and the setup could not replace it (seen in the test of 2026-12-16)."""
    import ctypes
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    for call in (kernel32.TerminateProcess, kernel32.CloseHandle):
        call.restype = wintypes.BOOL
    kernel32.TerminateProcess.argtypes = (wintypes.HANDLE, wintypes.UINT)
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.QueryFullProcessImageNameW.argtypes = (
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD))
    ours = os.path.normcase(os.path.realpath(sys.executable))
    ids, filled = (wintypes.DWORD * 8192)(), wintypes.DWORD()
    if not ctypes.WinDLL("psapi").EnumProcesses(ids, ctypes.sizeof(ids), ctypes.byref(filled)):
        return                          # the setup says it, if a file is in use
    for pid in ids[:filled.value // ctypes.sizeof(wintypes.DWORD)]:
        if pid in (0, os.getpid()):
            continue
        handle = kernel32.OpenProcess(0x1000 | 0x0001, False, pid)      # QUERY_LIMITED_INFORMATION | TERMINATE
        if not handle:
            continue
        try:
            path, size = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
            if kernel32.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size)) \
                    and os.path.normcase(os.path.realpath(path.value)) == ours:
                kernel32.TerminateProcess(handle, 1)
        finally:
            kernel32.CloseHandle(handle)


def after_start() -> None:
    """At start: what the update did, judged by our own version."""
    try:
        note = json.loads(NOTE.read_text(encoding="utf-8"))
        wanted = _plain(str(note["to"]))
    except FileNotFoundError:
        wanted = None
    except (OSError, ValueError, KeyError, TypeError):
        wanted = ""                     # an update was started; which one is not known
    if wanted is not None:
        ok = bool(wanted) and not tools._is_newer(wanted, APP_VERSION)
        with _lock:
            _result.update(ok=ok, version=APP_VERSION if ok else wanted)
        console.add("app", f"{APP_NAME}: " + (
            tr("updated to {version}.", version=APP_VERSION) if ok else
            tr("the update to {version} was not finished; {here} is kept.", version=wanted or "?", here=APP_VERSION)),
            "end" if ok else "err")
        try:
            NOTE.unlink(missing_ok=True)
            if not ok and (FOLDER / "setup.log").is_file():
                # Why it failed is only there, and the folder goes below.
                shutil.copyfile(FOLDER / "setup.log", DATA_DIR / "app-update-failed.log")
        except OSError:
            pass                        # said again at the next start
    # The setup may still be closing: tried for a while, in the background.
    if FOLDER.is_dir():
        def clean() -> None:
            for _ in range(20):
                shutil.rmtree(FOLDER, ignore_errors=True)
                if not FOLDER.exists():
                    return
                time.sleep(3)
        threading.Thread(target=clean, daemon=True).start()

