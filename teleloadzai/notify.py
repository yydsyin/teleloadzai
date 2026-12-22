"""A Windows message in the corner of the screen when downloads end.

Phase 2 item 6 (2026-10-24). Of three ways, probed on the user's PC, this is
the one that works: a tray message through Windows' own functions (ctypes,
decision 20 -- nothing to install).
  * The page's own notification: pywebview denies it ("denied", then an error).
  * A PowerShell toast: shown as "PowerShell", and a click cannot reach us.
  * A tray message: shown, and the user's click reached us (3 of 3, 2.7-3.9 s).
It was shown as "Python" until the process took its own app id (`set_app_id`):
then "Teleloadzai", seen by the user. Nothing is written to the registry.

The message is shown only when the Teleloadzai window is not in front (the row
already says it there), and downloads that end within a few seconds share one
message -- and nothing is said while another download still waits or runs:
the last one's end says them all. Its tray icon lives only while the
message is up. A click on the box
brings the window back; a click from Windows' notification list does not --
Windows never sends it back for this kind of message (tried 2026-10-24).

Since 2026-12-22 the same hidden window also holds the app's own icon near
the clock while the user has hidden Teleloadzai (`stay` / `leave`): a click
brings the window back, a right click also offers to quit.
"""

from __future__ import annotations

import ctypes
import os
import queue
import sys
import threading
from typing import Callable

from .config import APP_NAME
from .paths import ICON_FILE
from .texts import tr, tr_n

GROUP_SECONDS = 3.0         # ends this close together share one message

# Set by the app: is the setting on? is anything still waiting or running?
# (server) and what a click does (__main__).
enabled: Callable[[], bool] = lambda: True
busy: Callable[[], bool] = lambda: False
on_click: Callable[[], None] | None = None
# For the icon of a hidden app: "Quit" in its menu, and its hover words.
on_quit: Callable[[], None] | None = None
hidden_words: Callable[[], str] = lambda: APP_NAME

# (name, "done" | "already" | "failed", files in that row)
_pending: list[tuple[str, str, int]] = []
_lock = threading.Lock()
_timer: threading.Timer | None = None
_shows: "queue.Queue[tuple[str, str]]" = queue.Queue()
_started = False
_closed = False         # the app is closing: no new icon (round 28)


def set_app_id() -> None:
    """The name Windows writes on our messages: "Teleloadzai", not "Python"."""
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_NAME)
        except (AttributeError, OSError):
            pass            # only the name on the message is lost


def window_in_front() -> bool:
    """Is the window the user is looking at one of ours?"""
    if sys.platform != "win32":
        return True
    user32 = ctypes.windll.user32
    user32.GetForegroundWindow.restype = ctypes.c_void_p
    owner = ctypes.c_ulong(0)
    user32.GetWindowThreadProcessId(ctypes.c_void_p(user32.GetForegroundWindow()),
                                    ctypes.byref(owner))
    return owner.value == os.getpid()


def ended(name: str, how: str, files: int = 1) -> None:
    """A download ended: "done", "already" (nothing downloaded) or "failed";
    ``files`` > 1 for a row that brought several (a playlist in one row).
    Said once nothing is left waiting or running, with every end since."""
    global _timer
    if sys.platform != "win32":
        return
    with _lock:
        _pending.append((name or "A download", how, files))
        if _timer is None:
            _timer = threading.Timer(GROUP_SECONDS, _flush)
            _timer.daemon = True
            _timer.start()


def check() -> None:
    """A download left without an end to say (stopped by hand): the ends
    still waiting are said if it was the last one running."""
    global _timer
    with _lock:
        if _pending and _timer is None and sys.platform == "win32":
            _timer = threading.Timer(GROUP_SECONDS, _flush)
            _timer.daemon = True
            _timer.start()


