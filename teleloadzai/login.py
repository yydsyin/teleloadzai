"""Log in inside Teleloadzai, instead of exporting a file by hand.

**Why this exists.** The other road -- export `cookies.txt` from the browser --
works, and it is what the leading open-source downloader does. But it has two
faults that no amount of good wording fixes:

* A browser export holds **every site you are logged into**. yt-dlp's own FAQ
  warns not to let such a file fall into the wrong hands. `cookies.py` now
  filters it, but the whole file still had to be read to do that.
* The cookies go stale. Sites rotate them on any open tab, so the documented
  recipe is "open a private window, log in, export, close the window".

Logging in here fixes both at the source. We only ever receive the cookies of
the one site the user logged into, and they are taken the moment they are
created. This is what the commercial downloaders do, and it is what users
recognise.

**How it works.** Decision 25 already gave us a real Chromium window
(pywebview + WebView2). A second window is opened on the site; the user logs
in exactly as in a browser; WebView2's own CookieManager hands the cookies
back -- including the `httpOnly` ones, which are the session cookies and which
JavaScript can never read. Proven 2026-09-22: 7 cookies, 6 of them httpOnly.

**What it is NOT.** No password is read, typed, stored or seen by us. The
login page is the site's own page, in the site's own window. We ask for the
cookies afterwards, the same thing the browser would keep anyway.
"""

from __future__ import annotations

import hashlib
import re
import shutil
import tempfile
import threading
import time
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

from . import cookies, signs
from .platforms import PLATFORMS

# The profile of the login window: its own folder, inside ours, so nothing
# touches the user's real browser and everything can be deleted in one go.
from .paths import DATA_DIR
from .texts import N, tr


def _window_folder(data: Path, temp: Path) -> Path:
    """Where the window engine keeps its own files: beside the app, or in
    Windows' temporary folder when the app is on another drive (a USB key).

    WebView2 writes about 14 MB in 135 small files while it works, and waits
    for each. On a real USB key (2026-12-24) a click took up to 7.9 s with
    them on the key, 0.005 s with them on the PC. The window is private: no
    log-in is ever in there (they are in `data/cookies.txt`, on the key).
    Deleted when the app closes (`drop_window_files`)."""
    if data.drive.lower() == temp.drive.lower():
        return data / "login-profile"
    mark = hashlib.sha256(str(data).lower().encode("utf-8")).hexdigest()[:8]
    return temp / f"Teleloadzai-window-{mark}"


BROWSER_PROFILE = _window_folder(DATA_DIR, Path(tempfile.gettempdir()))

# Sites whose front page does not lead to a login. Everything else is derived
# from `platforms.py`, so a new platform needs no line here.
_LOGIN_URL = {
    "youtube": "https://accounts.google.com/ServiceLogin?service=youtube",
    "instagram": "https://www.instagram.com/accounts/login/",
    "facebook": "https://www.facebook.com/login/",
    "twitter": "https://x.com/login",
    "reddit": "https://www.reddit.com/login/",
    "bilibili": "https://passport.bilibili.com/login",
    "weibo": "https://passport.weibo.com/sso/signin",
    "twitch": "https://www.twitch.tv/login",
    # Added 2026-09-23 so the window opens ON the log-in, not on a front page
    # where the user has to hunt for the button. Each one probed that day
    # (plain request, where it lands, its title) and kept only with evidence
    # that it IS a log-in page:
    #   tiktok       title "Log in | TikTok"
    #   xiaohongshu  its own /explore redirected there
    #   vimeo        title "Log in to Vimeo"
    #   rumble       lands on auth.rumble.com, "Rumble Auth", and its address
    #                carries redirect_uri=https://rumble.com/ -- it sends the
    #                user back to the site once logged in
    #   soundcloud   title "... sign-in ..."
    #   bandcamp     title "Log in | Bandcamp"
    #   mixcloud     title "Login | Mixcloud"
    #   archive      /account/login redirected there by the site itself
    # A plain request was NOT enough for the next six: Pinterest, Dailymotion
    # and Odysee answer 200 even for a page that does not exist (control run
    # the same day). So they were opened in WebView2 itself, our window's
    # engine, and kept on what was drawn:
    #   pinterest    title "Pinterest Login", a password box on screen
    #   dailymotion  title "Connexion - Dailymotion"
    #   odysee       the "Se connecter" form (email first, no password yet)
    #   ted          the address TED's own "SIGN IN" button points to
    #   niconico     lands on /spa/login/, title "ログイン", a password box
    # Douyin keeps its front page on purpose: the log-in QR code is already
    # drawn there, and sso.douyin.com just sends the window back to it.
    # TED and Niconico live on another sub-domain; `_needs_moving` takes the
    # window back to the main site before reading, so nothing is missed.
    # ⚠️ Kuaishou is NOT here any more. Its passport page was, for an hour:
    # the user scanned the QR code, logged in, and the page never went back
    # to the site, so the window waited for nothing (2026-09-23). The site's
    # own log-in is a pop-up on www.kuaishou.com -- see _PRESS_LOGIN.
    "tiktok": "https://www.tiktok.com/login",
    "pinterest": "https://www.pinterest.com/login/",
    "dailymotion": "https://www.dailymotion.com/signin",
    "odysee": "https://odysee.com/$/signin",
    "ted": "https://auth.ted.com/users/new?context=ted.www%2Fnav",
    "niconico": "https://account.nicovideo.jp/login",
    "xiaohongshu": "https://www.xiaohongshu.com/login",
    "vimeo": "https://vimeo.com/log_in",
    "rumble": "https://rumble.com/login.php",
    "soundcloud": "https://soundcloud.com/signin",
    "bandcamp": "https://bandcamp.com/login",
    "mixcloud": "https://www.mixcloud.com/login/",
    "archive": "https://archive.org/account/login",
    # 2026-11-28 (a site added the day before): a plain request lands on it,
    # its title "LinkedIn Login, Sign in | LinkedIn".
    "linkedin": "https://www.linkedin.com/login",
}

