"""Pressing X while downloads run (the user, 2026-12-22).

Windows' own warning box with our three buttons -- Hide, Stop and close,
Cancel -- and the signal by which a second start of Teleloadzai brings the
first one's window back. The icon near the clock is `notify.stay`.
"""

from __future__ import annotations

import ctypes
import sys
import threading
from ctypes import wintypes as w
from typing import Callable

from .config import APP_NAME

HIDE, STOP, CANCEL = 101, 102, 2        # 2: Windows' own number for Esc and the box's X


class _Button(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("id", ctypes.c_int), ("text", w.LPCWSTR)]


_CALLBACK = ctypes.WINFUNCTYPE(ctypes.c_long, w.HWND, w.UINT, w.WPARAM, w.LPARAM, ctypes.c_ssize_t)


class _Config(ctypes.Structure):
    _pack_ = 1
    _fields_ = [
        ("cbSize", w.UINT), ("hwndParent", w.HWND), ("hInstance", w.HINSTANCE), ("dwFlags", ctypes.c_int),
        ("dwCommonButtons", ctypes.c_int), ("pszWindowTitle", w.LPCWSTR), ("pszMainIcon", ctypes.c_void_p),
        ("pszMainInstruction", w.LPCWSTR), ("pszContent", w.LPCWSTR), ("cButtons", w.UINT),
        ("pButtons", ctypes.POINTER(_Button)), ("nDefaultButton", ctypes.c_int), ("cRadioButtons", w.UINT),
        ("pRadioButtons", ctypes.c_void_p), ("nDefaultRadioButton", ctypes.c_int),
        ("pszVerificationText", w.LPCWSTR), ("pszExpandedInformation", w.LPCWSTR),
        ("pszExpandedControlText", w.LPCWSTR), ("pszCollapsedControlText", w.LPCWSTR),
        ("pszFooterIcon", ctypes.c_void_p), ("pszFooter", w.LPCWSTR), ("pfCallback", _CALLBACK),
        ("lpCallbackData", ctypes.c_ssize_t), ("cxWidth", w.UINT)]


def _task_dialog(title: str, text: str, buttons: list[tuple[int, str]], owner: int | None) -> int:
    """Windows' TaskDialogIndirect; raises when this Windows does not give it."""
    user32 = ctypes.windll.user32
    ask = ctypes.WinDLL("comctl32.dll").TaskDialogIndirect      # AttributeError: an old comctl32

    def on_event(hwnd, message, _wparam, _lparam, _data):
        if message == 0 and not owner:      # TDN_CREATED, asked from the icon near the clock
            user32.SetWindowPos(ctypes.c_void_p(hwnd), ctypes.c_void_p(-1), 0, 0, 0, 0, 0x3)    # on top
            user32.SetForegroundWindow(ctypes.c_void_p(hwnd))
        return 0

    called = _CALLBACK(on_event)
    made = (_Button * len(buttons))(*[_Button(i, words) for i, words in buttons])
    config = _Config(
        cbSize=ctypes.sizeof(_Config), hwndParent=owner,
        # Esc = Cancel · in the middle of its window · as wide as its text
        dwFlags=0x8 | 0x1000 | 0x01000000,
        pszWindowTitle=APP_NAME, pszMainIcon=0xFFFF,            # the yellow warning sign
        pszMainInstruction=title, pszContent=text, cButtons=len(buttons), pButtons=made,
        nDefaultButton=buttons[0][0], pfCallback=called)
    # Drawn at the screen's real size: without it, a program that did not ask
    # for it gets a small box stretched and blurred (seen at 175 %, 2026-12-22).
    sharp = getattr(user32, "SetThreadDpiAwarenessContext", None)
    before = None
    if sharp:
        sharp.restype, sharp.argtypes = ctypes.c_void_p, [ctypes.c_void_p]
        before = sharp(ctypes.c_void_p(-4))
    try:
        pressed = ctypes.c_int(0)
        result = ask(ctypes.byref(config), ctypes.byref(pressed), None, None)
    finally:
        if before:
            sharp(before)
    if result != 0:
        raise OSError(f"TaskDialogIndirect: {result & 0xFFFFFFFF:#x}")
    return pressed.value


def ask(title: str, text: str, buttons: list[tuple[int, str]], owner: int | None = None) -> int:
    """The number of the button pressed. Without Windows' newer box: the old
    one, whose Yes / No / Cancel stand for our three, each said."""
    try:
        return _task_dialog(title, text, buttons, owner)
    except (AttributeError, OSError, ctypes.ArgumentError) as problem:
        print(f"The closing box: {problem}")
    names = dict(buttons)
    # MB_YESNOCANCEL | MB_ICONWARNING | MB_SETFOREGROUND | MB_TOPMOST
    pressed = ctypes.windll.user32.MessageBoxW(
        None, f"{title}\n\n{text}\n\n[Yes] {names[HIDE]}\n[No] {names[STOP]}", APP_NAME,
        0x3 | 0x30 | 0x10000 | 0x40000)
    return {6: HIDE, 7: STOP}.get(pressed, CANCEL)


# --- One Teleloadzai at a time: the second start shows the first ------------
# Two Windows events named by the port, so a test copy never wakes the real
# app: "show" is asked by the second, "shown" answered by the first.

def _names(port: int) -> tuple[str, str]:
    return f"Teleloadzai-show-{port}", f"Teleloadzai-shown-{port}"


def _kernel():
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateEventW.restype = kernel.OpenEventW.restype = w.HANDLE
    kernel.CreateEventW.argtypes = [ctypes.c_void_p, w.BOOL, w.BOOL, w.LPCWSTR]
    kernel.OpenEventW.argtypes = [w.DWORD, w.BOOL, w.LPCWSTR]
    kernel.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
    for name in ("SetEvent", "CloseHandle"):
        getattr(kernel, name).argtypes = [w.HANDLE]
    return kernel


def listen(port: int, show: Callable[[], object]) -> None:
    """The first copy: bring the window back whenever another start asks."""
    if sys.platform != "win32":
        return
    kernel = _kernel()
    asked, done = (kernel.CreateEventW(None, False, False, name) for name in _names(port))
    if not asked or not done:
        return                  # a second start then says "already open", as before

    def wait() -> None:
        while kernel.WaitForSingleObject(asked, 0xFFFFFFFF) == 0:
            try:
                # False: this copy is closing. No answer then: the second
                # start waits for its end, and opens by itself.
                if show() is not False:
                    kernel.SetEvent(done)
            except Exception as problem:
                # No answer: the second start says it, in its own box.
                print(f"Could not show the window: {problem}")
    threading.Thread(target=wait, daemon=True, name="show-me").start()


def show_the_other(port: int) -> bool | None:
    """The second copy: did the one already open come to the front? None: it
    is one with a window, and gives no answer (it may be closing)."""
    if sys.platform != "win32":
        return False
    kernel = _kernel()
    asked, done = (kernel.OpenEventW(0x100002, False, name) for name in _names(port))   # SYNCHRONIZE | MODIFY
    try:
        if not asked or not done:
            return False
        # The user just started US, so Windows lets us give the front away.
        ctypes.windll.user32.AllowSetForegroundWindow(0xFFFFFFFF)
        kernel.WaitForSingleObject(done, 0)             # an answer left from before
        kernel.SetEvent(asked)
        return True if kernel.WaitForSingleObject(done, 3000) == 0 else None
    finally:
        for handle in (asked, done):
            if handle:
                kernel.CloseHandle(handle)
