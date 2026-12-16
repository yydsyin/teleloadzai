"""The installer's "Which sites do you use?" page (decisions 5 and 17).

The installer (Inno Setup, step 6) copies the app, then runs

    Teleloadzai.exe --install-tools youtube,tiktok --progress-file <file>

This mode opens no window and starts no server. It turns the ticked sites into
programs -- every program of each site (the user, 2026-12-14: "the installed
programs should include the second choice"; until then the first that needs
no Python) -- and installs them with the app's own code (`tools.install`:
FFmpeg comes with the first one, Teleloadzai's own Python with gallery-dl or
yutto). One failure never stops the others (decision 17: "never blocks on
one").

The installer cannot see our process, so it reads the progress file, which is
replaced whole at each change (written to a .tmp, then renamed):

    ALIVE <n>                 changes every 2 s while we live: the installer knows we did not die
    TOTAL <programs>
    NOW <i> <tool id> <percent> <the step, in words>
    OK <tool id> <version>
    FAIL <tool id> <why, in words>
    END                       the last line, written once everything was tried

Exit code: 0 all installed, 1 at least one failed, 2 the request was wrong.
"""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path

from . import cookies, platforms, tools
from .texts import tr


# The sites, then the direct stream links (.m3u8, .mpd): no site, so "All
# sites" left N_m3u8DL-RE out (the user, 2026-12-16).
_CHOICES = (*platforms.PLATFORMS, platforms.STREAM)


def tools_for(site_ids: list[str]) -> tuple[list[str], list[str]]:
    """The programs these sites need, in order, and the site ids not known."""
    wanted: list[str] = []
    unknown: list[str] = []
    for site in site_ids:
        platform = next((p for p in _CHOICES if p.id == site), None)
        if platform is None or not platform.tools:
            unknown.append(site)
            continue
        for option in platform.tools:
            if tools.spec(option.tool_id) is not None and option.tool_id not in wanted:
                wanted.append(option.tool_id)
    return wanted, unknown


def installer_sites() -> list[tuple[str, str]]:
    """(id, name) of every box the setup window lists: the sites with a
    program it can install, and the direct stream links, last."""
    return [(p.id, p.name) for p in _CHOICES if tools_for([p.id])[0]]


class _Progress:
    """The progress file. Every write replaces it whole."""

    def __init__(self, path: Path, total: int) -> None:
        self.path = path
        self.lines: list[str] = [f"TOTAL {total}"]
        self.now = ""
        self.alive = 0
        self.lock = threading.Lock()
        self.last = 0.0

    def _write(self, final: bool = False) -> None:
        text = "\n".join([f"ALIVE {self.alive}", *self.lines, *([self.now] if self.now else []),
                          *(["END"] if final else [])]) + "\n"
        tmp = self.path.with_name(self.path.name + ".tmp")
        # The installer may be reading the file just then: Windows refuses
        # the rename for that instant. A progress line can wait for the next
        # one; the last write (END) must arrive, so it tries for 10 s.
        tries = 50 if final else 3
        for _ in range(tries):
            try:
                tmp.write_text(text, encoding="utf-8-sig")
                os.replace(tmp, self.path)
                return
            except OSError:
                time.sleep(0.2)

    def step(self, index: int, tool_id: str, percent: int, words: str) -> None:
        with self.lock:
            words = " ".join(str(words).split())[:200]
            self.now = f"NOW {index} {tool_id} {max(0, min(100, int(percent)))} {words}"
            if time.monotonic() - self.last > 0.3:
                self.last = time.monotonic()
                self._write()

    def done(self, line: str) -> None:
        with self.lock:
            self.lines.append(" ".join(line.split())[:400])
            self.now = ""
            self._write()

    def beat(self) -> None:
        with self.lock:
            self.alive += 1
            self._write()

    def end(self) -> None:
        with self.lock:
            self.now = ""
            self._write(final=True)


def run(site_text: str, progress_file: str) -> int:
    sites = [s.strip() for s in site_text.split(",") if s.strip()]
    wanted, unknown = tools_for(sites)
    progress = _Progress(Path(progress_file), len(wanted))
    stop = threading.Event()

    def heartbeat() -> None:
        while not stop.wait(2):
            progress.beat()

    beating = threading.Thread(target=heartbeat, daemon=True)
    beating.start()
    failed = False
    try:
        for site in unknown:
            progress.done(f"FAIL {site} " + tr("No program to install for this site."))
            failed = True
        for index, tool_id in enumerate(wanted, start=1):
            name = tools.spec(tool_id).name
            # The whole turn in the try: an error in the "already here?" look
            # skipped this program and every later one with no FAIL line, and
            # the installer, reading END, said all went well (tier A hunt,
            # 2026-12-13, probed).
            try:
                if tools.installed_path(tool_id) is not None:
                    progress.done(f"OK {tool_id} {tools.installed_version(tool_id) or '-'}")
                    continue
                progress.step(index, tool_id, 0, name)
                version = tools.install(
                    tool_id, lambda words, percent, size=None, i=index, t=tool_id, n=name:
                    progress.step(i, t, percent, f"{n} · {words}"))
                progress.done(f"OK {tool_id} {version or '-'}")
            except Exception as problem:            # said in the installer, never hidden
                progress.done(f"FAIL {tool_id} {cookies.redact(str(problem))}")
                failed = True
    finally:
        stop.set()
        beating.join(timeout=5)
        progress.end()
    return 1 if failed else 0
