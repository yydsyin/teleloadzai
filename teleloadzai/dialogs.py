"""Native Windows dialogs.

A web page cannot ask for a real folder path -- the browser only gives file
names, never a full path. So the backend opens the standard Windows dialogs
itself and keeps the path they return.

Windows only, which matches v1 (CLAUDE.md, decision 2).
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Callable

from . import formats
from .texts import N, tr

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# Characters Windows refuses in a file name. A video title often has some.
_ILLEGAL = re.compile(r'[<>:"/\\|?*\x00-\x1f]')

# A hidden top-most form is used as the parent, otherwise the dialog can
# open behind the browser window and look like nothing happened.
# Windows' modern folder window (IFileOpenDialog with FOS_PICKFOLDERS): a
# path box, "Select Folder", resizable. The old FolderBrowserDialog tree was
# 705x710 and the user had to drag it to reach OK (2026-11-01). PowerShell has
# no command for it, so its interface is declared in C#. Probed 2026-11-01 on
# this PC, the way the app runs it: it opens in 0.7-1.1 s, holds Windows'
# DirectUIHWND (the old one only a SysTreeView32), 731x480; "Select Folder"
# answered the start folder, closing it answered nothing (docs/BELIEFS.md).
# The start folder arrives as $env:TLZ_START (see _run_dialog): never .format()
# this one -- its C# braces stay as they are.
_PICK_FOLDER = """
Add-Type -AssemblyName System.Windows.Forms
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;

