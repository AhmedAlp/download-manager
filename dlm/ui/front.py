"""Bring a window in front of everything, even when another app (the browser) has focus.

Windows blocks background apps from stealing focus, which is why a plain ``activateWindow()``
only makes the taskbar button flash. The usual workaround, used by download managers too:
make the window topmost for a moment and attach to the foreground thread's input queue.
"""
from __future__ import annotations

import sys

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QWidget


def bring_to_front(w: QWidget) -> None:
    w.show()
    w.raise_()
    w.activateWindow()
    if sys.platform != "win32":
        return
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        hwnd = wintypes.HWND(int(w.winId()))
        HWND_TOPMOST, HWND_NOTOPMOST = wintypes.HWND(-1), wintypes.HWND(-2)
        SWP_NOMOVE, SWP_NOSIZE, SWP_SHOWWINDOW = 0x0002, 0x0001, 0x0040
        SW_RESTORE = 9

        fg = user32.GetForegroundWindow()
        fg_thread = user32.GetWindowThreadProcessId(fg, None)
        me = kernel32.GetCurrentThreadId()
        attached = False
        if fg_thread and fg_thread != me:
            attached = bool(user32.AttachThreadInput(fg_thread, me, True))
        try:
            if user32.IsIconic(hwnd):
                user32.ShowWindow(hwnd, SW_RESTORE)
            user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW)
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
            user32.SetActiveWindow(hwnd)
        finally:
            if attached:
                user32.AttachThreadInput(fg_thread, me, False)
        # Stay on top briefly, then behave like a normal window again.
        QTimer.singleShot(1500, lambda: user32.SetWindowPos(
            hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE))
    except Exception:  # noqa: BLE001 - never let this break adding a download
        pass
