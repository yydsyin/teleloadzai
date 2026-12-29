"""Start Teleloadzai:  python -m teleloadzai

By default the app opens its own window, with its own title and icon, and no
browser is involved. The page inside is HTML, but the user never sees a
browser -- same idea as VS Code or Discord.

``--browser`` falls back to a normal browser tab, which is useful while
developing and on a machine where the window engine is missing.
"""

from __future__ import annotations

import argparse
import sys
import threading
import time

from . import appupdate, children, closing, commands, console, cookies, login, notify, runners, toolservers
from .config import APP_NAME, APP_VERSION
from .paths import ensure_dirs
from .server import QUEUE, claim, forget_if_once, holder_is_us, serve, start_background, tidy_list
from .texts import N, tr, tr_n

# The box Teleloadzai.pyw shows when the app cannot start. Here, because the
# text table is made from this folder's files; the launcher keeps an English
# copy for when this file is what broke.
START_FAILED = N("{app} could not start.")
START_DETAILS = N("The details are in {file}.")
START_UNKNOWN = N("an unknown error")

WINDOW_SIZE = (860, 900)
WINDOW_MINIMUM = (520, 560)
CARD_SIZE = (400, 320)                  # Teleloadzai's own update (appupdate.py)


def opening_place() -> tuple[int, int, int | None, int | None]:
    """Width, height, x, y of the window at start: WINDOW_SIZE when it fits
    the free screen above the taskbar, else that space minus a margin --
    never below WINDOW_MINIMUM -- and centred in it. Seen 2026-10-22 on the
    user's PC (175 % scaling): 866 free in height, the window opened 900 tall
    and its bottom edge went under the taskbar; at 846 tall, Windows still
    put its top at 125 (bottom 971), so the place is given too. Windows'
    work area is in the same unit as pywebview's sizes (both read 1463 wide
    that day). x and y are None when the free area cannot be read."""
    try:
        import ctypes
        from ctypes import wintypes
        area = wintypes.RECT()
        if not ctypes.windll.user32.SystemParametersInfoW(0x30, 0, ctypes.byref(area), 0):
            return (*WINDOW_SIZE, None, None)   # SPI_GETWORKAREA refused: the old way
    except (AttributeError, OSError):
        return (*WINDOW_SIZE, None, None)       # not Windows
    free_width, free_height = area.right - area.left, area.bottom - area.top
    margin = 20
    width = max(WINDOW_MINIMUM[0], min(WINDOW_SIZE[0], free_width - margin))
    height = max(WINDOW_MINIMUM[1], min(WINDOW_SIZE[1], free_height - margin))
    return (width, height, area.left + max(0, (free_width - width) // 2),
            area.top + max(0, (free_height - height) // 2))


def say_port_taken(port: int, show_box: bool, folders: OSError | None = None) -> None:
    """The second copy says why it opens nothing -- never a silent exit
    (decision 34). In a Windows box, because the app has no other screen.
    `folders`: not the port at all -- its data folders could not be made (a
    read-only stick): "port 8777 is in use" sent the user to Task Manager for
    nothing (round 37 of the hunt)."""
    if folders is not None:
        text = tr("{app} cannot start: it could not make its folders next to it ({why}). "
                  "Put {app} in a folder you can write in, such as Documents, then start it again.",
                  why=folders.strerror or folders)
        print(text)
        if show_box and sys.platform == "win32":
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, text, APP_NAME, 0x40)
        return
    # A frozen copy answers nothing and looked like "another program"; the
    # advice "--port and another number" then started a second copy on the
    # SAME data folder, whose start-up sweep takes the first one's running
    # downloads (round 18 of the hunt). Both cases now point at Task Manager.
    if holder_is_us(port):
        text = tr("{app} is already open. Look for its window in the taskbar. "
                  "If that window does not answer, end {app} in Task Manager, then start it again.")
    else:
        text = tr("{app} cannot start: port {port} is in use. It may be {app} itself, "
                  "open but not answering, or another program. End it in Task Manager, then start "
                  "{app} again.", port=port)
    print(text)
    if show_box and sys.platform == "win32":
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, APP_NAME, 0x40)   # "i" icon


def _close_words() -> tuple[str, str] | None:
    """The closing box's title and text (short: the user, 2026-12-22), or
    None when nothing runs and the window may close at once."""
    left, making = QUEUE.unfinished(), QUEUE.making()
    if not left:
        return None
    left -= making
    # A stopped recording still being made into its MP4 or MP3 does not come
    # back "ready to continue": closing ends that step (round 34 of the hunt).
    recording = tr_n(making, "1 recording is still being saved. If you close now, it stays a .ts file.",
                     "{n} recordings are still being saved. If you close now, they stay .ts files.") if making else ""
    if not left:
        return tr("{app} is still working"), recording
    text = tr_n(left, "If you hide {app}, the download continues.", "If you hide {app}, the downloads continue.")
    return (tr_n(left, "1 download is still running", "{n} downloads are not finished"),
            f"{text}\n{recording}".strip())


_asking = threading.Lock()              # one closing box at a time


def ask_before_closing(window) -> bool:
    """X during a download asks first (Phase 2 item 2, 2026-10-24): hide and
    go on, stop and close, or neither (the user, 2026-12-22). pywebview
    cancels the close when a `closing` handler returns False (read in its
    winforms code, 6.2.1)."""
    words = _close_words() if sys.platform == "win32" else None
    if words is None:
        return True
    if not _asking.acquire(blocking=False):
        return False                    # the box is already up
    try:
        hidden, owner = _hidden.is_set(), None
        if not hidden:
            try:
                owner = int(window.native.Handle.ToInt64())
            except Exception:
                pass                    # the box then stands alone, on top
        pressed = closing.ask(*words, [(closing.HIDE, tr("Hide")), (closing.STOP, tr("Stop and close")),
                                       (closing.CANCEL, tr("Cancel"))], owner)
    finally:
        _asking.release()
    if pressed == closing.HIDE and not hidden:
        # Not from this handler: the window engine waits for its answer.
        threading.Thread(target=_hide, args=(window,), daemon=True).start()
    return pressed == closing.STOP


_hidden = threading.Event()
_told = False                           # where the window went: said once a run


def _hide(window) -> None:
    """The window goes, its icon stays near the clock. Never without the
    icon: nothing on the screen would bring the window back."""
    global _told
    if not notify.stay():
        console.add("app", f"{APP_NAME}: " + tr(
            "Windows did not show {app}'s icon near the clock, so the window stays open."), "err")
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, tr(
            "Windows did not show {app}'s icon near the clock, so the window stays open."),
            APP_NAME, 0x30 | 0x10000 | 0x40000)
        return
    _hidden.set()
    window.hide()
    if not _told:
        _told = True
        notify.tell(tr("{app} is hidden"), tr("Click its icon near the clock to open it."))