[ComImport, Guid("43826D1E-E718-42EE-BC55-A1E261C37BFE"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IShellItem {
    void BindToHandler(); void GetParent();
    void GetDisplayName(uint sigdn, [MarshalAs(UnmanagedType.LPWStr)] out string name);
    void GetAttributes(); void Compare();
}

[ComImport, Guid("42F85136-DB7E-439C-85F1-E4075D135FC8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IFileOpenDialog {
    [PreserveSig] int Show(IntPtr parent);
    void SetFileTypes(); void SetFileTypeIndex(); void GetFileTypeIndex(); void Advise(); void Unadvise();
    void SetOptions(uint fos); void GetOptions(out uint fos);
    void SetDefaultFolder(IShellItem item); void SetFolder(IShellItem item);
    void GetFolder(); void GetCurrentSelection();
    void SetFileName([MarshalAs(UnmanagedType.LPWStr)] string name); void GetFileName();
    void SetTitle([MarshalAs(UnmanagedType.LPWStr)] string title);
    void SetOkButtonLabel([MarshalAs(UnmanagedType.LPWStr)] string text);
    void SetFileNameLabel(); void GetResult(out IShellItem item);
}

[ComImport, Guid("DC1C5A9C-E88A-4DDE-A5A1-60F82A20AEF7")]
public class FileOpenDialogCoClass {}

public static class ModernFolder {
    [DllImport("shell32.dll", CharSet = CharSet.Unicode, PreserveSig = false)]
    static extern void SHCreateItemFromParsingName(string path, IntPtr bc,
        [MarshalAs(UnmanagedType.LPStruct)] Guid riid, out IShellItem item);

    // FOS_PICKFOLDERS 0x20 | FOS_FORCEFILESYSTEM 0x40 | FOS_PATHMUSTEXIST 0x800
    public static string Pick(IntPtr parent, string title, string start) {
        var dialog = (IFileOpenDialog)new FileOpenDialogCoClass();
        dialog.SetOptions(0x20 | 0x40 | 0x800);
        dialog.SetTitle(title);
        try {
            IShellItem folder;
            SHCreateItemFromParsingName(start, IntPtr.Zero, typeof(IShellItem).GUID, out folder);
            dialog.SetFolder(folder);
        } catch { }             // a start folder gone since: Windows opens its own default
        int shown = dialog.Show(parent);
        // Cancel or closed is ERROR_CANCELLED; any other failure is said,
        // never taken for a Cancel (hunt of 2026-11-08).
        if (shown == unchecked((int)0x800704C7)) return null;
        if (shown != 0) Marshal.ThrowExceptionForHR(shown);
        IShellItem result;
        dialog.GetResult(out result);
        string path;
        result.GetDisplayName(0x80058000, out path);        // SIGDN_FILESYSPATH
        return path;
    }
}
'@
$parent = New-Object System.Windows.Forms.Form
$parent.TopMost = $true
$chosen = [ModernFolder]::Pick($parent.Handle, $env:TLZ_TITLE, $env:TLZ_START)
if ($chosen) { Write-Output $chosen }
$parent.Dispose()
"""

# OverwritePrompt is what makes Windows ask "this file exists, replace it?".
_SAVE_FILE = """
Add-Type -AssemblyName System.Windows.Forms
$dialog = New-Object System.Windows.Forms.SaveFileDialog
$dialog.InitialDirectory = $env:TLZ_START
$dialog.FileName = $env:TLZ_NAME
$dialog.Filter = $env:TLZ_FILTER
$dialog.OverwritePrompt = $true
$dialog.AddExtension = $true
$parent = New-Object System.Windows.Forms.Form
$parent.TopMost = $true
if ($dialog.ShowDialog($parent) -eq 'OK') {{ Write-Output $dialog.FileName }}
$parent.Dispose()
"""

# Same idea as _SAVE_FILE, the other way round: the user points at a file that
# already exists. CheckFileExists stops him returning a name he typed himself.
_OPEN_FILE = """
Add-Type -AssemblyName System.Windows.Forms
$dialog = New-Object System.Windows.Forms.OpenFileDialog
$dialog.InitialDirectory = $env:TLZ_START
$dialog.Filter = $env:TLZ_FILTER
$dialog.CheckFileExists = $true
$dialog.Multiselect = $false
$dialog.Title = $env:TLZ_TITLE
$parent = New-Object System.Windows.Forms.Form
$parent.TopMost = $true
if ($dialog.ShowDialog($parent) -eq 'OK') {{ Write-Output $dialog.FileName }}
$parent.Dispose()
"""

_FILTERS = {
    # A cookie export is almost always literally named cookies.txt.
    "cookies": (N("Cookie file"), "*.txt"),
    # An MP3's cover (2026-12-20), as runners.PICTURES reads them.
    "picture": (N("Picture"), "*.jpg;*.jpeg;*.png;*.webp;*.bmp"),
    # The Console page's "Save as file" (2026-10-25).
    "txt": (N("Text file"), "*.txt"),
}


def _filter(kind: str, default: str) -> str:
    """Windows' list of file types, in the chosen language. A "|" ends a
    field in it, so none may come from a translation."""
    words = lambda text: text.replace("|", " ")
    if kind not in _FILTERS:
        kind = kind if kind in formats.NAMES else default
        said = tr("{format} audio", format=formats.NAMES[kind]) if kind in formats.SOUND \
            else tr("{format} video", format=formats.NAMES[kind])
        pattern = f"*.{kind}"
    else:
        name, pattern = _FILTERS[kind]
        said = tr(name)
    return f"{words(said)} ({pattern})|{pattern}|{words(tr('All files'))} (*.*)|*.*"


# A title that already ends like a file: "UHDTV TEST 8K VIDEO.mp4" is a real
# YouTube title, and the file came out "….mp4.mp4" -- ".mp3.mp3" too, and
# the mixed ".mp4.mp3" (seen 2026-09-26, through the app's own download and
# "Save as" code). That ending goes before the real one is added. The same
# pattern is handed to yt-dlp (`--replace-in-metadata`), which names the
# file itself when there is no "Save as".
MEDIA_ENDING = r"(?i)\.(?:mp4|m4v|mkv|webm|mov|avi|flv|ts|mp3|m4a|aac|wav|flac|ogg|opus)\s*$"


def without_media_ending(title: str) -> str:
    """'song.mp3' -> 'song'. A title with no such ending is left alone."""
    return re.sub(MEDIA_ENDING, "", title or "")


def safe_filename(name: str, fallback: str = "download", most: int = 150) -> str:
    """Turn a video title into something Windows accepts as a file name."""
    clean = _ILLEGAL.sub("_", name or "").strip().rstrip(".")
    clean = re.sub(r"\s+", " ", clean)
    return clean[:most] or fallback


# The name of a file whose title nobody could read (asked by the user
# 2026-09-26). Before, the same case gave "download", "video", "stream" or a
# post number, depending on the road, and the job row showed the raw link.
UNKNOWN = "unknown"


# Windows refuses a path over 260 characters (259 and the closing zero)
# unless long paths are switched on -- off on the user's PC (LongPathsEnabled
# = 0, read 2026-10-24). A TikTok caption of 120 characters in a deep folder
# gave a 278-character path, and the row showed a raw "[Errno 2] No such file
# or directory". Counted in UTF-16 units, Windows' own unit: an emoji is two.
PATH_LIMIT = 259
# Kept free after a name for what the programs add to it. The longest seen
# (2026-10-24): our ".teleloadzai-webm.mp4.cover" (28 at most), N_m3u8DL-RE's
# "<name>\meta_selected.json" (19), yt-dlp's ".tlz<hex>" tag (10) and
# ".part" pieces, a "name (12)" number (5).
NAME_ENDING = 40
# A folder that leaves less than this for a name is refused, in words.
MIN_NAME = 20
TOO_LONG = N("This folder's path is too long for Windows to save a file in it. "
             "Choose a folder with a shorter path in Settings.")
NAME_TOO_LONG = N("The name chosen in “Save as” is too long for Windows. "
                  "Choose a shorter name or folder.")


class PathTooLong(ValueError):
    """The folder (or the name chosen in "Save as") leaves no room."""


def units(text: str) -> int:
    """Length as Windows counts it (UTF-16 units)."""
    return len(text.encode("utf-16-le")) // 2


def name_room(folder: Path, ending: int = NAME_ENDING) -> int:
    """How long a name may be in `folder`, in UTF-16 units. Raises
    PathTooLong when it is less than MIN_NAME."""
    room = PATH_LIMIT - units(str(folder)) - 1 - ending
    if room < MIN_NAME:
        raise PathTooLong(tr(TOO_LONG))
    return room


def fit_name(folder: Path, base: str, ending: int = NAME_ENDING) -> str:
    """`base`, cut so that the full path stays under Windows' limit."""
    room = name_room(folder, ending)
    while units(base) > room:
        base = base[:-1]
    return base.rstrip(" .") or UNKNOWN


def numbered(base: str, number: int) -> str:
    """`base`, `base (2)`, `base (3)`…"""
    return base if number < 2 else f"{base} ({number})"


def copy_number(paths: Callable[[int], list[Path]], owner: Callable[[Path], str], first: int = 1) -> int:
    """Which number a download's name takes (the user, 2026-12-22: "yes" to
    "name (2)"): two different videos of one title both stay. ``owner`` says
    whose a file is: "other" (another link's) -> the next number; "mine" (this
    link's) or "" (nobody knows) -> the name itself, so the same video asked
    twice is still "already there" (decision 24). Past the first name, a file
    nobody knows is stepped over: the new video is never lost for it."""
    number = max(1, first)
    while True:
        mine = [(path, owner(path)) for path in paths(number)]
        if all(whose != "other" and (number == 1 or whose == "mine" or not path.exists()) for path, whose in mine):
            return number
        number += 1


def free_name(folder: Path, base: str, extension: str,
              taken: set[str] = frozenset(), disk: bool = True) -> str:
    """`base`, or `base (2)`, `base (3)`... -- the first one not in `folder`,
    nor in `taken` (files that downloads in the list will write, as
    `os.path.normcase` full paths). `disk=False` looks at `taken` only.

    Two different videos without a title must not share "unknown.mp4": the
    second would be refused as "already there" (decision 24), or replace the
    first. Windows names its copies the same way.
    """
    def used(name: str) -> bool:
        path = folder / f"{name}.{extension}"
        return (disk and path.exists()) or os.path.normcase(os.path.abspath(path)) in taken

    candidate, number = base, 2
    while used(candidate):
        candidate, number = f"{base} ({number})", number + 1
    return candidate


# PowerShell prints in the old Windows code page unless it is told otherwise,
# which destroys every non-Latin character of a path (Chinese, Japanese...).
# And any error stops the script: PowerShell otherwise goes on to the next
# line, ends with code 0 and prints nothing -- a window that failed to open
# was read as Cancel (silent-failure hunt, 2026-10-18: exit 0 without this
# line, exit 1 with it, on the same failing script).
_FORCE_UTF8 = ("$ErrorActionPreference = 'Stop'\n"
               "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8\n"
               # Sharp at the screen's scaling: PowerShell told Windows nothing,
               # so at 175% the window was drawn at 100% and stretched -- blurry
               # (the user, 2026-12-08; awareness 0 -> 2 seen, 0.24 s). Where it
               # cannot be set (older Windows), the window still opens.
               "try { Add-Type -Name Dpi -Namespace Tlz -MemberDefinition "
               "'[DllImport(\"user32.dll\")] public static extern bool SetProcessDpiAwarenessContext(IntPtr value);'; "
               "[void][Tlz.Dpi]::SetProcessDpiAwarenessContext([IntPtr]-4) } catch { }\n")


class DialogError(RuntimeError):
    """The window could not be opened at all.

    This exists to keep two very different things apart. The user pressing
    Cancel is an answer -- we return None and nothing is wrong. PowerShell
    missing, refusing to start, or timing out is a failure, and until
    2026-09-22 it returned None too: the app behaved exactly as if the user
    had cancelled, and never said a word. That is the case decision 34 names.
    """


def _run_dialog(script: str, values: dict[str, str]) -> str | None:
    """The chosen path, or None when the user cancelled.

    `values` reach the script as environment variables ($env:TLZ_<KEY>),
    never inside its text: a title is a website's words, and PowerShell also
    ends a quoted string at ’ ‘ ‚ ‛ -- a title with them broke the window, or
    ran as a command (silent-failure hunt, 2026-11-22; seen with PowerShell's
    own parser). An environment variable is data, never code.

    Raises ``DialogError`` when the window itself failed.
    """
    if sys.platform != "win32":
        raise DialogError(tr("This window only exists on Windows."))
    environment = {**os.environ, **{f"TLZ_{key}": str(value) for key, value in values.items()}}
    try:
        finished = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-STA", "-Command", _FORCE_UTF8 + script],
            env=environment,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=300,            # the user may think for a while
            creationflags=_NO_WINDOW,
        )
    except subprocess.TimeoutExpired as problem:
        raise DialogError(tr(
            "The file window stayed open for five minutes with no answer, "
            "so it was closed. Try again."
        )) from problem
    except FileNotFoundError as problem:
        raise DialogError(tr(
            "Windows PowerShell could not be started, so the file window "
            "cannot open. Type the path by hand instead."
        )) from problem
    except Exception as problem:
        raise DialogError(tr("The file window could not open: {why}", why=problem)) from problem

    chosen = (finished.stdout or "").strip()
    if chosen:
        return chosen
    if finished.returncode != 0:
        # PowerShell ran and failed -- that is not a cancel.
        # The first line says what failed; the ones after it say where
        # ("At line:3 char:1", "+ FullyQualifiedErrorId : TypeNotFound").
        detail = [line.strip() for line in (finished.stderr or "").splitlines()
                  if line.strip() and not line.strip().startswith(("At line", "+"))]
        raise DialogError(tr(
            "The file window could not open: {why}",
            why=detail[0][:160] if detail else tr("PowerShell stopped with code {code}",
                                                  code=finished.returncode)))
    return None                      # the user pressed Cancel


def pick_folder(start: Path) -> Path | None:
    """Open the Windows folder dialog. Returns None if the user cancels."""
    chosen = _run_dialog(_PICK_FOLDER, {"START": start, "TITLE": tr("Choose the download folder")})
    return Path(chosen) if chosen else None


def save_file(suggested_name: str, mode: str, start: Path,
              taken: set[str] = frozenset()) -> Path | None:
    """Open the Windows "Save as" dialog. Returns None if the user cancels.

    Windows asks about replacing an existing file by itself, so when a path
    comes back the user has already agreed to overwrite it. It cannot ask
    about a file that a download in the list has not written yet (`taken`):
    that name is never suggested.
    """
    extension = mode if mode == "txt" or mode in formats.NAMES else "mp4"
    base = safe_filename(without_media_ending(suggested_name), fallback="")
    if base:
        # The name offered must be one we accept: in a deep folder, a long
        # title was offered whole, then refused "too long" (2026-12-23).
        try:
            base = fit_name(start, base)
        except PathTooLong:
            pass                        # another folder may be chosen in the window
    name = (free_name(start, base, extension, taken, disk=False) if base
            else free_name(start, UNKNOWN, extension, taken)) + f".{extension}"
    chosen = _run_dialog(_SAVE_FILE.format(), {
        "START": start, "NAME": name, "FILTER": _filter(mode, "mp4")})
    return _with_ending(Path(chosen), extension, taken) if chosen else None


def _with_ending(chosen: Path, extension: str, taken: set[str] = frozenset()) -> Path:
    """The chosen name with the format's own ending. "Take 2.5" came back as
    typed, ".5" was taken for an ending and cut, and "Take 2.mp4" was written
    -- over a file Windows had not asked about, with --force-overwrites
    (round 22 of the hunt, decision 24). Now "Take 2.5.mp4"; and since
    Windows asked about "Take 2.5", not this name, a file already there under
    it is never replaced: the next free name ("Take 2.5 (2).mp4")."""
    if chosen.suffix.lower() == f".{extension}":
        return chosen
    fixed = chosen.with_name(f"{chosen.name}.{extension}")
    # `taken` holds Windows' normalised spelling (lower case), as free_name
    # compares: the raw path never matched it (round 23 of the hunt).
    if fixed.exists() or os.path.normcase(os.path.abspath(fixed)) in taken:
        fixed = chosen.with_name(free_name(chosen.parent, chosen.name, extension, taken)
                                 + f".{extension}")
    return fixed


def open_file(title: str, start: Path, kind: str = "cookies") -> Path | None:
    """Open the Windows "Open file" dialog. None means the user cancelled.

    Raises ``DialogError`` if the window itself could not open.
    """
    chosen = _run_dialog(_OPEN_FILE.format(), {
        "START": start, "FILTER": _filter(kind, "cookies"), "TITLE": title})
    return Path(chosen) if chosen else None