# Sites added 2026-11-27 whose yt-dlp reader never uses cookies (read in its
# source that day: bluesky.py, huya.py, zhihu.py, snapchat.py -- no cookie, no
# log-in code). A log-in there would be a button with nothing behind it
# (decision 40), and Bluesky's front-page fallback ("www.bsky.app") does not
# even exist (no connection, probed 2026-11-28). Not offered.
_NO_LOGIN = {"bluesky", "huya", "zhihu", "snapchat"}

# Sites whose log-in is a pop-up on the front page: we press the site's own
# button, so the user sees the log-in straight away. If the site renames it,
# nothing breaks -- the user sees the front page and its log-in panel.
_PRESS_LOGIN = {
    # (the button, the pop-up it opens). Seen 2026-09-23 in WebView2: the
    # side panel "登录即可享受" holds a "立即登录" button (class
    # `sidebar-login-b...`); clicking it draws `login-modal ... modal-dialog`
    # with the QR code, address unchanged.
    # ⚠️ A click the moment the page says "loaded" can do nothing -- the page
    # is not drawn yet. Seen the same day: pressed once, pop-up not there. So
    # the pop-up is CHECKED, and the button pressed again until it shows.
    "kuaishou": ("document.querySelector('[class*=sidebar-login]')",
                 "document.querySelector('[class*=login-modal]')"),
}
_PRESS_TRIES = 8

# What the user must know while the window seems to do nothing (decision 33).
# Douyin, 2026-09-26: its QR pop-up opened BY ITSELF in 6 runs of 6, after
# 14, 16, 16, 18, 18 and 32 s; scripted clicks (the 登录 button, the pop-up's
# close icon) changed nothing. So no press -- the wait is said instead.
_LOGIN_HINT = {
    "douyin": N("Douyin shows its QR code by itself after about 15 to 30 seconds. "
                "Scan it with the Douyin app."),
}

# The cookies that exist only once logged in. Where the address never
# changes after a log-in (a pop-up, a QR code), their arrival is the only
# sign the user is in. ONLY names seen on a real log-in (decision 38).
_SESSION_COOKIES = {
    # 2026-09-23, the user's own QR log-in: `userId` and
    # `kuaishou.web.api_st` on .kuaishou.com. Neither was among the 9
    # cookies of a visit without an account, recorded the same afternoon.
    "kuaishou": ("userId", "kuaishou.web.api_st"),
    # 2026-09-26, the user's own QR log-in, cookie NAMES recorded every 2 s:
    # 33 cookies from the visit and the QR pop-up, then at the log-in 18 at
    # once, `sessionid` and `sid_tt` among them -- neither existed before.
    # Douyin's QR sits on its front page, so without these the window never
    # closed by itself (the user had to close it, and the log-in had in fact
    # not finished: his file held no `sessionid`).
    "douyin": ("sessionid", "sid_tt"),
}

# Each site's "badge": the cookie it hands only to a logged-in user. The
# log-in button is green while the badge is in our file, red once its end
# date has passed, and shows nothing without it (asked by the user
# 2026-09-25: no grey "maybe"). ONLY names with evidence (decision 38):
# yt-dlp's own "is this user logged in?" code, read 2026-09-25 in its source
# of 2026-09-16 -- or a real log-in seen here.
_BADGES = {
    "youtube": ("SAPISID", "__Secure-3PAPISID"),  # youtube/_base.py, _has_auth_cookies
    "bilibili": ("SESSDATA",),                    # bilibili.py, is_logged_in
    "tiktok": ("sid_tt",),                        # tiktok.py, its auth_cookie
    "instagram": ("sessionid",),                  # instagram.py, _AUTH_COOKIE_NAME
    "twitter": ("auth_token",),                   # twitter.py, is_logged_in
    "reddit": ("reddit_session",),                # reddit.py, _is_logged_in
    "twitch": ("auth-token",),                    # twitch.py, gql_auth
    "niconico": ("user_session",),                # niconico.py, is_logged_in
    "linkedin": ("li_at",),                       # linkedin.py, raise_login_required without it (read 2026-11-28)
    "kuaishou": _SESSION_COOKIES["kuaishou"],     # seen on the user's log-in
    "douyin": _SESSION_COOKIES["douyin"],         # seen on the user's log-in
}

# What a tool needs BEFORE it can work on a site, told on the card before the
# user presses Download (asked 2026-09-26: a Douyin link waited 100 s for an
# error). ONLY what was seen (decision 38) -- the audit of 2026-09-26: every
# site, every tool, a public link, NO cookies. A site not listed is either
# proven to work without a log-in, or not proven at all: nothing is said.
#   "login": the tool refused without cookies, and a real log-in worked.
#   "visit": fresh cookies from one visit are enough -- no account needed.
#   "asked": the tool itself asked for an account; never tried with one.
# The lines and their evidence: the "before_download" part of the sign list
# (signs.py, teleloadzai/signs.json), which every user's app reads from
# GitHub -- a change the quality check finds reaches users after a review,
# without a new release (2026-11-18; until then a table written here).


def need(platform_id: str, tool_id: str, cookies_on: bool) -> dict | None:
    """What this tool needs on this site before it can work, or None.

    `met` is True when the site is logged in by the same rule as its sign in
    Settings (`_sign`: the badge, or for a site with none the finished
    log-in window) AND cookies are switched on. A "visit" need is said as a
    reminder only while the site has no cookie at all (`visited`).
    """
    kind = (signs.get("before_download", platform_id, tool_id) or {}).get("need")
    if kind is None:
        return None
    return _need_state(platform_id, kind, cookies_on)


def if_refused(platform_id: str, cookies_on: bool) -> dict | None:
    """The same answer for a site that normally needs nothing, used by the
    card only once the site has refused this very link and asked for a log-in
    (YouTube's robot check): its card said "log in here" with no button (the
    user, 2027-01-02). None for a site with no log-in page."""
    if not login_url(platform_id):
        return None
    try:
        return _need_state(platform_id, "asked", cookies_on)
    except (OSError, ValueError):
        # The cookie file is damaged or held: asked for EVERY link, this must
        # never stop one from being read. Not logged in as far as anyone can
        # tell; the Sites page says what is wrong with the file.
        return {"kind": "asked", "logged_in": False, "cookies_on": cookies_on,
                "visited": False, "met": False, "tried": False}


