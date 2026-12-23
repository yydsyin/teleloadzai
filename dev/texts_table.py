"""Makes the text table: every sentence the user sees, read from the code.

The roadmap's step 1 (2026-12-09). It collects, with where each is used:
- tr("..."), tr_n(n, "one", "other") and N("...") in teleloadzai/*.py and in
  web/index.html's script;
- the markup's data-t texts and data-t-attr attributes.

It writes teleloadzai/texts/en.json: {key: {"where": [...], "other": "..."
for a count}}. A translation (fr.json, zh.json) uses the same keys.

It also lists every tr() / tr_n() whose sentence is not written in the call
(tr(label), tr(ITEM_WORDS[x])): those keys must come from an N("...") or a
Python N("...") somewhere, or the table misses them.

A language is also compared with it (2026-12-23): a sentence missing, a
{value} that differs or a count form missing is said, and --check fails.
The app would show that sentence in English, with no word.

    python dev/texts_table.py            # writes the table, prints counts
    python dev/texts_table.py --check    # writes nothing; exit 1 if it would change
"""
from __future__ import annotations

import ast
import json
import re
import sys
from html.parser import HTMLParser
from pathlib import Path

sys.stdout.reconfigure(errors="replace")     # a Windows console may not know a letter
ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "teleloadzai"
PAGE = APP / "web" / "index.html"
OUT = APP / "texts" / "en.json"

table: dict[str, dict] = {}
dynamic: list[str] = []


def add(key: str, where: str, other: str | None = None) -> None:
    entry = table.setdefault(key, {"where": []})
    if where not in entry["where"]:
        entry["where"].append(where)
    if other is not None:
        entry["other"] = other


# ---- Python: tr / tr_n / N with written strings
for path in sorted(APP.glob("*.py")):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, (ast.Name, ast.Attribute))):
            continue
        name = node.func.id if isinstance(node.func, ast.Name) else node.func.attr
        if name not in ("tr", "tr_n", "N") or path.name == "texts.py":
            continue
        args = node.args[1:] if name == "tr_n" else node.args[:1]
        where = f"{path.name}:{node.lineno}"
        if all(isinstance(a, ast.Constant) and isinstance(a.value, str) for a in args) and args:
            add(args[0].value, where, args[1].value if name == "tr_n" and len(args) > 1 else None)
        elif name != "N":
            dynamic.append(where)

# ---- The sign list's sentences (decision 43): shown through tr(); one that
# comes later, from GitHub, stays in English until the app's next version.
signs = json.loads((APP / "signs.json").read_text(encoding="utf-8"))
for section, field in (("quality", "text"), ("download_fails", "next")):
    for entry in signs.get(section, {}).values():
        if entry.get(field):
            add(entry[field], f"signs.json:{section}")

# ---- The page's script: tr / tr_n / N with written strings
page = PAGE.read_text(encoding="utf-8")
script_at = page.index("<script>")
script = page[script_at:]
line_of = lambda pos: page.count("\n", 0, script_at + pos) + 1
STR = r"""("(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'|`(?:[^`\\$]|\\.|\$(?!\{))*`)"""
CALL = re.compile(r"(?<![\w.$])(tr|tr_n|N)\(\s*")


def js_string(text: str) -> str:
    body = text[1:-1]
    return re.sub(r"\\(.)", lambda m: {"n": "\n", "t": "\t"}.get(m.group(1), m.group(1)), body)


for m in CALL.finditer(script):
    line_start = script.rfind("\n", 0, m.start()) + 1
    # A comment naming tr(), not a call: the line starts as a comment, or a
    # "//" stands before it. Not any "*" before it: "1024 * 1024) return
    # tr(...)" was taken for a comment, and "{size} KB" never reached the
    # table (texts_check.py, 2026-12-13).
    if re.search(r"^\s*(//|/?\*)|(^|\s)//", script[line_start:m.start()]):
        continue
    name, rest = m.group(1), script[m.end():]
    if name == "tr_n":
        comma = re.match(r"[^,()]*(?:\([^()]*\)[^,()]*)*,\s*", rest)
        rest = rest[comma.end():] if comma else ""
    first = re.match(STR, rest)
    where = f"index.html:{line_of(m.start())}"
    if not first:
        if name != "N" and not script[max(0, m.start() - 9):m.start()].endswith(("const ", "function ")):
            dynamic.append(where)
        continue
    other = None
    if name == "tr_n":
        second = re.match(r"\s*,\s*" + STR, rest[first.end():])
        other = js_string(second.group(1)) if second else None
    add(js_string(first.group(1)), where, other)


