"""How much of a window is actually visible on screen.

Windows exposes no "what fraction of my window can the user see" API, so this
samples it: lay a grid over the window rect and ask ``WindowFromPoint`` who owns
each point. Points that come back as our own window are visible; points owned by
something else are covered, and points on no monitor at all are off screen.

Sampling rather than rectangle subtraction is deliberate. Subtracting the rects
of every window above ours in Z-order sounds exact and is not: it has to special
-case layered and transparent windows, cloaked windows on other virtual desktops,
per-window regions and rounded corners, and it silently over-reports coverage for
each one it gets wrong. ``WindowFromPoint`` already accounts for all of that,
because it answers the same question the mouse does.

Measured cost is ~2 ms for the 8x6 grid below (~40 us per probe). That is far
too much to do per poll, so the caller runs it on a slow timer and only while the
window is visible and unfocused -- which is the only situation where the answer
could change anything.
"""
from __future__ import annotations

import sys
from typing import Optional

_available = sys.platform.startswith("win")

if _available:
    import ctypes
    from ctypes import wintypes

    _u = ctypes.windll.user32
    _u.WindowFromPoint.restype = wintypes.HWND
    _u.WindowFromPoint.argtypes = (wintypes.POINT,)
    _u.GetAncestor.restype = wintypes.HWND
    _u.GetAncestor.argtypes = (wintypes.HWND, ctypes.c_uint)
    _u.GetWindowRect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
    _u.IsIconic.argtypes = (wintypes.HWND,)
    _u.IsWindowVisible.argtypes = (wintypes.HWND,)
else:                                                    # pragma: no cover
    _u = None

_GA_ROOT = 2

# Grid density. 8x6 = 48 probes gives ~2% granularity, which is ample for a
# threshold around 20%, and halves the cost of the 12x8 grid first tried.
GRID_X = 8
GRID_Y = 6

# Keep probes off the very edge -- a window's outermost pixel row often belongs
# to a shadow or resize border owned by someone else.
INSET = 0.04


def available() -> bool:
    return _available


def visible_fraction(hwnd: int) -> Optional[float]:
    """Fraction of ``hwnd`` the user can actually see, 0.0-1.0.

    Returns None when it cannot be determined (not Windows, bad handle, or the
    window is minimised -- a minimised window has no meaningful geometry and the
    caller should not treat it as "obscured").
    """
    if not _available or not hwnd:
        return None
    hwnd = wintypes.HWND(int(hwnd))

    if not _u.IsWindowVisible(hwnd) or _u.IsIconic(hwnd):
        return None

    rect = wintypes.RECT()
    if not _u.GetWindowRect(hwnd, ctypes.byref(rect)):
        return None
    width = rect.right - rect.left
    height = rect.bottom - rect.top
    if width <= 0 or height <= 0:
        return None

    target = _u.GetAncestor(hwnd, _GA_ROOT) or hwnd.value
    inset_x = width * INSET
    inset_y = height * INSET
    span_x = width - inset_x * 2
    span_y = height - inset_y * 2

    seen = 0
    total = GRID_X * GRID_Y
    for ix in range(GRID_X):
        px = rect.left + inset_x + span_x * (ix + 0.5) / GRID_X
        for iy in range(GRID_Y):
            py = rect.top + inset_y + span_y * (iy + 0.5) / GRID_Y
            point = wintypes.POINT(int(px), int(py))
            found = _u.WindowFromPoint(point)
            if not found:
                continue                       # no window here: off screen
            # Compare roots, so our own child widgets count as us.
            root = _u.GetAncestor(wintypes.HWND(found), _GA_ROOT) or found
            if root == target:
                seen += 1
    return seen / float(total)
