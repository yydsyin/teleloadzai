"""Is every sentence in the code translatable? Fails (exit 1) when one is not.

Run from the project folder:  python dev/texts_check.py

The text table (teleloadzai/texts/en.json) is made only from sentences
already in tr() / tr_n() / N() or marked data-t: a sentence nobody wrapped
never reaches it, and comparing words is not enough -- "(automatic)" was
translated at one place and not at another (the careful check of
2026-12-13). So this check goes BY PLACE:

1. every text dev/texts_list.py finds in the code (file + line) must sit at
   a place the table records (its "where", within a few lines -- a call's
   sentence can start lines below it), or be on ON_PURPOSE below, matched by
   file and exact text, with its reason;
2. no CSS `content:` may hold words: it never goes through tr() (the empty
   Console's sentence, 2026-12-13); use content: attr(data-...) with
   data-t-attr.

What it cannot see: a text of one or two words (texts_list.py lists three
or more), and a sentence put together in pieces. The test language
("pseudo", in the test copy) shows those on the screen.
"""
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
APP = HERE.parent / "teleloadzai"
NEAR = 4
# A value in a sentence: {name}, ${...} in the page, {…} as texts_list.py writes it.
VALUE = re.compile(r"\$\{(?:[^{}]|\{[^{}]*\})*\}|\{[^{}]*\}")