def _need_state(platform_id: str, kind: str, cookies_on: bool) -> dict:
    platform = next((p for p in PLATFORMS if p.id == platform_id), None)
    dates = cookies.site_dates()
    state = (_sign(platform, dates, _history().get(platform_id, {}), time.time())[0]
             if platform else "none")
    logged_in = state == "logged_in"
    # Any cookie of the site at all: for a "visit" need, the visit is done
    # -- the TikTok tip showed on every link with TikTok cookies saved
    # (review of 2026-09-28).
    # Not from cookies all past their date: the reminder went and the sign
    # said "Visited" for a visit long expired (round 17 of the hunt).
    now = time.time()
    visited = bool(platform and any(_alive(dates[d], now) for d in platform.domains if d in dates))
    # A log-in done in the window, not proven yet (blue until proven, round
    # 20): the card says so instead of asking for a log-in again.
    return {"kind": kind, "logged_in": logged_in, "cookies_on": cookies_on,
            "visited": visited, "met": logged_in and cookies_on,
            "tried": tried_unproven(platform_id)}


def logged_in(platform_id: str, cookies_on: bool) -> bool:
    """The site is logged in by the rule of its sign (`_sign`) AND the user's
    log-ins are on -- what decides yutto's highest quality on the card."""
    if not cookies_on:
        return False
    platform = next((p for p in PLATFORMS if p.id == platform_id), None)
    if platform is None:
        return False
    state = _sign(platform, cookies.site_dates(), _history().get(platform_id, {}), time.time())[0]
    return state == "logged_in"


_lock = threading.Lock()        # one login window at a time, never two

# How long we wait for a page WE asked for to finish loading. pywebview's own
# limit is 20 seconds and it is not enough for a heavy site, which is how a
# working window came back as "Main window failed to start".
LOAD_PATIENCE = 60


class LoginError(RuntimeError):
    """The login window cannot run, with a sentence saying why."""


def login_url(platform_id: str) -> str | None:
    """Where to send the user for this platform (None: no log-in offered)."""
    if platform_id in _NO_LOGIN:
        return None
    if platform_id in _LOGIN_URL:
        return _LOGIN_URL[platform_id]
    for platform in PLATFORMS:
        if platform.id == platform_id and platform.domains:
            return f"https://www.{platform.domains[0]}/"
    return None


def tried_unproven(platform_id: str) -> bool:
    """A log-in was done in the window for a site with no known log-in
    cookie, and no download has proven it yet. After a download, such a
    success says nothing about what the site needs (never "a visit is
    enough") -- it may be the proof instead (`prove`)."""
    # "closed" too: a window closed by hand with cookies kept may hold a
    # log-in, and was taken for a plain visit -- "a visit is enough" was
    # learned from it (round 21 of the hunt).
    # And a cookie of it still alive: all past their date, the log-in is gone
    # and "Log in" must lead again, not Retry (round 22 of the hunt).
    return (platform_id not in _BADGES
            and _history().get(platform_id, {}).get("how") in ("auto", "button", "closed")
            and site_state(platform_id) == "visited")


def prove(platform_id: str, refused_for_login: bool) -> bool:
    """A download with the cookies of a tried log-in worked. It proves the
    log-in only when this very link was refused for an account before (a
    Retry of a row that failed "needs a log-in"): a public video downloads
    without one, and the sign list's "asks for an account" was seen on other
    links (round 21 -- it "proved" a log-in made of a visit's cookies).
    Then the sign turns green. True when proven."""
    if not refused_for_login:
        return False
    _remember(platform_id, "proven")
    return True


def close_keeping() -> int:
    """The app is closing during a log-in: the cookies the window's watcher
    already read are kept, as when the user closes the window by hand
    (decision 36), then the window is shut. Returns how many were kept."""
    global _window, _open_for, _shutting
    with _lock:
        _shutting = True                # a window still being created is shut by open_for
        window, platform_id, read = _window, _open_for, list(_last_read)
        _window, _open_for = None, ""
        _last_read.clear()
    if window is None:
        return 0
    kept = 0
    try:
        kept = cookies.merge_lines(read) if read else 0
        _report(platform_id, kept, "closed")
    except Exception as problem:
        _report(platform_id, 0, "closed", cookies.redact(str(problem)))
    try:
        window.destroy()
    except Exception:
        pass                            # already gone
    return kept


def site_state(platform_id: str) -> str:
    """One site's state now, by the same rule as its sign: "logged_in",
    "expired", "visited" or "none" (`needs.py` reads it after a download)."""
    platform = next((p for p in PLATFORMS if p.id == platform_id), None)
    if platform is None:
        return "none"
    return _sign(platform, cookies.site_dates(), _history().get(platform_id, {}), time.time())[0]


def choices() -> list[dict]:
    """The platforms worth offering a login for, for the page to draw.

    Each carries a `state` for its button's sign -- green, red or nothing,
    never a grey "maybe" (the user, 2026-09-25):
      "logged_in" -- the site's badge (`_BADGES`) is in our file. For a site
                     with no known badge: a download that this link's
                     refusal needed worked with the cookies ("proven",
                     2026-11-23 -- the window's end alone stays "visited")
      "expired"   -- the badge is there but past its end date (for a site
                     with no badge: every dated cookie is)
      "visited"   -- the site's cookies are here but no log-in: a visit
                     (2026-10-25; until then "none" -- a visit is no log-in,
                     but it is what TikTok and Douyin need)
      "none"      -- no cookie of the site at all.
    `badge` says which of the two ways decided it, for the words.
    ⚠️ A site can end a session before its date (log out elsewhere), and a
    badge with no date (Kuaishou's) never turns red: that cannot be seen
    without asking the site, so "expired" is about the date only.
    ⚠️ Until 2026-09-25 the finished window alone made it green: TikTok was
    green with no `sid_tt` in the file -- not logged in.
    """
    dates = cookies.site_dates()
    history = _history()
    now = time.time()
    offered = []
    for platform in PLATFORMS:
        if not platform.is_supported:
            continue
        url = login_url(platform.id)
        if not url:
            continue
        seen = history.get(platform.id, {})
        state, latest = _sign(platform, dates, seen, now)
        offered.append({"id": platform.id, "name": tr(platform.name), "url": url,
                        "state": state, "since": seen.get("at", 0),
                        "ends": latest, "badge": platform.id in _BADGES,
                        # a log-in tried in the window, not proven (round 21)
                        "tried": platform.id not in _BADGES and state == "visited"
                                 and seen.get("how") in ("auto", "button", "closed")})
    return offered