# ---- The page's markup: data-t and data-t-attr
class Markup(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.open: list[tuple[str, int, list[str]]] = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        line = self.getpos()[0]
        for attr in (a.get("data-t-attr") or "").split():
            if a.get(attr):
                add(a[attr], f"index.html:{line}")
        if "data-t" in a:
            self.open.append((tag, line, []))

    def handle_data(self, data):
        for _, _, parts in self.open:
            parts.append(data)

    def handle_endtag(self, tag):
        if self.open and self.open[-1][0] == tag:
            _, line, parts = self.open.pop()
            text = re.sub(r"\s+", " ", "".join(parts)).strip()
            if text:
                add(text, f"index.html:{line}")


Markup().feed(page[:script_at])

# ---- The markup's sentences nobody marked: they would stay in English
# (2026-12-10: a mark put in the closing tag left "About" untranslated).
SHOWN_AS_IT_IS = {"MP3", "MP4", "-F https://…",       # the same in every language
                  "English", "Français", "简体中文"}     # each in its own words
unmarked: list[str] = []


class Unmarked(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.open: list[tuple[str, bool]] = []

    def say(self, text):
        text = re.sub(r"\s+", " ", text).strip()
        if re.search("[A-Za-z]", re.sub("__[A-Z_]+__|github.com/", "", text)) and text not in SHOWN_AS_IT_IS:
            unmarked.append(f"index.html:{self.getpos()[0]} {text[:60]}")

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        for attr in ("aria-label", "placeholder", "title", "data-key"):
            if a.get(attr) and attr not in (a.get("data-t-attr") or "").split():
                self.say(a[attr])
        if tag not in ("meta", "link", "input", "br", "img", "hr"):
            self.open.append((tag, "data-t" in a))

    def handle_endtag(self, tag):
        while self.open and self.open.pop()[0] != tag:
            pass

    def handle_data(self, data):
        if not any(marked or tag in ("style", "title", "script") for tag, marked in self.open):
            self.say(data)


Unmarked().feed(page[:script_at])
for text in unmarked:
    print("NOT MARKED for translation:", text)

# ---- Each language against the table
def values(text: str) -> list[str]:
    return sorted(re.findall(r"\{(\w+)\}", text))


wrong: list[str] = []
for path in sorted(p for p in OUT.parent.glob("*.json") if p != OUT):
    words = json.loads(path.read_text(encoding="utf-8"))
    for key, entry in table.items():
        given = words.get(key)
        forms = given if isinstance(given, dict) else {"": given}
        needed = ({"other"} if path.stem == "zh" else {"one", "other"}) if "other" in entry else {""}
        if set(forms) != needed or not all(isinstance(v, str) and v.strip() for v in forms.values()):
            wrong.append(f"{path.stem}: missing: {key[:90]}")
        # A "1 link" may drop its {n}: the other values must all be there.
        elif any(set(values(v)) - {"n"} != set(values(entry.get("other", key))) - {"n"} for v in forms.values()):
            wrong.append(f"{path.stem}: other {{values}}: {key[:90]}")
    wrong += [f"{path.stem}: no longer used: {key[:90]}" for key in words if key not in table]
for text in wrong:
    print("LANGUAGE", text)

new = json.dumps(dict(sorted(table.items(), key=lambda kv: kv[0].lower())), ensure_ascii=False, indent=1) + "\n"
old = OUT.read_text(encoding="utf-8") if OUT.exists() else ""
counts = f"{len(table)} sentences ({sum('other' in e for e in table.values())} with a count form)"
if "--check" in sys.argv:
    print(counts, "· table", "up to date" if new == old else "STALE: run dev/texts_table.py")
    print(f"{len(dynamic)} tr() calls with no written sentence:", ", ".join(dynamic[:40]))
    sys.exit(0 if new == old and not unmarked and not wrong else 1)
OUT.parent.mkdir(exist_ok=True)
tmp = OUT.with_suffix(".tmp")
tmp.write_text(new, encoding="utf-8")
tmp.replace(OUT)
print(counts, "->", OUT.relative_to(ROOT))
print(f"{len(dynamic)} tr() calls with no written sentence:", ", ".join(dynamic[:40]))
