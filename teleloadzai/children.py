"""The programs we start die with Teleloadzai -- even when it is killed.

Closing the black console of `Teleloadzai.bat`, Task Manager, or a crash
skip every cleanup we write in Python. Until 2026-10-18 a download tool
then kept running unseen, and TikTokDownloader's or KS-Downloader's server
kept listening on 0.0.0.0 with the user's cookie, until the PC restarted
(found by the silent-failure hunt).

Windows has the answer itself: a **job object** with "kill on job close".
Every tool process is put in ours; Windows closes our handle when this
process ends, however it ends, and ends every process in the job with it.

Only the tools go in, never this process: a video the user opens from a row
("Open") is started by this process, and must not close when the app does.

⚠️ A tool is put in the job just after it starts. A program that starts a
second process within those few microseconds would leave that one outside
(yt-dlp.exe's launcher unpacks itself first, which takes far longer).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

_job = None
_lock = threading.Lock()


def _make_job():
    import ctypes
    from ctypes import wintypes

    class Basic(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64),
                    ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD),
                    ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t),
                    ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t),
                    ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class Counters(ctypes.Structure):
        _fields_ = [(name, ctypes.c_ulonglong) for name in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    class Extended(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", Basic),
                    ("IoInfo", Counters),
                    ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.CreateJobObjectW.argtypes = (wintypes.LPVOID, wintypes.LPCWSTR)
    kernel32.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int,
                                                 wintypes.LPVOID, wintypes.DWORD)
    kernel32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)

    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        raise OSError(ctypes.get_last_error(), "CreateJobObject failed")
    info = Extended()
    info.BasicLimitInformation.LimitFlags = 0x2000     # KILL_ON_JOB_CLOSE
    if not kernel32.SetInformationJobObject(job, 9, ctypes.byref(info),    # 9 = extended
                                            ctypes.sizeof(info)):
        raise OSError(ctypes.get_last_error(), "SetInformationJobObject failed")
    return kernel32, job


def stop_tree(process: subprocess.Popen) -> None:
    """Stop a tool AND every process it started.

    `yt-dlp.exe` is a launcher that starts the real yt-dlp as a second
    process. `terminate()` stopped the launcher only: seen 2026-09-26, a job
    stopped after 10 s kept downloading in the background and delivered the
    whole 164,088,517-byte file. `taskkill /T` follows the family while the
    launcher is still alive to name it -- so it runs first.
    """
    try:
        subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                       capture_output=True, timeout=15,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:
        pass                    # the check below still stops what we hold
    if process.poll() is None:
        process.kill()


# ---- What a forced stop of yt-dlp leaves on the disk ----
# yt-dlp.exe is one file: its launcher unpacks it into a new `_MEI…` folder
# at each start (29 MB), and deletes it when the real yt-dlp ends. A Stop, or
# the job above, ends the launcher too: the folder stayed for good (606 of
# them, 15 GB, on one PC, 2026-12-29). So it unpacks into a folder of ours,
# and what nobody uses any more is removed at the next start.
LEFTOVER_AGE = 3600     # seconds: far longer than unpacking (1 to 2 s)


def _ytdlp_temp() -> Path:
    """In Windows' temporary folder, never beside the app: from a USB key,
    each start would write 29 MB to the key."""
    return Path(tempfile.gettempdir()) / "Teleloadzai-yt-dlp"


def ytdlp_environment(env: dict | None = None) -> dict:
    """``env`` (ours by default) for a yt-dlp that unpacks in our folder."""
    env = dict(os.environ if env is None else env)
    try:
        folder = _ytdlp_temp()
        folder.mkdir(exist_ok=True)
    except OSError:
        # yt-dlp does not start at all when this folder is missing (seen
        # 2026-12-29): the usual one is kept, as before.
        return env
    env["TEMP"] = env["TMP"] = str(folder)
    return env


def clear_ytdlp_leftovers() -> int:
    """Remove the unpacked folders no yt-dlp uses. How many could not be.

    Two guards, each seen 2026-12-29. Windows refuses to rename the folder of
    a RUNNING yt-dlp (its files are loaded): 2,931 tries, 2,931 refused. It
    does not refuse for one still UNPACKING (12 starts of 12 broken), so a
    folder changed less than an hour ago is left alone. Deleting without the
    rename took 98 of the 142 files of a running one.
    """
    try:
        folder = _ytdlp_temp()
        found = list(os.scandir(folder)) if folder.is_dir() else []
    except OSError:
        return 0
    unused = []
    for entry in found:
        path = Path(entry.path)
        try:
            if entry.name.startswith("_MEI"):
                dates = path.stat()
                born = getattr(dates, "st_birthtime", dates.st_ctime)
                if time.time() - max(born, dates.st_mtime) < LEFTOVER_AGE:
                    continue
                path = path.rename(path.with_name(f"old-{entry.name}"))
            elif not entry.name.startswith("old-_MEI"):     # half removed last time
                continue
        except OSError:
            continue            # in use, or already gone
        shutil.rmtree(path, ignore_errors=True)
        unused.append(path)
    unused = [path for path in unused if _still_there(path)]
    if unused:
        # The daily check and the app may clean together: the other one is
        # perhaps in the middle of this folder. Asked again before it is said.
        time.sleep(5)
        for path in unused:
            shutil.rmtree(path, ignore_errors=True)
    return sum(map(_still_there, unused))


def _still_there(path: Path) -> bool:
    try:
        path.stat()
    except FileNotFoundError:
        return False
    except OSError:
        pass                # refused to us: it is there
    return True


def bind(process: subprocess.Popen) -> bool:
    """Put one tool process in the job. False when Windows refused: the tool
    still runs, and the usual cleanup on close still stops it."""
    global _job
    if sys.platform != "win32":
        return False
    try:
        with _lock:
            if _job is None:
                _job = _make_job()
            kernel32, job = _job
        return bool(kernel32.AssignProcessToJobObject(job, int(process._handle)))
    except Exception:
        return False
