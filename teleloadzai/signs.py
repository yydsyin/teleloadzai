"""The signs every user's app shows about a site and a program.

Four kinds, each from the quality check (dev/quality_check.py) and each line
reviewed before it is published (the user's plan, 2026-11-18):

  before_download -- what a program needs before Download, said on the card
                     ("login", "visit", "asked"; login.need)
  sites_page      -- what a site needs per program, with its date, on the
                     Sites page ("visit", "none", "account"; needs.all_needs)
  quality         -- what a log-in does not unlock, beside Quality
  download_fails  -- a program that fails on a site (a warning sign, never a
                     block; "unstable" beside "fails": it works on some days,
                     a wave instead of the triangle, app 0.1.6), or a yt-dlp
                     file to avoid at one height

The list ships with the app (teleloadzai/signs.json) and every user's app
reads the newer one from GitHub with the update check, every CACHE_HOURS:
a sign reaches users without a new release. The file is DATA, checked line
by line before use: a known site, a known program, known fields, short text,
a codec from a short list (it becomes a yt-dlp argument). A line that fails
is left out and said in the Console; a file that fails is not used, and the
last good one stays. Nothing about the user is sent: a plain GET of a public
file, with no cookie and no token.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from .config import APP_NAME
from .paths import DATA_DIR
from .texts import N, tr

FORMAT = 1                                  # the file's shape; a newer one needs a newer app
BUNDLED = Path(__file__).resolve().parent / "signs.json"
CACHE = DATA_DIR / "signs.json"
# raw.githubusercontent.com is a plain file, not the API: no X-RateLimit
# headers, where api.github.com answers "X-RateLimit-Limit: 60" (both seen
# 2026-11-18), so it does not spend decision 18's requests.
URL = "https://raw.githubusercontent.com/yydsyin/teleloadzai/main/teleloadzai/signs.json"
CACHE_HOURS = 6                             # as the update check (tools.CACHE_HOURS)
RETRY_AFTER = 3600                          # a failed fetch waits an hour
MAX_BYTES = 256 * 1024
MAX_TEXT = 300

# A codec yt-dlp sorts by (`-S vcodec:<name>`): the value goes on its
# command line, so only these names, never the file's own text.
CODECS = ("h264", "h265", "vp9", "av01")
NEEDS_BEFORE = ("login", "visit", "asked")
NEEDS_SITES = ("visit", "none", "account")
SECTIONS = ("before_download", "sites_page", "quality", "download_fails")
# Parts added later: a list without one is not broken (the GitHub file of an
# older app, or before the part was published) -- the shipped part is used.
OPTIONAL_SECTIONS = ("link_fix",)
# A link a program cannot read, given in a form it reads (decision 41's one
# exception, 2026-12-13). A code word: the rewrite itself is in our code
# (detect.for_program), never in the file.
LINK_FIXES = ("language_part",)
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_STAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}")

_lock = threading.Lock()                    # the cache file's reads and its replace
_state = {"signs": None, "said": set(), "fetch_said": set(), "tried": 0.0, "running": False, "generation": 0,
          "problem": ""}         # why the last fetch from GitHub failed, "" when it worked
# Where a list came from: the keys our code uses; their words are shown by tr().
_FETCHED, _SHIPPED = N("fetched from GitHub"), N("shipped with the app")


def _say(text: str) -> None:
    """A problem with the list, said once per text in the Console (decision 34)."""
    if text in _state["said"]:
        return
    _state["said"].add(text)
    from . import console
    console.add("app", f"{APP_NAME}: {text}", "err")


def _text(value, limit: int = MAX_TEXT) -> bool:
    return isinstance(value, str) and 0 < len(value) <= limit


def _line(section: str, entry) -> str:
    """"" when the line is good, else why not."""
    if not isinstance(entry, dict):
        return "not a set of fields"
    why = entry.get("why")
    if why is not None and not _text(why, 2000):
        return "its evidence is not a short text"
    if section == "before_download":
        return "" if entry.get("need") in NEEDS_BEFORE else "an unknown need"
    if not (isinstance(entry.get("seen"), str) and _DATE.fullmatch(entry["seen"])):
        return "no date"
    if section == "sites_page":
        return "" if entry.get("need") in NEEDS_SITES else "an unknown need"
    if section == "quality":
        return "" if _text(entry.get("text")) else "no short text"
    if section == "link_fix":
        return "" if entry.get("fix") in LINK_FIXES else "an unknown link fix"
    # download_fails: a warning, or a codec to avoid at one height
    for field, limit in (("next", MAX_TEXT), ("who", 60), ("version", 80)):
        if field in entry and not _text(entry[field], limit):
            return f"a bad '{field}'"
    for field in ("since",):                # the first day it failed
        if field in entry and not (isinstance(entry[field], str) and _DATE.fullmatch(entry[field])):
            return f"a bad '{field}'"
    # "unstable": it fails on some days only (the user, 2027-01-01) -- a kind of
    # warning, never a line of its own: an app older than 0.1.6 does not know
    # the field and shows its warning sign.
    if "unstable" in entry and not (entry["unstable"] is True and entry.get("fails") is True):
        return "a bad 'unstable'"
    # A codec part is checked whenever it is there: a warning beside it (the
    # Bilibili line since 2026-12-07) returned before these checks, and any
    # "prefer" text from GitHub reached yt-dlp's command line (round 30, probed).
    has_codec = any(field in entry for field in ("prefer", "avoid", "height"))
    if entry.get("fails") is True and not has_codec:
        return ""
    for field in ("codec_seen",):
        if field in entry and not (isinstance(entry[field], str) and _DATE.fullmatch(entry[field])):
            return f"a bad '{field}'"
    if "codec_why" in entry and not _text(entry["codec_why"], 2000):
        return "a bad 'codec_why'"
    if entry.get("prefer") in CODECS and entry.get("avoid") in CODECS and entry["avoid"] != entry["prefer"]:
        height = entry.get("height")
        if isinstance(height, int) and not isinstance(height, bool) and 144 <= height <= 4320:
            return ""
        return "a bad height"
    return "neither a warning nor a codec from the list"


def clean(data) -> tuple[dict | None, list[str]]:
    """The file's good lines, and why the others were left out. None when the
    file itself cannot be used (its shape, its format, its date)."""
    if not isinstance(data, dict):
        return None, [tr("not a list of warnings")]
    if data.get("format") != FORMAT:
        newer = isinstance(data.get("format"), int) and data["format"] > FORMAT
        return None, [tr("it needs a newer {app}") if newer else tr("an unknown format")]
    if not (isinstance(data.get("updated"), str) and _STAMP.fullmatch(data["updated"])):
        return None, [tr("no date of update")]
    from .platforms import PLATFORMS
    from .tools import SPECS
    sites, programs = {p.id for p in PLATFORMS}, {s.id for s in SPECS}
    out, problems = {"updated": data["updated"]}, []
    # Which lines were left out: the list in use takes the shipped line there
    # (current), never "no line" -- a damaged warning read as "Works again"
    # and vanished for every user (round 41 of the hunt).
    left_out: dict[str, set[str] | None] = {}
    # A part missing is a broken file, not "no lines": a list that lost its
    # "download_fails" would take every warning from every user (hunt 2026-11-18).
    missing = [s for s in SECTIONS if s not in data]
    if missing:
        return None, [f"the part '{missing[0]}' is missing"]
    for section in SECTIONS + OPTIONAL_SECTIONS:
        if section not in data:             # an optional part not there
            left_out[section] = None
            out[section] = {}
            continue
        lines = data[section]
        if not isinstance(lines, dict):
            problems.append(f"{section}: not a list")
            left_out[section] = None        # the whole part: the shipped one is used
            lines = {}
        kept = {}
        for key, entry in lines.items():
            site, bar, program = str(key).partition("|")
            why = ("not 'site|program'" if not bar else
                   "an unknown site" if site not in sites else
                   "an unknown program" if program not in programs else _line(section, entry))
            if why:
                problems.append(f"{section} · {str(key)[:60]}: {why}")
                left_out.setdefault(section, set()).add(str(key))
            else:
                kept[key] = {k: v for k, v in entry.items() if k != "why"}
        out[section] = kept
    out["_left_out"] = left_out
    return out, problems


def _load(path: Path, where: str) -> dict | None:
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        # No fetched copy yet is normal; no shipped one is a broken install,
        # and every sign would vanish without a word (hunt round 2).
        if path == BUNDLED:
            _say(tr("the list of warnings {where} is missing: no warning about sites or programs is shown.", where=tr(where)))
        return None
    except OSError as problem:
        _say(tr("the list of warnings {where} could not be read ({why}).", where=tr(where), why=problem.strerror or problem))
        return None
    if len(raw) > MAX_BYTES:
        _say(tr("the list of warnings {where} is too big to be one ({size} bytes): not used.", where=tr(where), size=len(raw)))
        return None
    signs, problems = read_text(raw)
    if signs is None:
        _say(tr("the list of warnings {where} is not used ({why}).", where=tr(where), why=problems[0]))
        return None
    for problem in problems:
        _say(tr("a line of the list of warnings {where} was left out ({why}).", where=tr(where), why=problem))
    _state.setdefault("left_out", {})[where] = signs.pop("_left_out", {})
    return signs


def read_text(raw: bytes) -> tuple[dict | None, list[str]]:
    """clean() on a file's bytes; a file that is not JSON, or too deep to
    read (RecursionError, under MAX_BYTES), is "damaged". "utf-8-sig": a file
    saved by PowerShell 5.1 starts with a BOM, which json refuses (round 2)."""
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None, [tr("it is damaged")]
    return clean(data)


def current() -> dict:
    """The list in use: the newer of the one shipped with the app and the one
    last fetched (an app update can ship a newer list than an old fetch)."""
    signs = _state["signs"]
    if signs is None:
        # A fetch that lands during this read must not be undone by it: the
        # list read here is kept only if no fetch landed meanwhile (hunt).
        generation = _state["generation"]
        with _lock:
            fetched = _load(CACHE, _FETCHED)
        shipped = _load(BUNDLED, _SHIPPED)
        # A fetched list of the same date wins: it is the same, or newer.
        if fetched and (not shipped or fetched["updated"] >= shipped["updated"]):
            signs = fetched
            # A line left out of the fetched list: the shipped line for that
            # key, never "no line" ("Works again" for a damaged warning).
            left = _state.get("left_out", {}).get(_FETCHED, {})
            if left and shipped:
                signs = {**fetched}
                for section, keys in left.items():
                    ours = shipped.get(section, {})
                    signs[section] = (dict(ours) if keys is None else
                                      {**signs.get(section, {}),
                                       **{k: v for k, v in ours.items() if k in keys}})
        else:
            signs = shipped or {}
        if _state["generation"] == generation:
            _state["signs"] = signs
    return signs


def shipped() -> tuple[dict, list[str]]:
    """The list in this folder -- the one a review changes -- and its
    problems. The quality check compares its results with it, never with a
    fetched copy, and says the problems in its report (the Console of its
    own process is seen by nobody)."""
    return _file(BUNDLED)


def fetched_problems() -> list[str]:
    """What is wrong with the copy fetched from GitHub ([] when none is kept):
    the quality check's own tests read it through current(), and says these
    in its report (round 2)."""
    return _file(CACHE)[1] if CACHE.exists() else []


def _file(path: Path) -> tuple[dict, list[str]]:
    try:
        raw = path.read_bytes()
    except OSError as problem:
        return {}, [f"it could not be read ({problem.strerror or problem})"]
    signs, problems = read_text(raw) if len(raw) <= MAX_BYTES else (None, ["it is too big"])
    if signs:
        signs.pop("_left_out", None)        # current()'s business only
    return signs or {}, problems


def get(section: str, site: str, program: str) -> dict | None:
    entry = current().get(section, {}).get(f"{site}|{program}")
    return dict(entry) if entry else None


def section(name: str) -> dict[str, dict]:
    return {k: dict(v) for k, v in current().get(name, {}).items()}


# ---------------------------------------------------------------- what changed

# The user's model A, 2026-11-20: a red "!" on Sites and a "What changed"
# box until OK. Only what the user sees counts -- a warning (a program that
# fails) or a need before Download, added or removed; a new date, a codec
# to avoid (the app just takes the other file) or new evidence says nothing.
SEEN = DATA_DIR / "signs-seen.json"
_seen_lock = threading.Lock()               # signs-seen.json's reads and its replace


def _visible(signs: dict, shown_only: bool = False) -> dict[str, dict[str, str]]:
    """`shown_only` (the "seen" snapshot): only the warnings this user's
    buttons really showed (`needs.applies`, the button's own rule). All of
    them were stored, so removing one tied to another version said "Works
    again" for a warning never shown here (round 31 of the hunt)."""
    fails = {k: v for k, v in signs.get("download_fails", {}).items() if v.get("fails")}
    if shown_only:
        from .needs import applies
        fails = {k: v for k, v in fails.items() if applies(v, k.partition("|")[2]) is not None}
    return {"warning": {k: v.get("next", "") for k, v in fails.items()},
            "need": {k: v["need"] for k, v in signs.get("before_download", {}).items()}}


def _save_seen(signs: dict) -> str:
    """"" when the snapshot of what the user saw was written, else why not."""
    temp = SEEN.with_suffix(".tmp")
    # Computed BEFORE the lock: `needs.applies` may run a program to read its
    # version (up to 15 s), and the Sites page's own reads waited behind it
    # (round 32; pass 2: never a lock around a program).
    shown = _visible(signs, shown_only=True)
    try:
        with _seen_lock:
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            temp.write_text(json.dumps({"updated": signs.get("updated", ""), **shown},
                                       ensure_ascii=False), encoding="utf-8")
            os.replace(temp, SEEN)
        return ""
    except OSError as problem:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass
        return problem.strerror or str(problem)


_NEED_WEIGHT = {"visit": 1, "asked": 2, "login": 2}      # what it asks of the user
_NEED_SAID = {"login": "Now needs your log-in.", "visit": "Now needs one visit of the site, no log-in.",
              "asked": "Now asks for an account."}


def _day(iso: str) -> str:
    """"2026-11-16" -> "Nov 16", as the Sites page writes its dates."""
    try:
        return f"{_MONTHS[int(iso[5:7]) - 1]} {int(iso[8:10])}"
    except (ValueError, IndexError):
        return iso


_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def changes() -> dict:
    """{"changes": [{site, program, kind, added, text}], "date": the list's date}.
    The first time (no snapshot yet) the list in use is taken as seen: a new
    user must not get every existing sign as "new"."""
    signs = current()
    if not signs:
        return {"changes": [], "date": ""}
    try:
        with _seen_lock:
            seen = json.loads(SEEN.read_text(encoding="utf-8-sig"))
        if not (isinstance(seen, dict) and all(isinstance(seen.get(k), dict) for k in ("warning", "need"))):
            raise ValueError("not a snapshot")
    except FileNotFoundError:
        why = _save_seen(signs)
        if why:
            _say(tr("what changed in the list of warnings cannot be followed: {file} could not be written ({why}).",
                    file=SEEN.name, why=why))
        return {"changes": [], "date": signs["updated"]}
    except OSError as problem:
        # Held for a moment (an antivirus): said, and the file KEPT -- saved
        # over, the changes not yet seen were lost, never shown (round 28).
        _say(tr("{file} could not be read ({why}): "
                "what changed in the list of warnings is shown when it can be read again.",
                file=SEEN.name, why=problem.strerror or problem))
        return {"changes": [], "date": signs["updated"]}
    except (ValueError, RecursionError) as problem:
        # Damaged: said, and started again from the list in use (nothing
        # here is the user's work -- it only marks what was seen).
        _say(tr("{file} could not be read ({why}): the warnings in use are taken as seen.",
                file=SEEN.name, why=getattr(problem, "strerror", None) or problem))
        _save_seen(signs)
        return {"changes": [], "date": signs["updated"]}
    now, out = _visible(signs), []
    for key in sorted(set(now["warning"]) | set(seen["warning"])):
        if key in now["warning"] and key not in seen["warning"]:
            # The button's own first sentence, then its next step: "Its
            # authors fixed it…" alone did not say what failed (seen 2026-11-20).
            entry = signs["download_fails"][key]
            # Announced only when the button shows it: a warning tied to a
            # version ("XHS-Downloader V2.8 Stable") said "Now warned" to a
            # user with another version, or none, and no sign on the button
            # (silent-failure hunt, 2026-11-22). The button's own rule.
            from .needs import applies
            if applies(entry, key.partition("|")[2]) is None:
                continue
            out.append((key, "warning", True, " ".join(filter(None, [
                f"Now warned: it failed in our last check ({_day(entry['seen'])}).", entry.get("next", "")]))))
        elif key in seen["warning"] and key not in now["warning"]:
            out.append((key, "warning", False, "Works again: its warning is removed."))
    for key in sorted(set(now["need"]) | set(seen["need"])):
        if now["need"].get(key) != seen["need"].get(key):
            # Easier (an account, now only a visit) is good news: its row
            # flashed red (2026-12-16).
            easier = _NEED_WEIGHT.get(now["need"].get(key), 0) < _NEED_WEIGHT.get(seen["need"].get(key), 0)
            out.append((key, "need", key in now["need"] and not easier,
                        _NEED_SAID.get(now["need"].get(key), "No longer asks for a log-in.")))
    from .platforms import PLATFORMS, tool_name
    names = {p.id: tr(p.name) for p in PLATFORMS}
    listed = []
    # Shown on its row when Sites opens, then marked seen by mark_seen (the
    # user, 2026-12-08: no box, no "new" tag).
    for key, kind, added, text in out:
        site, _, program = key.partition("|")
        listed.append({"id": f"{kind}|{key}", "site": site, "site_name": names.get(site, site), "program": program,
                       "program_name": tool_name(program), "kind": kind, "added": added, "text": text})
    return {"changes": listed, "date": signs["updated"]}


def mark_seen(shown: str | None = None) -> str:
    """OK pressed: the list in use is now what the user saw. "" or why not.
    `shown`: the date of the list the box showed. A newer list taken since
    is not marked seen -- "Got it" hid a warning nobody had seen (round 17);
    "changed" then, and the page shows the new list."""
    signs = current()
    if not signs:       # an empty snapshot would show every sign as "new" later
        return tr("the list of warnings is not loaded")
    if shown is not None and shown != signs.get("updated", ""):
        return "changed"
    return _save_seen(signs)


# ---------------------------------------------------------------- the fetch

def _due() -> bool:
    if time.time() - _state["tried"] < RETRY_AFTER:
        return False
    try:
        age = time.time() - CACHE.stat().st_mtime
        # A file dated in the future (the clock was ahead) is due, not fresh (round 23).
        return age > CACHE_HOURS * 3600 or age < 0
    except OSError:
        return True


def refresh() -> str:
    """Fetch the list from GitHub now; "" when it was taken, else why not."""
    from .tools import _USER_AGENT
    _state["tried"] = time.time()
    try:
        request = urllib.request.Request(URL, headers={"User-Agent": _USER_AGENT})
        with urllib.request.urlopen(request, timeout=20) as response:
            # Only from GitHub's file host, whatever a redirect says.
            if not response.geturl().startswith("https://raw.githubusercontent.com/"):
                return tr("the answer came from another address")
            raw = response.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as problem:
        # 404: the file is not on GitHub (not pushed yet, or the repository moved).
        return tr("GitHub answered {code}", code=problem.code)
    except Exception as problem:
        return tr("GitHub could not be reached ({why})", why=type(problem).__name__)
    if len(raw) > MAX_BYTES:
        return tr("the answer is too big to be a list of warnings")
    signs, problems = read_text(raw)
    if signs is None:
        return tr("the list was not used ({why})", why=problems[0])
    with _lock:
        kept = _load(CACHE, _FETCHED)
    if kept and kept["updated"] > signs["updated"]:
        # An old copy from GitHub's cache (max-age=300) must not bring a
        # removed sign back over a newer one already kept.
        return tr("GitHub gave an older list than the one kept")
    temp = CACHE.with_suffix(".tmp")
    try:
        with _lock:
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            temp.write_bytes(raw)
            os.replace(temp, CACHE)
    except OSError as problem:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass
        return tr("the list could not be saved ({why})", why=problem.strerror or problem)
    for problem in problems:
        _say(tr("a line of the list of warnings {where} was left out ({why}).", where=tr(_FETCHED), why=problem))
    _state["generation"] += 1
    _state["signs"] = None                  # read again, the newer of the two
    # A failure after this success is said again (it was said once already).
    # (Kept apart, not found by its words: they are in the user's language.)
    _state["said"] -= _state["fetch_said"]
    _state["fetch_said"] = set()
    return ""


def refresh_soon() -> None:
    """Fetch in the background when due (never blocking, decision 8); a failure
    is said in the Console, and the list in use stays."""
    with _lock:
        if _state["running"] or not _due():
            return
        _state["running"] = True

    def work():
        try:
            why = refresh()
        except Exception as problem:        # never a thread dying in silence
            why = tr("an error in {app} ({why})", why=type(problem).__name__)
        finally:
            _state["running"] = False
        # Kept for the Sites page too: only the Console said it, and the page
        # showed a week-old list with no word (round 17 of the hunt).
        _state["problem"] = why
        if why:
            said = tr("the list of warnings was not updated: {why}. The last one stays.", why=why)
            _state["fetch_said"].add(said)
            _say(said)

    threading.Thread(target=work, daemon=True).start()
