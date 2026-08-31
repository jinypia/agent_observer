"""Find a place to dock the mini strip inside the Windows taskbar.

Windows offers no supported way to put custom UI *inside* the taskbar --
deskbands were removed after Windows 10 -- so the strip is an always-on-top
frameless window positioned over the taskbar band instead. Visually it reads as
part of it.

Where exactly: vertically centred in the taskbar, ending just before the
notification area, i.e. immediately left of the tray icons and clock. On
Windows 11 the icons and clock are drawn by XAML inside a single
``TrayNotifyWnd`` block (the legacy ``TrayClockWClass`` / ``SysPager`` children
are gone or zero-sized), so there is no gap *between* them to sit in -- left of
the whole cluster is as close as the OS allows.

All Win32 rects are in physical pixels while Qt positions windows in logical
pixels, so everything is divided by the screen's device pixel ratio.

Every lookup here crosses into explorer.exe, so handles are cached and each
call goes through the shell guard.
"""
from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes
from typing import Optional

from PySide6.QtCore import QPoint, QRect, QSize

from .shellguard import guard

GAP_PX = 8              # logical px between the strip and the tray cluster
MIN_TASKBAR_PX = 24     # ignore an auto-hidden / collapsed taskbar

_available = sys.platform.startswith("win")

if _available:
    _u = ctypes.windll.user32
    _u.FindWindowW.restype = wintypes.HWND
    _u.FindWindowExW.restype = wintypes.HWND
    _u.GetWindowRect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
    _u.IsWindow.argtypes = (wintypes.HWND,)
else:                                                    # pragma: no cover
    _u = None

# These windows belong to explorer.exe. Cache the handles and only re-find them
# once they stop being valid (an Explorer restart invalidates them).
_cached: dict[str, object] = {"bar": None, "cluster": None}


def available() -> bool:
    return _available


def _rect(hwnd) -> Optional[QRect]:
    if not hwnd:
        return None
    r = wintypes.RECT()
    if not guard.call("GetWindowRect", _u.GetWindowRect, hwnd, ctypes.byref(r)):
        return None
    return QRect(r.left, r.top, r.right - r.left, r.bottom - r.top)


def _taskbar_hwnd():
    hwnd = _cached["bar"]
    if hwnd and _u.IsWindow(hwnd):
        return hwnd
    hwnd = guard.call("FindWindow Shell_TrayWnd", _u.FindWindowW, "Shell_TrayWnd", None)
    _cached["bar"] = hwnd
    _cached["cluster"] = None        # the child handle belongs to this parent
    return hwnd


def _cluster_hwnd():
    hwnd = _cached["cluster"]
    if hwnd and _u.IsWindow(hwnd):
        return hwnd
    bar = _taskbar_hwnd()
    if not bar:
        return None
    hwnd = guard.call("FindWindowEx TrayNotifyWnd", _u.FindWindowExW,
                      bar, None, "TrayNotifyWnd", None)
    _cached["cluster"] = hwnd
    return hwnd


def taskbar_rect() -> Optional[QRect]:
    """Physical-pixel rect of the primary taskbar."""
    if not _available:
        return None
    return _rect(_taskbar_hwnd())


def tray_cluster_rect() -> Optional[QRect]:
    """Physical-pixel rect of the notification area (icons + clock)."""
    if not _available:
        return None
    return _rect(_cluster_hwnd())


def dock_position(size: QSize, screen) -> Optional[QPoint]:
    """Top-left (logical px) for a strip of ``size`` docked in the taskbar.

    Returns None when there is no usable slot right now -- a vertical taskbar,
    an auto-hidden one, or simply not enough room -- so the caller can keep the
    intent and retry rather than treating it as permanent.
    """
    if not _available:
        return None
    bar = taskbar_rect()
    if bar is None or screen is None:
        return None

    dpr = screen.devicePixelRatio() or 1.0
    logical = QRect(round(bar.left() / dpr), round(bar.top() / dpr),
                    round(bar.width() / dpr), round(bar.height() / dpr))

    # Only a horizontal taskbar has room for a wide strip.
    if logical.height() < MIN_TASKBAR_PX or logical.width() < logical.height() * 3:
        return None

    # Use the part of the bar actually on screen: an auto-hidden taskbar leaves
    # a sliver behind, and following it off screen would hide the strip too.
    band = logical.intersected(screen.geometry())
    if band.height() < size.height():
        return None
    if band.width() < size.width() + GAP_PX * 2:
        return None

    cluster = tray_cluster_rect()
    right_edge = (cluster.left() / dpr if cluster is not None else band.right() + 1)
    x = right_edge - GAP_PX - size.width()
    y = band.top() + (band.height() - size.height()) / 2.0

    # Refuse to run off the left end of the taskbar (very small screens).
    if x < band.left() + GAP_PX:
        return None
    return QPoint(int(round(x)), int(round(y)))