def words(ends: list[tuple[str, str, int]]) -> tuple[str, str]:
    """(title, text) for these ends -- plain sentences, the file name only."""
    failed = sum(1 for _, how, _n in ends if how == "failed")
    if len(ends) == 1:
        name, how, files = ends[0]
        name = name if len(name) <= 120 else name[:119] + "…"
        if how == "failed":
            return tr("Download failed"), tr("{name} failed. Open {app} to see why.", name=name)
        if how == "already":
            return tr("Nothing downloaded"), tr("{name} was already in your folder.", name=name)
        if files > 1:
            # A playlist in one row: its first file's name said "one video
            # arrived" when 29 did (found 2026-10-24).
            return tr("Download finished"), tr("{name}: {files} files are in your folder.",
                                               name=name, files=files)
        return tr("Download finished"), tr("{name} is in your folder.", name=name)
    # "Already there" wrote nothing: never counted as finished (round 8 of the
    # hunt, 2026-11-22: "3 downloads finished" when one brought nothing).
    already = sum(1 for _, how, _n in ends if how == "already")
    done = len(ends) - failed - already
    title = tr("Downloads finished") if not failed and not already else tr("Downloads ended")
    parts = ([tr_n(done, "{n} download finished", "{n} downloads finished")] if done else []) \
        + ([tr_n(already, "{n} already in your folder", "{n} already in your folder")]
           if already else []) \
        + ([tr_n(failed, "{n} failed", "{n} failed")] if failed else [])
    text = tr("{parts}. Open {app} to see them.", parts=" · ".join(parts))
    return title, text


def _flush() -> None:
    global _timer
    # Nothing is said while another download still waits or runs: a playlist
    # chosen video by video gave close to one message per video (found
    # 2026-10-24). The ends wait; the last download's end says them all.
    try:
        still = busy()
    except Exception:
        still = False
    with _lock:
        _timer = None
        if still:
            return
        ends, _pending[:] = list(_pending), []
    try:
        wanted = enabled()
    except Exception:
        wanted = True
    if ends and wanted and not window_in_front() and not _closed:
        _start()
        _shows.put(words(ends))
        _wake()


# --- The Windows side: one hidden window, owned by one thread -------------
# A tray message talks back to the window that made it, on that window's own
# thread: so one thread makes the window, shows the messages it is handed,
# and hears the click (probe 2, 2026-10-24).

_WM_APP = 0x8000
_CALLBACK = _WM_APP + 1     # the tray icon speaks
_SHOW = _WM_APP + 2         # a message is waiting in _shows
_STOP = _WM_APP + 3         # the app closes: the icon goes, then the loop
_STAY = _WM_APP + 4         # the window is hidden: our icon stays
_LEAVE = _WM_APP + 5        # the window is back: it goes
_WM_TIMER, _WM_CONTEXTMENU, _NIN_SELECT, _NIN_KEYSELECT = 0x113, 0x7B, 0x400, 0x401
_NIN_BALLOONHIDE, _NIN_BALLOONTIMEOUT, _NIN_BALLOONUSERCLICK = 0x403, 0x404, 0x405
_hwnd = None
_thread: threading.Thread | None = None
_refusal_said = False
_answered = threading.Event()   # Windows took or refused the staying icon
_stays = False                  # ...and which of the two


def stay() -> bool:
    """Put our icon near the clock, for a window about to be hidden. False
    when Windows refused it: the window must then not be hidden, nothing
    would bring it back."""
    if sys.platform != "win32" or _closed:
        return False
    _start()
    if not _hwnd:
        return False
    _answered.clear()
    ctypes.windll.user32.PostMessageW(ctypes.c_void_p(_hwnd), _STAY, 0, 0)
    return _answered.wait(5) and _stays


def leave() -> None:
    """The window is back: its icon goes."""
    if _hwnd:
        ctypes.windll.user32.PostMessageW(ctypes.c_void_p(_hwnd), _LEAVE, 0, 0)