def _alive(entry: dict, now: float) -> bool:
    """A site's cookies still count: some end later, or only session cookies
    (0: their end nobody can tell)."""
    latest = entry.get("latest", 0.0)
    return not latest or latest > now


def knows(platform_id: str) -> bool:
    """Is this site's log-in cookie known? Else its sign stays "visited"
    after a real log-in too, until a download proves it (decision 36)."""
    return platform_id in _BADGES


def _sign(platform, dates: dict, seen: dict, now: float) -> tuple[str, float]:
    """One site's log-in state -- "logged_in", "expired", "visited" or "none" -- and the
    latest end date it rests on. ONE rule for the Settings sign and the
    download card: the card read the badge only, so Vimeo (no known badge,
    the window saw the log-in finish) was green in Settings while its card
    said "log in" -- a loop (review of 2026-09-28)."""
    # "visited" (the user's idea, 2026-10-25): the site's cookies are here,
    # but no log-in -- a visit, which is all TikTok and Douyin need (§4).
    # A fact said in words, not a "maybe": the cookies are in our file.
    mine = [dates[d] for d in platform.domains if d in dates]
    # A visit whose cookies are all past their date is no visit (round 17).
    visit = any(_alive(m, now) for m in mine)
    if platform.id in _BADGES:
        ends = cookies.badge_dates(platform.domains, _BADGES[platform.id])
        latest = max(ends or [0.0])
        if ends is None:
            return ("visited" if visit else "none"), latest
        if all(0 < when < now for when in ends):
            return "expired", latest
        return "logged_in", latest
    latest = max((m["latest"] for m in mine), default=0.0)
    if not mine:
        return "none", latest
    # A site with no known log-in cookie is green only once a download that
    # needed an account worked with its cookies ("proven"). The window
    # closing when the page left the log-in address proved nothing: the
    # Vimeo logo, "Forgot password" or "Join" closed it and the app said
    # "Logged in" (round 20 of the hunt; the user's choice, 2026-11-23:
    # blue until proven). "auto" / "button" stay blue "Visited".
    if seen.get("how") != "proven":
        return ("visited" if visit else "none"), latest
    if latest and latest < now:
        return "expired", latest
    return "logged_in", latest


# How each site's last log-in ended: {platform id: {"how": ..., "at": ...}}.
# Only ids, words and dates -- never a cookie (hard rule 1).
HISTORY_FILE = DATA_DIR / "logins.json"
# One at a time, reads too: on Windows a read and a replace of the same file
# refuse each other (seen on this PC 2026-11-01), and a refused read gives {},
# which the next log-in would save as the whole history.
_history_lock = threading.RLock()
_history_said = False           # a damaged logins.json, said once
_history_stuck = False          # not readable: never written over


def _history() -> dict:
    import json
    import os
    global _history_said, _history_stuck
    with _history_lock:
        said = ""
        try:
            data = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("not a table")
        except FileNotFoundError:
            data = {}
        except ValueError:
            # Damaged: kept under a name of its own and said in the Console,
            # never rebuilt from nothing in silence by the next log-in (hunt
            # of 2026-11-08, as settings.json and needs.json).
            aside, number = HISTORY_FILE.with_name("logins (unreadable).json"), 2
            while aside.exists():
                aside, number = HISTORY_FILE.with_name(f"logins (unreadable {number}).json"), number + 1
            try:
                os.replace(HISTORY_FILE, aside)
            except OSError as problem:
                said = tr("{app}: {file} is damaged and could not be set aside ({why}): the Sites page "
                          "does not show how you logged in, and new log-ins are not noted in it.",
                          file=HISTORY_FILE.name, why=problem.strerror)
            else:
                from . import console
                console.add("app", tr("{app}: {file} was damaged. It was kept as {kept}; the Sites "
                                      "page forgets how you logged in.",
                                      file=HISTORY_FILE.name, kept=aside.name), "err")
                data = {}
        except OSError as problem:
            # Held by another program: an empty history now, never written
            # over the real one by the next log-in (hunt of 2026-11-08).
            said = tr("{app}: {file} could not be read ({why}): the Sites page does not show how you "
                      "logged in, and new log-ins are not noted in it.",
                      file=HISTORY_FILE.name, why=problem.strerror)
        if said:
            _history_stuck = True
            if not _history_said:       # read often: said once, not each time
                _history_said = True
                from . import console
                console.add("app", said, "err")
            return {}
        _history_stuck = _history_said = False      # readable again: a later problem is said too
        return data


def _remember(platform_id: str, how: str) -> None:
    import json
    import os
    with _history_lock:
        history = _history()
        if _history_stuck:
            return          # said by _history: the real file is kept as it is
        history[platform_id] = {"how": how, "at": time.time()}
        # To a temporary file first, then put in place, as every other file
        # of ours: written straight, a cut write would leave half a file.
        temp = HISTORY_FILE.with_name(HISTORY_FILE.name + ".tmp")
        try:
            HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
            temp.write_text(json.dumps(history, indent=2), encoding="utf-8")
            os.replace(temp, HISTORY_FILE)
        except OSError as problem:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass
            # A sign, not a need: the cookies are saved. Said, not swallowed
            # (hunt of 2026-11-08): the Sites page will not show how or when.
            from . import console
            console.add("app", tr("{app}: the log-in is saved, but {file} could not be written ({why}): "
                                  "the Sites page will not show when it was made.",
                                  file=HISTORY_FILE.name, why=problem.strerror), "err")