def _hidden_words() -> str:
    """The hidden app's icon, on hover."""
    left = QUEUE.unfinished()
    return (tr_n(left, "{app}: 1 download running", "{app}: {n} downloads not finished") if left
            else tr("{app}: no download running"))


def open_window(port: int, httpd=None, setup_only: bool = False) -> int:
    """Open the native window. Falls back to the browser if it cannot.
    Returns the exit code: 1 when closing could not forget the log-ins."""
    try:
        import webview
    except ImportError:
        if setup_only:
            # The installer waits for this window: none can open, so it ends
            # now and the app asks the sites at its first start (tier A, 2026-12-14).
            print("The window engine (pywebview) is missing: no setup window.")
            return 1
        print("The window engine (pywebview) is missing -- using the browser.")
        return serve_and_close(port, True, httpd)

    httpd, url = start_background(port, httpd)
    if not setup_only:
        appupdate.after_start()         # what an update of the app itself did
    failed = False
    # Before any window exists: Windows names our messages after this id --
    # "Teleloadzai", where it said "Python" (seen by the user, 2026-10-24).
    notify.set_app_id()
    print(f"{APP_NAME} {APP_VERSION}  -  close the window to stop.")
    try:
        width, height, x, y = opening_place()
        if setup_only:
            # The installer's setup window: "Which sites do you use?" only,
            # not maximized; it closes itself on Done or Skip (server.py).
            from . import server
            server.SETUP_ONLY = True
            url = url.rstrip("/") + "/?setup=only"
        window = webview.create_window(
            APP_NAME, url,
            width=width, height=height, x=x, y=y,
            min_size=WINDOW_MINIMUM,
            # Opens maximized (the user, 2026-10-25, with the left menu of
            # model S1); the place above is where "Restore down" goes.
            maximized=not setup_only,
        )
        if setup_only:
            from . import server
            server.on_setup_finished = window.destroy
        else:
            # The update's card (the user, 2026-12-20): a small window of its
            # own in the middle of the screen; the installer's takes its place
            # (dev/installer.iss). Computed here: once the window engine runs,
            # Windows gives the same area in another unit.
            card_at = (None, None) if x is None else (x + (width - CARD_SIZE[0]) // 2, y + (height - CARD_SIZE[1]) // 2)
            appupdate.make_card = lambda: webview.create_window(
                tr("{app} update"), url.rstrip("/") + "/?card=update",
                width=CARD_SIZE[0], height=CARD_SIZE[1], x=card_at[0], y=card_at[1], resizable=False)
            window.events.closed += lambda: appupdate.shut_card()
        appupdate.close_window = window.destroy
        window.events.closing += lambda: ask_before_closing(window)
        # The log-in window goes with it: pywebview ends only when its LAST
        # window is gone (winforms on_close, 6.2.1), and closing the main one
        # during a log-in left downloads, servers and cookies running, the
        # close-down never reached (round 27 of the final hunt).
        # Keeping what it had read, as a window closed by hand does (round 28).
        window.events.closed += lambda: login.close_keeping()

        def to_front() -> None:
            """A click on the end-of-download message brings the window back
            (Phase 2 item 6) at the size it had: out of the taskbar if
            minimised, then in front. pywebview's restore() always sets the
            small size (winforms: WindowState Normal), so a maximized window
            came back 860 wide (the user, 2026-10-26). Windows' own
            SW_RESTORE brings a minimised window back as it was, maximized
            included; a window not minimised keeps its size."""
            try:
                import ctypes
                handle = ctypes.c_void_p(int(window.native.Handle.ToInt64()))
                if ctypes.windll.user32.IsIconic(handle):
                    ctypes.windll.user32.ShowWindow(handle, 9)        # SW_RESTORE
            except Exception:
                window.restore()    # no handle: the old way, it still comes back
            window.show()
            if _hidden.is_set():
                _hidden.clear()
                notify.leave()      # its icon near the clock goes with it

        notify.on_click = to_front
        # Quit, from the icon near the clock: the same question when a
        # download runs, then the same close-down as the window's X.
        notify.on_quit = window.destroy
        notify.hidden_words = _hidden_words
        if not setup_only:
            # Teleloadzai started again. pywebview shows a closed window
            # with no error and no effect: said as "closing" (False).
            gone = threading.Event()
            window.events.closed += lambda: gone.set()

            def show_again() -> bool:
                if gone.is_set():
                    return False
                to_front()
                return not gone.is_set()
            closing.listen(port, show_again)
        # A "Forget them" that Windows refused last time happens now, before
        # WebView2 takes hold of the folder again.
        login.forget_pending()
        login.drop_window_files(wait=0)     # left by a crash, or a key pulled out
        login.BROWSER_PROFILE.mkdir(parents=True, exist_ok=True)
        # Every site the log-in window visits keeps its data HERE, in a folder
        # of ours -- never in the user's real browser profile: beside the app,
        # or in Windows' temporary folder from a USB key (login._window_folder).
        # "Forget them" can wipe it in one go.
        webview.start(storage_path=str(login.BROWSER_PROFILE))
    finally:
        # "Forget when I close Teleloadzai" happens HERE, after the window
        # engine has stopped -- the one moment Windows releases the profile.
        failed = close_down()
        # While the port is still ours: a new start waits for it, so it can
        # never be using this folder.
        login.drop_window_files()
        httpd.shutdown()
        httpd.server_close()
    return 1 if failed else 0


def _tidy(between_runs: bool = True) -> None:
    try:
        tidy_list(between_runs)
    except Exception as problem:            # never block the start or the shutdown
        text = tr("The finished downloads could not be removed from the list ({why}).", why=problem)
        print(text)
        console.add("app", f"{APP_NAME}: {text}", "err")


def _clear_ytdlp_leftovers() -> None:
    """In the background: hundreds of folders would hold the start back."""
    if children.clear_ytdlp_leftovers():
        console.add("app", f"{APP_NAME}: " + tr(
            "Some temporary files of yt-dlp could not be removed. "
            "{app} tries again at the next start."), "err")


def _tidy_each_hour() -> None:
    """"After 1 day" must come true in a window left open for days too."""
    while True:
        time.sleep(3600)
        _tidy(between_runs=False)


def close_down() -> bool:
    """What closing does, in the window and in browser mode alike (browser
    mode skipped it all: "Forget when I close" kept the log-ins -- final
    hunt, 2026-12-02). True when the log-ins could not be forgotten."""
    failed = False
    # TikTokDownloader's and KS-Downloader's servers must not outlive us.
    # Both bind 0.0.0.0 and ask for no token, so one left running is a
    # door open on the network -- exactly what decision 21 forbids for
    # our own.
    # Every download first: one left running went on unseen, and yt-dlp
    # wrote its cookie jar back AFTER the forget below (2026-10-18).
    stopped = QUEUE.stop_all()
    if stopped:
        print(f"{stopped} download(s) stopped.")
    # The Console's command too: only Windows' job object ended it, and
    # one Windows refused to bind went on after the app (round 17).
    try:
        if commands.stop():
            print("The Console's command was stopped.")
    except Exception as problem:            # never block the shutdown
        print(f"Could not stop the Console's command: {problem}")
    # The user's choice for the list (Settings, 2026-12-22), once every
    # download is stopped: what is unfinished stays, to continue.
    _tidy()
    notify.close()          # no icon may stay in the notification area
    for server in toolservers.ALL:
        if server.stop_now():
            print(f"{server.name}'s server stopped.")
    # The per-run cookie copies of reads and downloads still running:
    # their own clean-up never runs once the app is closing. A title read
    # left a whole jar there on 2026-11-05, kept 4 days until the next
    # start (found 2026-11-10). Downloads are stopped above, first.
    cookies.clear_run_copies()
    try:
        forget_if_once()
    except Exception as problem:            # never block the shutdown
        print(f"Could not forget the log-ins: {problem}")
        # The console closes at once on a clean exit, so this line could
        # never be read: a non-zero code makes Teleloadzai.bat pause.
        failed = True
        # Started with no console (Teleloadzai.pyw): the line above reaches
        # nobody, and the log-ins stayed saved without a word (tier A check,
        # 2026-12-08). Said in a Windows box instead.
        if sys.stdout is None and sys.platform == "win32":
            import ctypes
            ctypes.windll.user32.MessageBoxW(
                None, tr("{app} could not forget your log-ins ({why}). "
                         "They are still saved: forget them on the Sites page.",
                         why=cookies.redact(str(problem))), APP_NAME,
                0x30 | 0x40000 | 0x10000)   # warning icon, on top, in front: never hidden behind
    return failed


def serve_and_close(port: int, open_browser: bool, httpd=None) -> int:
    """Browser mode: the tab's server until Ctrl+C, then the same close."""
    try:
        serve(port=port, open_browser=open_browser, httpd=httpd)
    finally:
        failed = close_down()
    return 1 if failed else 0


RUNNING_MUTEX = "Teleloadzai-app"     # the installer's AppMutex (dev/installer.iss)
_running = None


def _say_running() -> None:
    """A Windows mutex that lives as long as the app: the installer and the
    uninstaller look for it and ask the user to close Teleloadzai first,
    instead of replacing files the app is using. Windows frees it when the
    process ends, even after a crash. Not made: the installer cannot warn,
    nothing else changes."""
    global _running
    try:
        import ctypes
        _running = ctypes.windll.kernel32.CreateMutexW(None, False, RUNNING_MUTEX)
    except (AttributeError, OSError):
        _running = None


def main() -> int:
    # A sentence in the chosen language, printed in a console whose code
    # page lacks its letters (Chinese in a French console), stopped the app
    # with an error (seen in a test, 2026-12-12): such a letter prints as "?".
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError, OSError):
            pass            # pythonw has no console (None), or not a text stream
    parser = argparse.ArgumentParser(prog="teleloadzai")
    parser.add_argument("--port", type=int, default=8777)
    parser.add_argument("--browser", action="store_true",
                        help="open a browser tab instead of the app window")
    parser.add_argument("--no-browser", action="store_true",
                        help="only run the server, open nothing")
    parser.add_argument("--install-tools", metavar="SITES",
                        help="for the installer: install the programs of these sites, then exit")
    parser.add_argument("--progress-file", metavar="FILE",
                        help="with --install-tools: where the installer reads the progress")
    parser.add_argument("--setup", action="store_true",
                        help="for the installer: the window asking which sites, then exit")
    args = parser.parse_args()

    # The installer's sites page (step 6): no window, no server, no port.
    if args.install_tools is not None:
        if not args.progress_file:
            return 2
        from . import setup_tools
        ensure_dirs()
        return setup_tools.run(args.install_tools, args.progress_file)

    # The port FIRST: one Teleloadzai at a time. A second copy stops here,
    # before the lines below touch the first copy's log-ins.
    try:
        ensure_dirs()
    except OSError as problem:
        say_port_taken(args.port, show_box=not args.no_browser, folders=problem)
        return 1
    try:
        httpd = claim(args.port)
    except OSError:
        httpd = None
        if not (args.no_browser or args.browser or args.setup):
            # Already open, hidden or not: its window comes back (2026-12-22).
            shown = closing.show_the_other(args.port)
            if shown:
                return 0
            # Closing right now (stopping its downloads takes some seconds):
            # we wait for its place, then open.
            ends = time.monotonic() + 12
            while shown is None and httpd is None and time.monotonic() < ends:
                time.sleep(0.4)
                try:
                    httpd = claim(args.port)
                except OSError:
                    pass
        if httpd is None:
            say_port_taken(args.port, show_box=not args.no_browser)
            return 1
    _say_running()

    # "Forget when I close" also has to survive NOT being closed properly.
    # A crash, Task Manager, or a PC switched off at the wall all skip the
    # shutdown path, and the cookies would then outlive the session they were
    # promised to. Wiping here as well means the promise costs one extra
    # start, never a leak. (Found 2026-09-22 by killing the app and finding
    # data/cookies.txt still there.)
    try:
        forget_if_once()
    except Exception as problem:
        # Said on the Console page too: a print reaches no one in the app's
        # window (silent-failure hunt, 2026-11-22).
        text = tr("Your log-ins from the last run could not be forgotten ({why}). "
                  "They are still saved: forget them on the Sites page.", why=problem)
        print(text)
        console.add("app", f"{APP_NAME}: {text}", "err")
    # What a forced stop of yt-dlp left on the disk (children.py).
    threading.Thread(target=_clear_ytdlp_leftovers, daemon=True).start()
    # The per-run cookie copies a crash left behind (cookies.for_one_run).
    # One that cannot be deleted is a copy of a log-in left on the disk:
    # said, not passed over (round 17 of the hunt).
    held = cookies.clear_run_copies()
    if held < 0:
        console.add("app", f"{APP_NAME}: " + tr(
            "The folder data/cookie-runs could not be read, so copies of your log-ins "
            "may be left in it. {app} tries again at the next start."), "err")
    elif held:
        console.add("app", f"{APP_NAME}: " + tr_n(
            held,
            "1 copy of your log-ins in data/cookie-runs could not be deleted (held by "
            "another program). {app} tries again at the next start.",
            "{n} copies of your log-ins in data/cookie-runs could not be deleted (held by "
            "another program). {app} tries again at the next start."), "err")
    # And the hidden work folders of downloads a crash cut off: what they
    # finished goes to the user's folder, the rest is deleted.
    try:
        rescued = runners.sweep_work_folders()
        files = [path.name for owner, path in rescued if path.is_file()]
        stuck = [str(path) for owner, path in rescued if path.is_dir()]
        # Said in the Console too: the console window is hidden from the user.
        if files:
            text = tr("Kept from downloads cut off last time: {files}", files=", ".join(files))
            print(text)
            console.add("app", f"{APP_NAME}: {text}", "note")
        if stuck:
            text = tr("Some files of downloads cut off last time could not be moved "
                      "(still in use?). They stay in {folders}. {app} tries again at the next start.",
                      folders=", ".join(stuck))
            print(text)
            console.add("app", f"{APP_NAME}: {text}", "err")
    except Exception as problem:
        rescued = []
        text = tr("The unfinished downloads of last time could not be cleaned up ({why}). "
                  "{app} tries again at the next start.", why=problem)
        print(text)
        console.add("app", f"{APP_NAME}: {text}", "err")   # round 2 of the hunt, 2026-11-22
    # A site refused since (Netflix) must not keep the cookies it had.
    try:
        dropped = cookies.drop_unsupported()
        if dropped:
            print(f"{dropped} cookies of sites no longer supported were removed.")
    except Exception as problem:
        text = tr("The cookies of sites no longer supported could not be removed ({why}). "
                  "{app} tries again at the next start.", why=problem)
        print(text)
        console.add("app", f"{APP_NAME}: {text}", "err")
    # The list of the last run, after the sweep above has moved what cut-off
    # downloads finished: only now is the port ours (decision 21).
    QUEUE.load()
    # A PC switched off with Teleloadzai open skips the close-down: the list
    # is tidied now, before the files saved from a crash come in.
    _tidy()
    # The rows whose work folder still holds a file that could not be moved:
    # never called done (round 19 -- a post went green with a file stuck).
    stuck = set()
    for owner, path in rescued:
        if not owner:
            try:
                stuck.add((path / runners._JOB_MARK).read_text(encoding="utf-8").strip())
            except OSError:
                pass
    QUEUE.rescued([(owner, path) for owner, path in rescued if owner], stuck)
    threading.Thread(target=_tidy_each_hour, daemon=True).start()

    if args.no_browser or args.browser:
        # --no-browser wins: "only run the server, open nothing" (round 30).
        return serve_and_close(args.port, args.browser and not args.no_browser, httpd)
    return open_window(args.port, httpd, setup_only=args.setup)


if __name__ == "__main__":
    raise SystemExit(main())
