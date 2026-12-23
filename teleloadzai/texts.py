"""Every sentence the user sees goes through here: one table per language.

The roadmap's step 1 (the user's order of 2026-12-08): make the app
translatable, English only. The English sentence is its own key, so the
code stays readable and a translator reads real sentences:

    tr("{tool} is not installed.", tool="yt-dlp")
    tr_n(count, "{n} sign changed", "{n} signs changed")

- A value has a NAME ({tool}), never a position: Chinese often puts the
  words in another order.
- A count has its forms: English and French "one" / "other" (French says
  "0 signe", singular), Chinese one form only.
- {app} is always the app's name (decision 1: one constant).
- A missing translation shows the English, never a blank.
- A program's own words (yt-dlp's error...) never come here: they are shown
  as the program said them, washed (decisions 37, 38).

`teleloadzai/texts/<code>.json` holds a language: English key -> its text,
or {"one": ..., "other": ...} for a count. English needs no file. The
language "pseudo" is a test language, made on the fly: every sentence
becomes odd letters and 40 % longer, so a sentence left in plain English,
or a place too tight for French, shows at once on the screen.
"""
from __future__ import annotations

import json
import re
from datetime import date
from functools import cache
from pathlib import Path

from .config import APP_NAME

TABLES = Path(__file__).resolve().parent / "texts"
# The languages a user can choose. AUTO, the usual one: Windows' own language
# when the app has it, else English.
LANGUAGES = ("en", "fr", "zh")
AUTO = "auto"
TEST_LANGUAGE = "pseudo"

# Is the count's "one" form used? Each language has its own rule.
_ONE = {"en": lambda n: n == 1, "fr": lambda n: n in (0, 1), "zh": lambda n: False,
        TEST_LANGUAGE: lambda n: n == 1}

_language = "en"
_table: dict = {}
_VALUE = re.compile(r"( ?)\{([a-z_]+)\}( ?)")


def windows_language() -> str:
    """The language Windows shows its own menus in, "en" when the app has no
    table for it (or outside Windows). Any Chinese gives ours, Simplified."""
    try:
        import ctypes
        primary = ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF
    except (AttributeError, OSError):
        return "en"
    return {0x0C: "fr", 0x04: "zh"}.get(primary, "en")


def set_language(code: str) -> str:
    """Use this language from now on; "" or the problem in words (the
    English stays then). Called at start and when the setting changes."""
    global _language, _table
    if code == AUTO:
        code = windows_language()
    if code in ("en", TEST_LANGUAGE) or not isinstance(code, str):
        _language, _table = (code if code == TEST_LANGUAGE else "en"), {}
        return ""
    try:
        table = json.loads((TABLES / f"{code}.json").read_text(encoding="utf-8"))
        if not isinstance(table, dict):
            raise ValueError("not a table")
    except (OSError, ValueError) as problem:
        _language, _table = "en", {}
        return f"The {code} texts could not be read ({problem}). English is used."
    _language, _table = code, table
    return ""


def language() -> str:
    return _language


def _chinese(letter: str) -> bool:
    return "\u4e00" <= letter <= "\u9fff"


def _fill(text: str, values: dict) -> str:
    """The {names} filled. In Chinese a space stands between a Latin name and
    the text around it, never between two Chinese words: "登录 YouTube", but
    "登录抖音" (the page's fillTexts does the same)."""
    values = {"app": APP_NAME, **values}

    def one(m: re.Match) -> str:
        if m.group(2) not in values:
            return m.group(0)
        value, before, after = str(values[m.group(2)]), m.group(1), m.group(3)
        if _language == "zh" and value:
            if _chinese(value[0]) and _chinese(text[m.start() - 1:m.start()]):
                before = ""
            if _chinese(value[-1]) and _chinese(text[m.end():m.end() + 1]):
                after = ""
        return before + value + after
    return _VALUE.sub(one, text)


def tr(text: str, **values) -> str:
    """`text` in the chosen language, its {names} filled."""
    if _language == TEST_LANGUAGE:
        return _fill(pseudo(text), values)
    found = _table.get(text)
    return _fill(found if isinstance(found, str) and found else text, values)


def tr_n(n: int, one: str, other: str, **values) -> str:
    """The form of a count: `one` or `other` in English (the key is `one`).
    {n} is the count."""
    values = {"n": n, **values}
    is_one = _ONE.get(_language, _ONE["en"])(n)
    if _language == TEST_LANGUAGE:
        return _fill(pseudo(one if is_one else other), values)
    found = _table.get(one)
    if isinstance(found, dict):
        chosen = found.get("one") if is_one else found.get("other")
        if isinstance(chosen, str) and chosen:
            return _fill(chosen, values)
    return _fill(one if is_one else other, values)


def N(text: str) -> str:
    """Marks a sentence for the table where it is written, translated later
    where it is shown (a table of words, a default): returns it unchanged."""
    return text


_ACCENTS = str.maketrans("aeiouyAEIOUYcnsgzCNSGZ", "åéîöûýÅÉÎÖÛÝçñšĝžÇÑŠĜŽ")
_KEEP = re.compile(r"(\{[a-z_]+\}|<[^>]*>|&[a-z]+;|https?://\S+)")


def pseudo(text: str) -> str:
    """The test language: letters changed, 40 % longer, in brackets; a
    {name}, a tag, an entity and a link are kept as they are."""
    parts = _KEEP.split(text)
    out = "".join(p if i % 2 else p.translate(_ACCENTS) for i, p in enumerate(parts))
    letters = sum(c.isalpha() for c in text)
    return f"[{out}{'·' * max(1, round(letters * 0.4))}]"


@cache
def in_every_language(text: str) -> tuple[str, ...]:
    """One of our sentences in each language, to know it again in a row saved
    before the language was changed (a language that cannot be read is left out)."""
    said = [text]
    for code in LANGUAGES[1:]:
        try:
            other = json.loads((TABLES / f"{code}.json").read_text(encoding="utf-8")).get(text)
        except (OSError, ValueError, AttributeError):
            continue
        if isinstance(other, str) and other:
            said.append(other)
    return tuple(said)


_MONTHS = {"en": ("January", "February", "March", "April", "May", "June", "July", "August",
                  "September", "October", "November", "December"),
           "fr": ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
                  "septembre", "octobre", "novembre", "décembre")}


def day(iso: str) -> str:
    """"2026-11-16" as a reader writes it: "16 November", "16 novembre",
    "11月16日"; with its year when that is not this year. Not a date: as it is."""
    try:
        then = date.fromisoformat(iso)
    except ValueError:
        return iso
    other_year = then.year != date.today().year
    if _language == "zh":
        return (f"{then.year}年" if other_year else "") + f"{then.month}月{then.day}日"
    number = "1er" if _language == "fr" and then.day == 1 else str(then.day)
    return f"{number} {_MONTHS.get(_language, _MONTHS['en'])[then.month - 1]}" + (f" {then.year}" if other_year else "")


def page_table() -> dict:
    """What the page receives: its language, and that language's table."""
    return {"lang": _language, "texts": _table}