def forget_history() -> None:
    """With the cookies gone, no site may still look logged in."""
    with _history_lock:
        HISTORY_FILE.unlink(missing_ok=True)


def unavailable_reason() -> str | None:
    """Why logging in here is impossible right now, or None when it works.

    Two real cases, and both must be said rather than shown as a dead button
    (decisions 15 and 34): the window engine is missing, or Teleloadzai was
    started with ``--browser`` and has no window of its own to attach to.
    """
    try:
        import webview
    except ImportError:
        return tr("the window engine is not installed, so {app} cannot open "
                  "a log-in window. Import a cookies.txt instead")
    if not webview.windows:
        return tr("{app} is running in a browser tab, not in its own window, "
                  "so it has no window to open the log-in in. Start it normally, "
                  "or import a cookies.txt instead")
    return None


# --------------------------------------------------------------------------
# turning WebView2 cookies into the file the tools read
# --------------------------------------------------------------------------

def _expiry(raw: str) -> int:
    """RFC-1123 date -> seconds since 1970. 0 means "dies with the session".

    WebView2 hands back e.g. 'Sun, 21 Mar 2027 17:07:07 GMT' (read from a real
    cookie, 2026-09-22). A session cookie has no usable date; 0 is what the
    Netscape format uses for that, and every tool understands it.

    ⚠️ A date **in the past** is not an expiry, it is that sentinel. WebView2
    does not hand back dead cookies -- it never returns a cookie the browser
    has already dropped -- so a past date can only mean "no expiry set". Seen
    2026-09-22: YouTube's `YSC`, a session cookie, came back as 2001-01-01,
    which is .NET's default date. Writing that literally made the file say it
    held an expired cookie, and would have made yt-dlp throw it away.
    """
    if not raw:
        return 0
    try:
        when = int(parsedate_to_datetime(raw).timestamp())
    except (TypeError, ValueError):
        return 0
    return when if when > time.time() else 0


def _netscape_lines(jar) -> list[str]:
    """Every cookie as one Netscape line, the format all three tools read.

    ``#HttpOnly_`` is a real prefix, not a comment: it is how the format marks
    a cookie JavaScript cannot see, and those are exactly the session cookies
    that make a log-in work. Dropping them would give a file that looks full
    and proves nothing.
    """
    lines: list[str] = []
    for simple in jar:
        for name, morsel in simple.items():
            domain = morsel["domain"] or ""
            if not domain:
                continue
            subdomains = "TRUE" if domain.startswith(".") else "FALSE"
            secure = "TRUE" if morsel["secure"] else "FALSE"
            row = "\t".join([
                domain, subdomains, morsel["path"] or "/", secure,
                str(_expiry(morsel["expires"])), name, morsel.value,
            ])
            lines.append(("#HttpOnly_" + row) if morsel["httponly"] else row)
    return lines


def _only_site(lines: list[str], platform_id: str) -> list[str]:
    """Keep the cookies of THIS platform's addresses, and nothing else.

    Decision 36: a log-in hands us one site. The general filter of
    `cookies.merge_lines` keeps every site we download from, which is right
    for a file the user imports and too wide here: logging in to TikTok
    through Facebook left three facebook.com cookies in the file (seen
    2026-09-25; `sb`, `fr`, `datr`, not a session -- but the next ones could
    be).
    """
    domains = next((p.domains for p in PLATFORMS if p.id == platform_id), ())
    kept = []
    for line in lines:
        host = line[len("#HttpOnly_"):] if line.startswith("#HttpOnly_") else line
        host = host.split("\t", 1)[0].lstrip(".").lower()
        if any(host == d or host.endswith("." + d) for d in domains):
            kept.append(line)
    return kept


def home_url(platform_id: str) -> str:
    """The platform's own page, where its cookies live."""
    for platform in PLATFORMS:
        if platform.id == platform_id and platform.domains:
            return f"https://www.{platform.domains[0]}/"
    return ""


# --------------------------------------------------------------------------
# the flow: open, let the user log in, then take the cookies
# --------------------------------------------------------------------------

_window = None                  # the login window, while one is open
# A window being created (outside the lock), and the app closing: created
# under the lock, the main window's close handler (on the GUI thread, which
# creation waits for) waited for the same lock -- the app never exited, and
# the page's state poll waited behind the window too (round 30).
_opening = False
_shutting = False
_open_for = ""                  # which platform it belongs to
# The open window's cookies as last read by its watcher (memory only): the
# app closing during a log-in keeps them, as closing the window by hand does
# (round 28 -- the round-27 close threw them away).
_last_read: list[str] = []


def open_for(platform_id: str) -> dict:
    """Open the log-in window for one platform.

    It does not wait. The user logs in at his own pace -- a password, a code
    by SMS, a CAPTCHA -- and tells the main window when he is done. Blocking
    here would freeze the app behind a window nobody has finished with, which
    is the mistake decision 23 already records about the "Save as" dialog.
    """
    global _window, _open_for, _opening

    problem = unavailable_reason()
    if problem:
        raise LoginError(problem)

    url = login_url(platform_id)
    if not url:
        raise LoginError(tr("{app} does not know where to log in for {site}", site=platform_id))

    import webview

    _keep_popups_inside()

    with _lock:
        if _window is not None or _opening:
            raise LoginError(tr("a log-in window is already open. Finish that one first"))
        if _shutting:
            raise LoginError(tr("{app} is closing"))
        name = next((tr(p.name) for p in PLATFORMS if p.id == platform_id), platform_id)
        _last_read.clear()              # never an earlier window's cookies
        _opening = True
    # A non-main thread after start(): pywebview then creates the window
    # at once. The HTTP handler that calls this IS such a thread. Outside
    # the lock (see _opening).
    try:
        window = webview.create_window(
            tr("Log in to {site}", site=name), url, width=980, height=760,
        )
    except BaseException:
        with _lock:
            _opening = False
        raise
    with _lock:
        _opening = False
        closing = _shutting
        if not closing:
            _window, _open_for = window, platform_id
    if closing:
        try:
            window.destroy()        # the app closed meanwhile: never kept alive by it
        except Exception:
            pass
        raise LoginError(tr("{app} is closing"))

    # Closing the window by hand used to take NOTHING and say nothing, and
    # left a dead handle that refused the next log-in ("already open"). Seen
    # 2026-09-23: the user logged in to Kuaishou, closed the window, and no
    # cookie file existed afterwards. The watcher below is the answer.
    closed, taken = threading.Event(), threading.Event()

    def by_hand() -> None:
        closed.set()
        _closed_by_hand(window, platform_id, taken)

    window.events.closed += by_hand     # pywebview runs it in a thread of its own
    threading.Thread(target=_watch, args=(window, platform_id, url, closed, taken),
                     daemon=True).start()
    return {"platform": platform_id, "url": url,
            "popups_in_browser": popups_go_to_browser,
            "hint": tr(_LOGIN_HINT[platform_id]) if platform_id in _LOGIN_HINT else ""}