# English on purpose: file -> {exact text as texts_list.py gives it: reason}.
PRINTED = "only printed in a developer's console"
CODE = "code, markup or a file name, not a sentence"
THEIRS = "another program's words, searched for in its output"
SIGN_RULE = "why a sign line was refused: Console only, English on purpose (batch 3)"
REPORT = "the copied failure report: for the program's authors, in English"
ON_PURPOSE = {
    "platforms.py": {
        "7.43 复制打开抖音，看看… [[https://v.douyin.com/AbCdEf12/]] 10/15": "what Douyin's app copies",
        "98 … 😆 [[http://xhslink.com/o/AbCdEf]]，复制本条信息…": "what Xiaohongshu's app copies",
    },
    "index.html": {
        '[${out}${"·".repeat(Math.max(1, Math.round(letters * 0.4)))}]': "the test language itself",
        "[data-t], [data-t-attr]": CODE,
        "(prefers-color-scheme: dark)": CODE,
        "Joshua Strang, US Air Force": "a photographer's name, as the photo's licence asks",
        "Alchemist-hp, Free Art License": "a photographer's name and the licence's own name",
        "Ivan Radic, CC BY 2.0": "a photographer's name and the licence's own name",
        "tip-icon icon-warn": CODE,
        '<option value="${v}" disabled>\\u{1F512}︎ ${qualityLabel(v)}</option>': CODE,
        '<option value="${v}">${qualityLabel(v)}</option>': CODE,
        "${text} ${Math.round((Date.now() - started) / 1000)} s": "a sentence already translated, then seconds",
        "[the rest hidden]": REPORT,
        "${job.quality} kbps": REPORT,
        "${job.error_from_tool ? tool : APP_NAME} said:": REPORT,
        "${Math.min(percent, 100)}%": CODE,
        '<span class="imark" aria-hidden="true"></span><span class="iname"></span><span class="istate"></span>': CODE,
        "job state-": CODE,
        "more-menu hidden": CODE,
        "width:${progress.percent || 0}%": CODE,
        "noopener noreferrer": CODE,
        "${text} ↗": "a translated sentence and an arrow",
        "── ${line.text} ──": "a Console line already translated, framed",
        "label site-name": CODE,
        "(max-width: 1100px)": CODE,
        "(prefers-reduced-motion: reduce)": CODE,
        "-F https://…": "the Console's example of a command, typed as is (decision 42)",
        "${-(Date.now() - flashStarted)}ms": CODE,
    },
    "__main__.py": {
        "{…} {…} - close the window to stop.": PRINTED,
        "{…} download(s) stopped.": PRINTED,
        "open a browser tab instead of the app window": "a developer's command-line help",
        "only run the server, open nothing": "a developer's command-line help",
        "for the installer: install the programs of these sites, then exit":
            "command-line help of the installer's mode; the user never types it",
        "with --install-tools: where the installer reads the progress":
            "command-line help of the installer's mode; the user never types it",
        "for the installer: the window asking which sites, then exit":
            "command-line help of the installer's mode; the user never types it",
        "The window engine (pywebview) is missing -- using the browser.": PRINTED,
        "The window engine (pywebview) is missing: no setup window.": PRINTED,
        "The Console's command was stopped.": PRINTED,
        "{…}'s server stopped.": PRINTED,
        "{…} cookies of sites no longer supported were removed.": PRINTED,
        "Could not stop the Console's command:": PRINTED,
        "Could not forget the log-ins:": PRINTED,
    },
    "closing.py": {"The closing box:": PRINTED, "Could not show the window:": PRINTED},
    "cookies.py": {"for the authentication": THEIRS},
    "commands.py": {
        '<link> best -o "live.ts" --hls-duration 00:00:30': "a command typed as is (decision 42)",
        "<link> --auto-select --save-name video": "a command typed as is (decision 42)",
    },
    "detect.py": {
        "default : {…} ({…})": PRINTED, "tool : NONE": PRINTED, "or : {…} ({…})": PRINTED,
        "short link: could NOT follow it ({…})": PRINTED, "real link :": PRINTED,
    },
    "jobs.py": {
        "[download] Finished downloading playlist": THEIRS,
        "already in this folder": "reads rows saved before batch 5, in English then",
        "at the next start": "reads rows saved before batch 5, in English then",
        "still in the folder as": "reads rows saved before batch 5, in English then",
        "jobs (unreadable {…}).json": CODE,
    },
    "login.py": {
        "not a table": "an error's reason, always wrapped in a translated sentence",
        "delete the login profile at the next start": "the text of a marker file",
        "logins (unreadable {…}).json": CODE,
    },
    "needs.py": {"not a table": "an error's reason, always wrapped in a translated sentence",
                 "needs (unreadable {…}).json": CODE},
    "notify.py": {"Could not bring the window to the front:": PRINTED,
                  "The icon near the clock could not do it:": PRINTED},
    "runners.py": {
        "Live stream found": THEIRS, "no recipe for": "a developer's error",
        "Traceback (most recent call last)": THEIRS, "cannot import yt-dlp": THEIRS, "\\bERROR ?: Failed\\s*$": THEIRS,
        "Could not note the work folder {…} in {…}.": PRINTED,
    },
    "server.py": {
        "settings (unreadable {…}).json": CODE, "bad mode or quality": "a bad request: never from the page",
        "not a table": "an error's reason, always wrapped in a translated sentence",
        "no runner for": "a bad request: never from the page",
    },
    "signs.py": {
        "neither a warning nor a codec from the list": SIGN_RULE, "not a set of fields": SIGN_RULE,
        "its evidence is not a short text": SIGN_RULE, "a bad 'codec_why'": SIGN_RULE, "a bad height": SIGN_RULE,
        "an unknown need": SIGN_RULE, "an unknown link fix": SIGN_RULE, "no short text": SIGN_RULE, "a bad '{…}'": SIGN_RULE,
        "the part '{…}' is missing": SIGN_RULE, "{…}: not a list": SIGN_RULE, "it is too big": SIGN_RULE,
        "not a snapshot": SIGN_RULE, "an unknown site": SIGN_RULE, "it could not be read ({…})": SIGN_RULE,
        "an unknown program": SIGN_RULE,
        "Now needs your log-in.": "a change's text no screen shows since 2026-12-08 (the Sites flashes)",
        "Now needs one visit of the site, no log-in.": "a change's text no screen shows since 2026-12-08",
        "Now asks for an account.": "a change's text no screen shows since 2026-12-08",
        "Works again: its warning is removed.": "a change's text no screen shows since 2026-12-08",
        "No longer asks for a log-in.": "a change's text no screen shows since 2026-12-08",
        "Now warned: it failed in our last check ({…}).": "a change's text no screen shows since 2026-12-08",
    },
    "texts.py": {
        "The {…} texts could not be read ({…}). English is used.": "said when the language itself cannot be read",
        "not a table": "an error's reason, always wrapped in a translated sentence",
    },
    "tools.py": {
        "No matching distribution found": "pip's own words, searched in its answer",
        "Could not find a version": "pip's own words, searched in its answer",
        "Teleloadzai tool manager": "the name sent to GitHub",
        "GPL-3.0 or later": "a licence's name",
        "from importlib.metadata import version; print(version('{…}'))": CODE,
    },
    "toolservers.py": {"please select language": THEIRS},
    "ytdlp.py": {
        "[download] Downloading item": THEIRS, "HTTP Error 416": THEIRS,"[info] Writing video subtitles to:": THEIRS, "HTTP Error (403|404|410)": THEIRS},
    "dialogs.py": {},           # its PowerShell scripts: see CODE_FILES_START
}
# Texts that start like a script are code, whatever follows.
CODE_STARTS = ("Add-Type ", "; if (", ";if (")


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    table = json.loads((APP / "texts" / "en.json").read_text(encoding="utf-8"))
    # Each place the table records, with ITS sentence's words: a text passes
    # only beside a sentence with the same words. By place alone, an English
    # sentence written next to a translated one passed (tier A hunt,
    # 2026-12-13, proven three ways); by words alone, "(automatic)" passed
    # because it was translated somewhere else.
    places: dict[str, list[tuple[int, str]]] = {}
    for key, entry in table.items():
        if not isinstance(entry, dict):
            continue
        words = "\0".join(VALUE.sub("\0", " ".join(s.split())) for s in (key, entry.get("other") or ""))
        for where in entry.get("where", []):
            name, _, line = where.rpartition(":")
            if line.isdigit():
                places.setdefault(name, []).append((int(line), words))

    page_css = (APP / "web" / "index.html").read_text(encoding="utf-8").split("<script>")[0]
    css_classes = set(re.findall(r"\.([a-z][\w-]*)", page_css)) | set(re.findall(r'class="([^"]*)"', page_css) and
                                                                  " ".join(re.findall(r'class="([^"]*)"', page_css)).split())
    with tempfile.TemporaryDirectory() as folder:
        found = Path(folder) / "texts.json"
        run = subprocess.run([sys.executable, str(HERE / "texts_list.py"), str(found)],
                             capture_output=True, text=True)
        if run.returncode or not found.exists():
            print("texts_list.py failed:", run.stderr[-800:])
            return 1
        rows = json.loads(found.read_text(encoding="utf-8"))

    # An f-string comes whole ("py-f") and in pieces ("py"): the whole one only,
    # as docs/TEXTS.md does.
    whole = {(name, line) for name, line, kind, _ in rows if kind == "py-f"}
    rows = [r for r in rows if not (r[2] == "py" and (r[0], r[1]) in whole)]
    missed, used = [], set()
    for name, line, kind, text in rows:
        if name == "signs.json":
            continue            # the table holds every shown field of the sign list
        text = " ".join(text.split())
        if text in ON_PURPOSE.get(name, {}):
            used.add((name, text))
            continue
        if "tr(" in text or "tr_n(" in text:
            # A template around a tr() call: the call is judged itself; the
            # rest of the template (its markup, its labels) is judged here.
            text = re.sub(r"\$\{.*$", " ", VALUE.sub(" ", text))
            if "tr(" in text or "tr_n(" in text:
                continue
        if name == "index.html" and all(w in css_classes or "-" in w for w in text.split()):
            continue            # class names ("ghost tiny", "login-site"), not words
        if name == "index.html" and re.search(r'<|="', text):
            # A line of markup: only its words and its labels are shown.
            # Each label is its own sentence.
            labels = re.findall(r'(?:aria-label|title|placeholder|alt|data-empty)="([^"]*)"', text)
            shown = [re.sub(r'<[^>]*>?|[\w-]+="[^"]*"|^[^<]*?>|<\w+|>', " ", text), *labels]
        else:
            shown = [text]
        # Two letters make a word here: "{size} KB" is one ("KB").
        shown = [" ".join(t.split()) for t in shown if re.search(r"[A-Za-z]{2}", VALUE.sub(" ", t))]
        if all(any(abs(line - at) <= NEAR and all(p.strip() in words for p in VALUE.split(t) if p.strip())
                   for at, words in places.get(name, ()))
               for t in shown):
            continue
        if not shown:
            continue            # markup or code with no word shown
        if text.startswith(CODE_STARTS) or re.match(r"^<(stop|path|svg|rect|defs)\b|^M[\d.]", text) \
                or re.match(r"^[\w\s\-]*(stroke|viewBox|fill)=", text):
            continue
        missed.append(f"{name}:{line}: {text[:120]}")

    page = (APP / "web" / "index.html").read_text(encoding="utf-8")
    for match in re.finditer(r"content:\s*(\"[^\"]*\"|'[^']*')", page):
        if re.search(r"[A-Za-z]{3}", match.group(1)):
            missed.append(f"index.html:{page.count(chr(10), 0, match.start()) + 1}: CSS content "
                          f"{match.group(1)[:80]} -- never translated")

    stale = [f"{name}: {text[:80]}" for name, texts in ON_PURPOSE.items() for text in texts
             if (name, text) not in used]
    for line in missed:
        print("NOT TRANSLATABLE", line)
    for line in stale:
        print("no longer in the code (remove it from ON_PURPOSE):", line)
    print(f"{len(rows)} texts read · {len(missed)} not translatable · {len(stale)} stale exceptions")
    return 1 if missed or stale else 0


if __name__ == "__main__":
    sys.exit(main())
