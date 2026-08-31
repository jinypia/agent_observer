"""Guard for cross-process calls into the Windows shell.

Talking to explorer.exe is **synchronous**: ``Shell_NotifyIcon`` (the tray icon
and its tooltip) and ``FindWindow`` / ``GetWindowRect`` on the taskbar all block
the calling thread. When the shell is busy they can block for seconds, and a GUI
thread stuck inside one stops pumping messages -- Windows then marks the window
"not responding", which for an always-on-top strip parked over the taskbar makes
that whole area feel dead.

So every shell call goes through this guard. It times them and, once the shell
proves slow, backs off automatically: taskbar re-docking pauses and the tray
tooltip stops being rewritten. It retries later and resumes on its own.

This exists because the whole point of the app is to *not* disturb the machine
it is watching -- and a frozen taskbar is the most disruptive thing a monitor
could possibly do.
"""
from __future__ import annotations

import threading
import time
from typing import Callable, Optional

SLOW_MS = 300.0          # a shell call slower than this counts as slow
TRIP_AFTER = 3           # this many slow calls inside the window -> back off
TRIP_WINDOW_S = 60.0     # slow calls older than this are forgotten
RECOVER_AFTER_S = 300.0  # then it is worth probing whether the shell recovered


class ShellGuard:
    """Times shell calls; degrades when they prove slow."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._slow: list[float] = []
        self._degraded = False
        self._degraded_since = 0.0
        self._reason = ""
        self._episodes = 0
        self._on_change: Optional[Callable[[bool, str], None]] = None

    # -- wiring ------------------------------------------------------------
    def set_listener(self, callback: Optional[Callable[[bool, str], None]]) -> None:
        self._on_change = callback

    @property
    def degraded(self) -> bool:
        return self._degraded

    @property
    def reason(self) -> str:
        return self._reason

    @property
    def episodes(self) -> int:
        return self._episodes

    # -- the wrapper -------------------------------------------------------
    def call(self, label: str, fn, *args, **kwargs):
        """Run a shell call, timing it. Returns whatever ``fn`` returns."""
        started = time.monotonic()
        try:
            return fn(*args, **kwargs)
        finally:
            elapsed_ms = (time.monotonic() - started) * 1000.0
            if elapsed_ms >= SLOW_MS:
                self._record_slow(label, elapsed_ms)

    def _record_slow(self, label: str, elapsed_ms: float) -> None:
        now = time.monotonic()
        with self._lock:
            self._slow = [t for t in self._slow if now - t < TRIP_WINDOW_S]
            self._slow.append(now)
            trip = len(self._slow) >= TRIP_AFTER and not self._degraded
        if trip:
            self.degrade(
                f"the Windows shell is responding slowly "
                f"({label} took {elapsed_ms:.0f} ms)"
            )

    # -- degrade / recover -------------------------------------------------
    def degrade(self, reason: str) -> None:
        """Enter degraded mode. Safe to call from any thread."""
        with self._lock:
            if self._degraded:
                return
            self._degraded = True
            self._degraded_since = time.monotonic()
            self._reason = reason
            self._episodes += 1
            self._slow.clear()
        if self._on_change:
            self._on_change(True, reason)

    def restore(self) -> None:
        with self._lock:
            if not self._degraded:
                return
            self._degraded = False
            self._reason = ""
            self._slow.clear()
        if self._on_change:
            self._on_change(False, "")

    def due_for_retry(self) -> bool:
        """True once it is worth testing whether the shell recovered."""
        with self._lock:
            return (self._degraded
                    and time.monotonic() - self._degraded_since >= RECOVER_AFTER_S)


# One guard for the whole process.
guard = ShellGuard()