_popups_kept = False
# True when the fix below could not be put in place (a pywebview that no
# longer has the method). The log-in still works, but a Facebook or Google
# window opens in the browser -- and the page says so (decision 34).
popups_go_to_browser = False


def _keep_popups_inside() -> None:
    """A window the log-in window opens stays in OUR engine, not in Chrome.

    pywebview sends every new window to the PC's default browser
    (`OPEN_EXTERNAL_LINKS_IN_BROWSER`, on by default, read in its
    edgechromium.py 2026-09-25). "Continue with Facebook" on TikTok opens
    one: the user logged in -- in Chrome, whose cookies nobody can read
    (decision 9) -- and our window never saw it (reported by the user the
    same day).

    Only the log-in window is changed. The main window keeps the original
    behaviour, so "Download it myself" (Python) still opens the browser.
    Replacing a method of somebody else's library is fragile, so it is done
    once, guarded, and falls back to the original for every other window.
    """
    global _popups_kept, popups_go_to_browser
    if _popups_kept:
        return
    try:
        from webview.platforms import edgechromium
    except Exception:
        return                  # not WebView2: nothing to change
    # The method we replace is somebody else's, and a new pywebview may
    # rename it. Then: keep the original behaviour and say so, never crash
    # the log-in (agreed 2026-09-25; the method exists in the installed
    # version, checked the same day).
    original = getattr(getattr(edgechromium, "EdgeChrome", None), "on_new_window_request", None)
    if original is None:
        popups_go_to_browser = True
        _popups_kept = True
        return

    def on_new_window_request(self, sender, args):
        if _window is not None and self.pywebview_window is _window:
            # Not handled: WebView2 then opens its OWN pop-up window, in the
            # same profile and still tied to the page that opened it. That
            # tie is the whole point. The first version loaded the page in
            # this window instead: Facebook's log-in opened, but it could no
            # longer answer TikTok, and the user stayed stuck on Facebook
            # (seen 2026-09-25).
            return
        original(self, sender, args)

    edgechromium.EdgeChrome.on_new_window_request = on_new_window_request
    _popups_kept = True


# --------------------------------------------------------------------------
# the watcher: finish by itself, and never lose a log-in to a closed window
# --------------------------------------------------------------------------

WATCH_EVERY = 1.5               # seconds between two looks at the window

# What the last log-in ended with, for the main window to say it. Only
# counts and words -- never a cookie.
_result: dict = {}
_result_number = 0

# Set by the server: what to do once cookies are saved (turn the switch on).
# A plain hook, because the server imports this module and not the reverse.
on_saved: Callable[[int], str | None] | None = None   # returns what to say, if anything


def _report(platform_id: str, kept: int, how: str, error: str = "") -> None:
    global _result_number, _result
    if kept:
        _remember(platform_id, how)
    problem = ""
    if kept and on_saved is not None:
        # The cookies ARE saved; the switch is second -- but a switch left
        # off is said with the result, never swallowed (hunt of 2026-11-08).
        try:
            problem = on_saved(kept) or ""
        except Exception as failure:
            problem = tr("The cookies are saved, but “Use my log-ins” could not be switched on ({why}).",
                         why=type(failure).__name__)
    # Published last, in one step, with everything in it: published first,
    # the page read it before the sentence above was added and never showed
    # it (hunt of 2026-11-08, round 5).
    # The sign the site has now: the page says "Logged in" only when it is
    # green, never from the window's closing alone (round 20 of the hunt).
    try:
        signed = site_state(platform_id)
    except Exception:
        signed = "none"
    _result_number += 1
    _result = dict(number=_result_number, platform=platform_id, kept=kept,
                   how=how, error=error, switch_problem=problem,
                   signed=signed, knows=knows(platform_id))   # one step: never half a result


def state() -> dict:
    """Is a log-in window open, and how did the last one end."""
    with _lock:
        is_open, platform_id = _window is not None, _open_for
    return {"open": is_open, "platform": platform_id, "result": dict(_result)}


def _left_login_page(here: str, start: str) -> bool:
    """True once the window has moved past the page it was opened on.

    `/login/phone-or-email` still counts as the log-in page of `/login`: a
    site that walks the user through several steps must not be closed on
    the second one.
    """
    now, then = urlsplit(here), urlsplit(start)
    # A page that still calls itself a log-in is not past it. Sites move
    # their own log-in page on arrival: x.com/login -> x.com/i/flow/login,
    # archive.org/account/login -> archive.org/login. Both windows closed
    # by themselves before anyone logged in (all-sites test, 2026-09-24).
    # The query counts too: X's third stop, 7 s after opening, was
    # x.com/i/jf/onboarding/web?mode=login -- the word only after the "?".
    if _LOGIN_WORDS.search(now.path) or _LOGIN_WORDS.search(now.query):
        return False
    if (now.hostname or "") != (then.hostname or ""):
        return True
    path, start_path = now.path.rstrip("/"), then.path.rstrip("/")
    return not (path == start_path or path.startswith(start_path + "/"))


# In the path of every log-in address we open on a site's main host (/login,
# /signin, /log_in, /$/signin, /accounts/login/ ...), checked 2026-09-24.
_LOGIN_WORDS = re.compile(r"log[-_]?in|sign[-_]?in", re.IGNORECASE)


