"""Fast whole-process-table enumeration.

Only three fields are needed to find agent runtimes and build their process
trees: pid, parent pid and executable name. Getting those from psutil costs one
Python-level ``Process`` object plus several guarded attribute reads per process
-- measured at ~40 ms for ~340 processes on this machine, which is the largest
single cost in a poll.

Windows can answer the same question in one call
(``CreateToolhelp32Snapshot``), measured at ~11 ms for the same table. This
module uses that when available and falls back to psutil everywhere else, so
behaviour is identical and only the cost differs.
"""
from __future__ import annotations

import sys
from typing import Optional

try:
    import psutil
except ImportError:                                  # pragma: no cover
    psutil = None

_TH32CS_SNAPPROCESS = 0x00000002
_INVALID_HANDLE_VALUE = -1

_snapshot_broken = False        # set if the Win32 path ever fails; never retried


def _win32_table() -> Optional[list[tuple[int, int, str]]]:
    """(pid, ppid, name) for every process, via one Toolhelp32 snapshot."""
    global _snapshot_broken
    if _snapshot_broken or not sys.platform.startswith("win"):
        return None

    import ctypes
    from ctypes import wintypes

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", ctypes.c_wchar * 260),
        ]

    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        snap = k32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
        if snap == _INVALID_HANDLE_VALUE:
            _snapshot_broken = True
            return None
        try:
            entry = PROCESSENTRY32W()
            entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
            out: list[tuple[int, int, str]] = []
            ok = k32.Process32FirstW(snap, ctypes.byref(entry))
            while ok:
                out.append((int(entry.th32ProcessID),
                            int(entry.th32ParentProcessID),
                            entry.szExeFile))
                ok = k32.Process32NextW(snap, ctypes.byref(entry))
            return out
        finally:
            k32.CloseHandle(snap)
    except (OSError, AttributeError, ValueError):
        # Any surprise here means fall back permanently rather than pay the
        # failure cost on every poll.
        _snapshot_broken = True
        return None


def _psutil_table() -> list[tuple[int, int, str]]:
    if psutil is None:
        return []
    out: list[tuple[int, int, str]] = []
    for pr in psutil.process_iter(attrs=["pid", "ppid", "name"], ad_value=None):
        info = pr.info
        pid = info.get("pid")
        if pid:
            out.append((int(pid), int(info.get("ppid") or 0), info.get("name") or ""))
    return out


def process_table() -> list[tuple[int, int, str]]:
    """(pid, ppid, name) for every visible process."""
    rows = _win32_table()
    if rows is None:
        return _psutil_table()
    return rows


def using_fast_path() -> bool:
    return sys.platform.startswith("win") and not _snapshot_broken


_TH32CS_SNAPTHREAD = 0x00000004


def thread_counts() -> Optional[dict[int, int]]:
    """Thread count per pid for the whole system, or None if unavailable.

    Why this exists: ``psutil.Process.num_threads()`` costs ~5 ms *per process*
    on Windows, so sampling it for a handful of agent trees dominated an entire
    poll (~74 ms for 14 processes). One thread snapshot answers it for every
    process at once (~45 ms) -- still too expensive per poll, which is why the
    caller refreshes it on a slow cadence and reuses the result in between.
    """
    global _snapshot_broken
    if _snapshot_broken or not sys.platform.startswith("win"):
        return None

    import ctypes
    from ctypes import wintypes

    class THREADENTRY32(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ThreadID", wintypes.DWORD),
            ("th32OwnerProcessID", wintypes.DWORD),
            ("tpBasePri", ctypes.c_long),
            ("tpDeltaPri", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
        ]

    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        snap = k32.CreateToolhelp32Snapshot(_TH32CS_SNAPTHREAD, 0)
        if snap == _INVALID_HANDLE_VALUE:
            return None
        try:
            entry = THREADENTRY32()
            entry.dwSize = ctypes.sizeof(THREADENTRY32)
            counts: dict[int, int] = {}
            ok = k32.Thread32First(snap, ctypes.byref(entry))
            while ok:
                pid = int(entry.th32OwnerProcessID)
                counts[pid] = counts.get(pid, 0) + 1
                ok = k32.Thread32Next(snap, ctypes.byref(entry))
            return counts
        finally:
            k32.CloseHandle(snap)
    except (OSError, AttributeError, ValueError):
        return None