def tell(title: str, text: str) -> None:
    """One message now, whatever the "Tell me" setting: an answer to what the
    user just did (where the hidden window went)."""
    if _hwnd and not _closed:
        _shows.put((title, text))
        _wake()


def _start() -> None:
    global _started
    with _lock:
        if _started:
            return
        _started = True
    global _thread
    ready = threading.Event()
    _thread = threading.Thread(target=_loop, args=(ready,), daemon=True, name="notify")
    _thread.start()
    ready.wait(5)
    if not _hwnd:
        # Windows refused the hidden window the messages need. Said once,
        # and tried again at the next end -- it used to stop every message
        # for the whole session without a word (hunt of 2026-10-31).
        with _lock:
            _started = False
        global _refusal_said
        if not _refusal_said:
            _refusal_said = True
            from . import console
            console.add("app", f"{APP_NAME}: " + tr(
                "Windows did not let {app} show its message when a download ends. "
                "The list still shows how each download ended."), "err")


def _wake() -> None:
    if _hwnd:
        ctypes.windll.user32.PostMessageW(ctypes.c_void_p(_hwnd), _SHOW, 0, 0)


def _loop(ready: threading.Event) -> None:
    global _hwnd
    from ctypes import wintypes as w
    user32, shell32, kernel32 = ctypes.windll.user32, ctypes.windll.shell32, ctypes.windll.kernel32

    class NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [("cbSize", w.DWORD), ("hWnd", w.HWND), ("uID", w.UINT), ("uFlags", w.UINT),
                    ("uCallbackMessage", w.UINT), ("hIcon", w.HICON), ("szTip", w.WCHAR * 128),
                    ("dwState", w.DWORD), ("dwStateMask", w.DWORD), ("szInfo", w.WCHAR * 256),
                    ("uVersion", w.UINT), ("szInfoTitle", w.WCHAR * 64), ("dwInfoFlags", w.DWORD),
                    ("guidItem", ctypes.c_byte * 16), ("hBalloonIcon", w.HICON)]

    LRESULT = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
    user32.DefWindowProcW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
    user32.DefWindowProcW.restype = LRESULT
    user32.CreateWindowExW.restype = w.HWND
    user32.LoadIconW.restype = w.HICON
    user32.LoadImageW.restype = w.HANDLE
    user32.LoadImageW.argtypes = [w.HINSTANCE, w.LPCWSTR, w.UINT, ctypes.c_int, ctypes.c_int, w.UINT]
    # Our own icon at the size of the notification area (SM_CXSMICON), else
    # the standard program icon.
    small = user32.GetSystemMetrics(49)
    icon = (user32.LoadImageW(None, str(ICON_FILE), 1, small, small, 0x10)
            or user32.LoadIconW(None, ctypes.c_void_p(32512)))
    user32.CreatePopupMenu.restype = w.HMENU
    user32.AppendMenuW.argtypes = [w.HMENU, w.UINT, ctypes.c_size_t, w.LPCWSTR]
    user32.TrackPopupMenu.argtypes = [w.HMENU, w.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                      w.HWND, ctypes.c_void_p]
    user32.DestroyMenu.argtypes = [w.HMENU]
    user32.SetForegroundWindow.argtypes = [w.HWND]
    user32.SetTimer.argtypes = [w.HWND, ctypes.c_size_t, w.UINT, ctypes.c_void_p]
    user32.KillTimer.argtypes = [w.HWND, ctypes.c_size_t]
    # Windows says it when Explorer started again: every icon is gone then.
    taskbar_back = user32.RegisterWindowMessageW("TaskbarCreated")
    own = {"on": False}         # the hidden app's icon
    mine = NOTIFYICONDATAW(cbSize=ctypes.sizeof(NOTIFYICONDATAW), uID=2)
    showing = {"on": False}
    nid = NOTIFYICONDATAW(cbSize=ctypes.sizeof(NOTIFYICONDATAW), uID=1)

    def remove() -> None:
        if showing["on"]:
            shell32.Shell_NotifyIconW(2, ctypes.byref(nid))          # NIM_DELETE
            showing["on"] = False

    def put_own() -> bool:
        mine.hWnd, mine.hIcon, mine.uCallbackMessage = _hwnd, icon, _CALLBACK
        mine.uFlags = 0x1 | 0x2 | 0x4 | 0x80                 # MESSAGE ICON TIP SHOWTIP
        mine.szTip = own_words()
        own["on"] = bool(shell32.Shell_NotifyIconW(0, ctypes.byref(mine)))
        if own["on"]:
            mine.uVersion = 4
            shell32.Shell_NotifyIconW(4, ctypes.byref(mine))
            user32.SetTimer(_hwnd, 1, 2000, None)            # the hover words follow
        return own["on"]

    def take_own() -> None:
        if own["on"]:
            user32.KillTimer(_hwnd, 1)
            shell32.Shell_NotifyIconW(2, ctypes.byref(mine))
            own["on"] = False

    def own_words() -> str:
        try:
            return hidden_words()[:127]
        except Exception:
            return APP_NAME

    def call(what: Callable[[], None] | None) -> None:
        """Not on this thread: the close box would freeze the icon with it."""
        def run() -> None:
            try:
                if what:
                    what()
            except Exception as problem:
                print(f"The icon near the clock could not do it: {problem}")
        threading.Thread(target=run, daemon=True).start()

    def menu(x: int, y: int) -> None:
        handle = user32.CreatePopupMenu()
        user32.AppendMenuW(handle, 0x1000, 1, tr("Open {app}"))      # DEFAULT
        user32.AppendMenuW(handle, 0, 2, tr("Quit"))
        user32.SetMenuDefaultItem(ctypes.c_void_p(handle), 1, 0)
        # In front first, or a click elsewhere would not close the menu
        # (Microsoft's page of TrackPopupMenu).
        user32.SetForegroundWindow(_hwnd)
        chosen = user32.TrackPopupMenu(handle, 0x100 | 0x2, x, y, 0, _hwnd, None)   # RETURNCMD
        user32.PostMessageW(ctypes.c_void_p(_hwnd), 0, 0, 0)
        user32.DestroyMenu(handle)
        if chosen == 1:
            call(on_click)
        elif chosen == 2:
            call(on_quit)

    def show(title: str, text: str) -> None:
        if own["on"]:
            # From the icon already there: a second one beside it, for the
            # same app, came and went.
            mine.uFlags = 0x1 | 0x2 | 0x4 | 0x10 | 0x80
            mine.szInfoTitle, mine.szInfo, mine.dwInfoFlags = title[:63], text[:255], 0x1
            shown = shell32.Shell_NotifyIconW(1, ctypes.byref(mine))           # NIM_MODIFY
            mine.uFlags, mine.szInfoTitle, mine.szInfo = 0x1 | 0x2 | 0x4 | 0x80, "", ""
            if shown:
                return
        remove()            # a new message replaces the one still up
        nid.hWnd = _hwnd
        nid.uFlags = 0x1 | 0x2 | 0x4 | 0x10                           # MESSAGE ICON TIP INFO
        nid.uCallbackMessage = _CALLBACK
        nid.hIcon = icon
        nid.szTip = APP_NAME
        nid.szInfoTitle = title[:63]
        nid.szInfo = text[:255]
        nid.dwInfoFlags = 0x1                                         # NIIF_INFO
        if shell32.Shell_NotifyIconW(0, ctypes.byref(nid)):           # NIM_ADD
            showing["on"] = True
            nid.uVersion = 4
            shell32.Shell_NotifyIconW(4, ctypes.byref(nid))           # NIM_SETVERSION
        else:
            # Refused (Explorer restarting, no tray): said once, as a refused
            # window is -- it was lost with no word (round 2 of the hunt, 2026-11-22).
            global _refusal_said
            if not _refusal_said:
                _refusal_said = True
                from . import console
                console.add("app", f"{APP_NAME}: " + tr(
                    "Windows did not show {app}'s message. "
                    "The list still shows how each download ended."), "err")

    def proc(hwnd, msg, wparam, lparam):
        if msg == _SHOW:
            while not _shows.empty():
                show(*_shows.get_nowait())
            return 0
        if msg == _STOP:
            take_own()
            remove()
            user32.PostQuitMessage(0)
            return 0
        if msg == _STAY:
            global _stays
            _stays = own["on"] or put_own()
            _answered.set()
            return 0
        if msg == _LEAVE:
            take_own()
            return 0
        if msg == _WM_TIMER and own["on"]:
            words = own_words()
            if words != mine.szTip:
                mine.szTip = words
                shell32.Shell_NotifyIconW(1, ctypes.byref(mine))
            return 0
        if msg == taskbar_back and own["on"]:
            take_own()              # still there: Windows refuses to add it twice
            if not put_own():
                call(on_click)      # no icon any more: the window comes back
            return 0
        if msg == _CALLBACK:
            event = lparam & 0xFFFF
            if (lparam >> 16) & 0xFFFF == 2:                 # our staying icon
                if event in (_NIN_SELECT, _NIN_KEYSELECT, _NIN_BALLOONUSERCLICK):
                    call(on_click)
                elif event == _WM_CONTEXTMENU:
                    menu(ctypes.c_short(wparam & 0xFFFF).value, ctypes.c_short((wparam >> 16) & 0xFFFF).value)
                return 0
            if event == _NIN_BALLOONUSERCLICK and on_click:
                try:
                    on_click()
                except Exception as problem:     # never kill the loop
                    print(f"Could not bring the window to the front: {problem}")
            if event in (_NIN_BALLOONUSERCLICK, _NIN_BALLOONTIMEOUT, _NIN_BALLOONHIDE):
                # The icon lives only as long as its box. A click from Windows'
                # notification list never comes back to us, even with the icon
                # kept 5 minutes (tried by the user, 2026-10-24); a click on
                # the box itself does (seen twice).
                remove()
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    wndproc = WNDPROC(proc)

    class WNDCLASSW(ctypes.Structure):
        _fields_ = [("style", w.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                    ("cbWndExtra", ctypes.c_int), ("hInstance", w.HINSTANCE), ("hIcon", w.HICON),
                    ("hCursor", w.HANDLE), ("hbrBackground", w.HBRUSH), ("lpszMenuName", w.LPCWSTR),
                    ("lpszClassName", w.LPCWSTR)]

    hinst = kernel32.GetModuleHandleW(None)
    klass = WNDCLASSW(lpfnWndProc=wndproc, hInstance=hinst, lpszClassName="TeleloadzaiNotify")
    user32.RegisterClassW(ctypes.byref(klass))
    _hwnd = user32.CreateWindowExW(0, "TeleloadzaiNotify", APP_NAME, 0, 0, 0, 0, 0,
                                   None, None, hinst, None)
    ready.set()
    if not _hwnd:
        return          # said by _start
    message = w.MSG()
    try:
        while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(message))
            user32.DispatchMessageW(ctypes.byref(message))
    finally:
        take_own()
        remove()


def close() -> None:
    """When the app closes: no icon may stay in the notification area. The
    loop's own thread removes it; we wait for that, a little."""
    global _closed, _timer
    # A grouping timer still running made a NEW icon after this, left behind
    # when the process ended (round 28): stopped, and nothing starts again.
    with _lock:
        _closed = True
        if _timer is not None:
            _timer.cancel()
            _timer = None
    if _hwnd:
        ctypes.windll.user32.PostMessageW(ctypes.c_void_p(_hwnd), _STOP, 0, 0)
    if _thread is not None:
        _thread.join(2)
