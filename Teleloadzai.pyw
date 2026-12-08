"""Double-click this file to start Teleloadzai, with no black window.

A ".pyw" file opens with pythonw, the Python that opens no console (the
user, 2026-12-08: "when a user uses it there is no such window").
Temporary launcher: at step 6 this becomes a real Teleloadzai.exe.
Teleloadzai.bat stays for development: it shows the app's own lines.

With no console, a crash at start would be seen by nobody: it is said in a
Windows message box, and its details (washed of secrets) go to
data/start-error.log.
"""
import os
import sys
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
os.chdir(HERE)
sys.path.insert(0, str(HERE))

try:
    from teleloadzai.__main__ import main
    code = main()
except SystemExit as stop:
    code = stop.code
except BaseException:
    details = traceback.format_exc()
    try:
        from teleloadzai import cookies
        details = cookies.redact(details)
    except Exception:
        # The washer itself may be what broke: a simpler one here, never the
        # words unwashed in a file (hard rule 1; seen in a test, 2026-12-08).
        import re
        details = re.sub(r"(?i)\b((?:set-)?cookie|session\w*|sessdata|\w*token\w*|\w*sid\w*|pass\w*|auth\w*)"
                         r"(\s*[=:]\s*)[^\s;,&\"']+", r"\1\2[hidden]", details)
        details = re.sub(r"[A-Za-z0-9_\-+/=%]{24,}", "[hidden]", details)
    log = HERE / "data" / "start-error.log"
    try:
        log.parent.mkdir(exist_ok=True)
        log.write_text(details, encoding="utf-8")
    except OSError:
        log = None
    import ctypes
    last = details.strip().splitlines()[-1] if details.strip() else "an unknown error"
    ctypes.windll.user32.MessageBoxW(
        None, f"Teleloadzai could not start.\n\n{last}"
        + (f"\n\nThe details are in {log}." if log else ""),
        "Teleloadzai", 0x10)    # the red "x" icon
    code = 1
sys.exit(code)
