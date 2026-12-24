"""The project page in three languages: do they still say the same thing?

    python dev/readme_check.py [folder]

Run it after any change to a README. It compares the French and Chinese pages
with the English one (sections, lists, links, files, sites, dates), and all three
with the app itself: every site, and the words of the buttons they name.
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGES = {"en": "README.md", "fr": "README.fr.md", "zh": "README.zh-CN.md"}
# Buttons and pages of the app named in the text, by their English key.
APP_WORDS = ("Paste", "Download", "Sites", "Forget them")


def slug(title: str) -> str:
    """The address GitHub gives a title: small letters, no punctuation."""
    return re.sub(r"[^\w\- ]", "", title.strip().lower()).replace(" ", "-")


def shape(text: str) -> dict:
    """What must be the same in every language."""
    code = re.findall(r"^```.*?^```", text, re.M | re.S)
    links = re.findall(r"\]\(([^)#][^)]*)\)", text) + re.findall(r'href="([^"]+)"', text)
    return {
        "sections": len(re.findall(r"^## ", text, re.M)),
        "bullets": len(re.findall(r"^- ", text, re.M)),
        "numbered steps": len(re.findall(r"^\d\. ", text, re.M)),
        "table rows": len(re.findall(r"^\|", text, re.M)),
        "questions": text.count("<details>"),
        "notes": sorted(re.findall(r"^> \[!(\w+)\]", text, re.M)),
        "links": sorted(link for link in links if not link.startswith("https://img.shields.io")
                        and link not in PAGES.values()),
        "file names": sorted(re.findall(r"`([^`\n]+)`", re.sub(r"^```.*?^```", "", text, flags=re.M | re.S))),
        "commands": code,
        "pictures": sorted(re.sub(r"pictures/(fr|zh)/", "pictures/", src)
                           for src in re.findall(r'<img src="([^"]+)"', text)),
    }


def sites(text: str) -> list[str]:
    """The names in the table of sites."""
    rows = re.findall(r"^\| \*\*[^|]+\*\* \| ([^|<*]+) \|$", text, re.M)
    return [name.strip() for row in rows for name in re.split("[,、]", row)]


def check(folder: Path) -> list[str]:
    sys.path.insert(0, str(ROOT))
    from teleloadzai import platforms
    problems = []
    pages = {code: (folder / name).read_text(encoding="utf-8") for code, name in PAGES.items()}
    tables = {code: json.loads((ROOT / f"teleloadzai/texts/{code}.json").read_text(encoding="utf-8"))
              for code in ("fr", "zh")}
    english = shape(pages["en"])
    ours = {p.name for p in platforms.PLATFORMS if p.id in platforms.GUIDES}
    dates = {}
    for code, text in pages.items():
        name = PAGES[code]
        said = lambda key: key if code == "en" else tables[code].get(key, key)
        for what, value in shape(text).items():
            if value != english[what]:
                here = value if isinstance(value, int) else [v for v in value if v not in english[what]]
                there = english[what] if isinstance(value, int) else [v for v in english[what] if v not in value]
                problems.append(f"{name}: {what} differ from the English page: {here} / {there}")
        want, have = {said(site) for site in ours}, sites(text)
        if set(have) != want or len(have) != len(want):
            problems.append(f"{name}: sites not as in the app: missing {want - set(have)}, unknown {set(have) - want}")
        for key in APP_WORDS:
            if f"**{said(key)}**" not in text:
                problems.append(f"{name}: the app's word {said(key)!r} is not named in bold")
        titles = {slug(t) for t in re.findall(r"^## (.+)$", text, re.M)}
        for anchor in re.findall(r"\]\(#([^)]+)\)", text):
            if anchor not in titles:
                problems.append(f"{name}: a link goes to a missing section: #{anchor}")
        for src in re.findall(r'<img src="([^"]+)"', text) + re.findall(r"\]\((?!https?:|#)([^)]+)\)", text):
            if not (folder / src).exists() and not (ROOT / src).exists():
                problems.append(f"{name}: no such file: {src}")
        for other in PAGES.values():
            if other != name and f"({other})" not in text:
                problems.append(f"{name}: no link to {other}")
        line = next((l for l in text.split("\n") if l.startswith("**") and "2026" in l or "**截至" in l), "")
        dates[code] = tuple(sorted(int(n) for n in re.findall(r"\d+", line) if int(n) != 12))
    if len(set(dates.values())) > 1:
        problems.append(f"the date of the sites' state is not the same: {dates}")
    return problems


if __name__ == "__main__":
    folder = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else ROOT
    found = check(folder)
    for problem in found:
        print(problem)
    print(f"{len(found)} problems" if found else "the three pages agree")
    sys.exit(1 if found else 0)