def _closed_by_hand(window, platform_id: str, taken: threading.Event) -> None:
    """The window is gone: keep what its watcher had read, say it, and let the
    next log-in open -- at once.

    The watcher used to do this, but every pywebview call waits up to 20 s
    for a page to load, also in a window already closed: closed while its
    page was loading, "Log in" was refused ("already open") for 19 to 20 s
    (measured 2027-01-02, the user: "for repressing I need to wait").

    Nothing when the app closed it itself: `close` lets go of it first. The
    result is published BEFORE the next window may open, or the next log-in's
    page would take it for its own."""
    global _window, _open_for
    with _lock:
        if _window is not window:
            return
        taken.set()             # the watcher, maybe still stuck, says nothing more
        read = list(_last_read)
    try:
        # Caught: a save that raised here left the page on its "waiting" box
        # with no word (silent-failure hunt, 2026-10-18).
        try:
            kept = cookies.merge_lines(read) if read else 0
        except Exception as problem:
            _report(platform_id, 0, "closed", cookies.redact(str(problem)))
        else:
            _report(platform_id, kept, "closed")
    finally:
        with _lock:
            if _window is window:
                _window, _open_for = None, ""


def _watch(window, platform_id: str, start: str, closed: threading.Event, taken: threading.Event) -> None:
    """Look at the log-in window every moment it is open.

    Two jobs:

    * **Finish by itself**, on one of two signs. Either the window has left
      the log-in page and landed on the platform's own address; or, for a
      site whose log-in is a pop-up that never changes the address, a cookie
      that only exists once logged in has appeared (`_SESSION_COOKIES`,
      names seen on a real log-in). Then: take the cookies, close the window.
      ⚠️ "Left the page" is not used when the log-in page IS the front page
      (Douyin's QR code): it would fire the moment the user clicks a video,
      before logging in. Closing the window finishes those.
    * **Keep what it has.** While the window is on ANY address of the site,
      its cookies are copied in memory -- never on another site such as
      accounts.google.com (decision 36). If the user closes the window, that
      copy is saved (`_closed_by_hand`): closing is how most people say "done".
    * **Press the site's own log-in button** where the log-in is a pop-up
      (`_PRESS_LOGIN`), once, so the user lands on it instead of hunting.
    """
    latest: list[str] = []
    automatic = login_url(platform_id) != home_url(platform_id)
    press = _PRESS_LOGIN.get(platform_id)
    tries = 0
    # A site whose log-in cookie is proven (`_BADGES`) closes on THAT cookie
    # only. "The address left the log-in page" is not a log-in: on 2026-09-25
    # TikTok's window closed itself and turned green with no `sid_tt` in the
    # file. The address rule stays only for sites with no proven cookie yet.
    session = _BADGES.get(platform_id) or _SESSION_COOKIES.get(platform_id, ())
    automatic = automatic and platform_id not in _BADGES
    domains = next((p.domains for p in PLATFORMS if p.id == platform_id), ())

    while True:
        with _lock:
            if _window is not window:
                return          # finished, or cancelled, by someone else

        if closed.is_set():
            return              # `_closed_by_hand` keeps the cookies and says it

        try:
            here = window.get_current_url() or ""
        except Exception:
            here = ""
        host = urlsplit(here).hostname or ""
        # ANY address of the site, passport.* included: the copy is what a
        # closed window leaves us, and a log-in that ends on a sub-domain
        # must not be lost. Another site (accounts.google.com) never counts.
        on_site = any(host == d or host.endswith("." + d) for d in domains)
        if on_site and press:
            button, popup = press
            try:
                shown = window.evaluate_js(
                    f"(() => {{ const p = {popup}; if (p) {{ const r = p.getBoundingClientRect(); "
                    "if (r.width > 0 && r.height > 0) return true; } "
                    f"const b = {button}; if (b) b.click(); return false; }})()")
                tries += 1      # only a look that really ran counts
            except Exception:
                shown = False   # a page still loading; the next look will do
            if shown or tries >= _PRESS_TRIES:
                press = None    # open -- or the site changed; the user sees its page
        if on_site:
            try:
                latest = _only_site(_netscape_lines(window.get_cookies() or []), platform_id)
                with _lock:
                    if _window is window:
                        _last_read[:] = latest
            except Exception:
                pass            # a page still loading; the next look will do
            logged_in = any(f"\t{name}\t" in line for name in session for line in latest)
            if (logged_in or (automatic and not _needs_moving(window, platform_id)
                              and _left_login_page(here, start))) and not closed.is_set():
                try:
                    kept = finish()
                except Exception as problem:
                    if taken.is_set():
                        return      # said already; another window may be open now
                    # Closed by hand at that very instant: the cookies already
                    # read are kept, as when it is closed by hand (round 27).
                    if closed.is_set() and latest:
                        try:
                            _report(platform_id, cookies.merge_lines(latest), "closed")
                            return
                        except Exception:
                            pass
                    _report(platform_id, 0, "auto", cookies.redact(str(problem)))
                    return
                if not taken.is_set():
                    _report(platform_id, kept, "auto")
                return

        closed.wait(WATCH_EVERY)


def finish() -> int:
    """Take the cookies from the open log-in window, then close it.

    Before reading, the window is sent to the platform's **own** page. This is
    not cosmetic: YouTube is logged in through accounts.google.com, and
    reading there would hand us Google cookies -- the same `.google.com` that
    carries a Gmail session. Landing on youtube.com first means we receive the
    site's own cookies and nothing else.
    """
    global _window, _open_for

    with _lock:
        window, platform_id = _window, _open_for

    if window is None:
        raise LoginError(tr("no log-in window is open"))

    try:
        # Only move if we are NOT already on the site. YouTube finishes its
        # log-in on accounts.google.com and must be sent home; TikTok finishes
        # on tiktok.com and must be left alone.
        #
        # ⚠️ Re-navigating for nothing is not merely wasteful: `get_cookies`
        # waits 20 seconds for the new page to say it has loaded, and TikTok
        # does not make it. The window was fine and the app answered "Main
        # window failed to start" (2026-09-22). Not moving is the fix; the
        # message below is for the times we must move and the site is slow.
        if _needs_moving(window, platform_id):
            # Wait for OUR navigation to finish, with our own patience.
            # `get_cookies` waits 20 seconds and no more, and a heavy site
            # crosses that line: YouTube's home and TikTok's both did, on
            # different runs (2026-09-22). Clearing the flag first means we
            # wait for the page we asked for, not for one already loaded.
            window.events.loaded.clear()
            window.load_url(home_url(platform_id))
            if not window.events.loaded.wait(LOAD_PATIENCE):
                # Not fatal on its own -- the page may still answer. We only
                # stop pretending the 20-second wait below is enough.
                time.sleep(2.0)

        try:
            jar = window.get_cookies()
        except Exception as problem:
            # The window closes below in every case: the old advice ("leave
            # the window open… press the button again") could not be
            # followed (silent-failure hunt, 2026-11-22).
            # No cause given: any failure of the window's engine lands here,
            # not only a slow site (final hunt, 2026-12-02; decision 38).
            raise LoginError(tr(
                "The cookies could not be read from the log-in window "
                "({why}), and the window was closed. Open the "
                "log-in again on the Sites page: you may need to log in once more.",
                why=type(problem).__name__)) from problem

        fresh = _only_site(_netscape_lines(jar), platform_id)
        kept = cookies.merge_lines(fresh) if fresh else 0
    finally:
        close(window)           # never the next one, opened while this was stuck

    # "I have logged in" is the user's own word. When the watcher called
    # this, its _report("auto") overwrites it right after -- same meaning.
    if kept:
        _remember(platform_id, "button")
    return kept


def _needs_moving(window, platform_id: str) -> bool:
    """True when the window is not on the platform's MAIN address yet.

    Not "somewhere on the site": WebView2 gives the cookies of the page the
    window is on (`GetCookiesAsync(self.url)`, read in pywebview's own code
    2026-09-23), so a log-in finished on passport.kuaishou.com would miss the
    cookies that live only on www.kuaishou.com. `www.` is ignored, so a site
    that drops it (vimeo.com) is not moved for nothing -- a needless move
    costs a page load, and TikTok's did not load within 20 s (2026-09-22).
    """
    home = home_url(platform_id)
    if not home:
        return False
    try:
        here = (window.get_current_url() or "").lower()
    except Exception:
        return True                  # cannot tell -> the safe move is to go
    if not here:
        return True

    host = urlsplit(here).hostname or ""
    host = host[4:] if host.startswith("www.") else host
    # Any of the platform's own addresses, exactly: X finishes its log-in on
    # x.com while our table lists twitter.com first (caught by the check of
    # 2026-09-23). A sub-domain such as passport.* is still moved.
    sites = next((p.domains for p in PLATFORMS if p.id == platform_id), ())
    return host not in sites


# Windows will not let a folder go while WebView2 still holds it, and WebView2
# holds this one for as long as the app lives -- measured 2026-09-22: closing
# the log-in window was not enough, `lockfile` and the cache stayed busy. So a
# deletion that cannot happen now is written down and done at the next start.
FORGET_MARKER = DATA_DIR / "login-profile.forget"


def forget_browser() -> str:
    """Delete the log-in window's browser profile.

    "Forget them" must really forget. Removing `cookies.txt` alone leaves the
    WebView2 profile behind, so the next log-in window would open **already
    logged in** -- the app would say it had forgotten and plainly have not.

    Returns "" when there was nothing, "now" when it is gone, "later" when
    Windows refused and it will go at the next start, or "kept" when even the
    note for the next start could not be written. Never claims a deletion
    that did not happen, and never raises: an unwritable note stopped
    "Forget them" half-way, the switch left on (silent-failure hunt, 2026-11-22).
    """
    close()                       # nothing of OURS may hold the files open
    if not BROWSER_PROFILE.exists():
        _drop_marker()
        return ""
    try:
        shutil.rmtree(BROWSER_PROFILE)
    except OSError:
        try:
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            FORGET_MARKER.write_text("delete the login profile at the next start\n",
                                     encoding="utf-8")
        except OSError:
            return "kept"         # it holds no log-in (private window): housekeeping
        return "later"
    _drop_marker()
    return "now"


def _drop_marker() -> None:
    """The note for the next start, deleted -- never raising: held, its error
    escaped a "never raises" function and could stop the app's start every
    time (round 60). Left, it only makes the next start look once more."""
    try:
        FORGET_MARKER.unlink(missing_ok=True)
    except OSError:
        pass


def forget_pending() -> bool:
    """Carry out a deletion Windows refused last time. Run at startup.

    Returns True when a profile was really removed.
    """
    if not FORGET_MARKER.exists():
        return False
    gone = False
    if BROWSER_PROFILE.exists():
        try:
            shutil.rmtree(BROWSER_PROFILE)
            gone = True
        except OSError:
            return False          # still locked: keep the marker, try again later
    _drop_marker()
    return gone


def drop_window_files(wait: float = 6.0) -> bool:
    """Delete the window's files from the PC's temporary folder: a PC that may
    not be the user's own. Beside the app (`data/`), they stay. False when
    Windows still held them after `wait` seconds: the next start tries again."""
    if BROWSER_PROFILE.parent == DATA_DIR:
        return True
    ends = time.monotonic() + wait
    while BROWSER_PROFILE.exists():
        try:
            shutil.rmtree(BROWSER_PROFILE)
        except OSError:
            if time.monotonic() >= ends:
                return False
            time.sleep(0.2)       # the engine's own programs take a moment to end
    return True


def close(only=None) -> bool:
    """Shut the log-in window, taking nothing. Returns True if one was open.
    `only`: that window, and no other that took its place."""
    global _window, _open_for
    with _lock:
        if only is not None and _window is not only:
            return False
        window, _window, _open_for = _window, None, ""
    if window is None:
        return False
    try:
        window.destroy()
    except Exception:
        # The user may have closed it himself. Either way it is gone, and the
        # app must not carry a dead handle that blocks the next log-in.
        pass
    return True
