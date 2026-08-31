"""Process-level resource sampling for agent runtimes.

Two jobs:

1. Find the OS processes that *are* agent runtimes (``claude.exe``,
   ``codex.exe``, an Ollama server, ...) so a session can be reported as
   genuinely alive rather than merely having a recent transcript.
2. Sample CPU / memory / IO for each, rolled up over the process's descendants
   -- an agent's real cost includes the shells, compilers and test runners it
   spawns, and attributing those to the parent is the whole point.

``psutil.Process`` objects are cached between polls on purpose: ``cpu_percent()``
is a delta against the previous call on the same object, so a fresh object each
poll would report 0.0 forever.
"""
from __future__ import annotations

import os
import time
from typing import Iterable, Optional

try:
    import psutil
except ImportError:                                  # pragma: no cover
    psutil = None

from ..models import ResourceSample
from .proctable import process_table, thread_counts

MB = 1024.0 * 1024.0


class ProcSignature:
    """How to recognise one flavour of agent runtime."""

    def __init__(self, kind: str, names: Iterable[str], cmd_contains: Iterable[str] = (),
                 label: str = ""):
        self.kind = kind
        self.names = tuple(n.lower() for n in names)
        self.cmd_contains = tuple(c.lower() for c in cmd_contains)
        self.label = label or kind

    def matches(self, name: str, cmdline: str) -> bool:
        n = (name or "").lower()
        if self.names and n not in self.names:
            return False
        if self.cmd_contains and not any(c in cmdline for c in self.cmd_contains):
            return False
        return True


# Order matters: the first signature that matches wins.
DEFAULT_SIGNATURES = [
    ProcSignature("claude-code", ["claude.exe", "claude"], label="Claude Code"),
    ProcSignature("codex", ["codex.exe", "codex"], label="Codex"),
    ProcSignature("ollama", ["ollama.exe", "ollama"], label="Ollama"),
    ProcSignature("ollama", ["ollama_llama_server.exe"], label="Ollama runner"),
    ProcSignature("gemini-cli", ["gemini.exe"], label="Gemini CLI"),
    ProcSignature("aider", ["aider.exe"], label="Aider"),
    # Python-hosted agents: only when the command line says so, otherwise every
    # python process on the box would be flagged as an agent.
    ProcSignature(
        "python-agent",
        ["python.exe", "pythonw.exe", "python"],
        cmd_contains=["langchain", "langgraph", "crewai", "autogen", "agent_runtime",
                      "claude_agent_sdk", "anthropic"],
        label="Python agent",
    ),
]


class ProcInfo:
    """A matched runtime process plus its rolled-up resource sample."""

    __slots__ = ("pid", "name", "kind", "label", "cwd", "cmdline", "create_time",
                 "sample", "children")

    def __init__(self, pid: int, name: str, kind: str, label: str):
        self.pid = pid
        self.name = name
        self.kind = kind
        self.label = label
        self.cwd: Optional[str] = None
        self.cmdline: str = ""
        self.create_time: Optional[float] = None
        self.sample = ResourceSample()
        self.children: list[int] = []


class ProcessCollector:
    # Thread counts are refreshed no more often than this (seconds).
    thread_interval = 10.0

    def __init__(self, signatures: Optional[list[ProcSignature]] = None,
                 roll_up_children: bool = True):
        self.signatures = signatures or DEFAULT_SIGNATURES
        self.roll_up_children = roll_up_children
        self._cache: dict[int, "psutil.Process"] = {}
        self._cwds: dict[int, Optional[str]] = {}
        self._cmdlines: dict[int, str] = {}
        self._threads: dict[int, int] = {}
        self._threads_ts = 0.0
        self._own_pid = os.getpid()
        self.available = psutil is not None
        self.last_error: Optional[str] = None
        self.cpu_count = (psutil.cpu_count() or 1) if psutil else 1

    def _classify(self, name: str, cmdline: str) -> Optional[ProcSignature]:
        for sig in self.signatures:
            if sig.matches(name, cmdline):
                return sig
        return None

    def _classify_by_name(self, name: str) -> tuple[Optional[ProcSignature], bool]:
        """Decide from the executable name alone where possible.

        Returns (signature, needs_cmdline). Reading a command line is one of the
        more expensive per-process calls on Windows, and most runtimes
        (``claude.exe``, ``codex.exe``, ...) are identified by name alone --
        only the python-hosted signatures need the command line to decide, so
        only they should pay for it.
        """
        needs_cmdline = False
        for sig in self.signatures:
            if sig.names and name.lower() not in sig.names:
                continue
            if not sig.cmd_contains:
                return sig, False
            needs_cmdline = True
        return None, needs_cmdline

    def _cmdline(self, pid: int, p: "psutil.Process") -> str:
        """Command line, cached: it never changes for a live process."""
        if pid in self._cmdlines:
            return self._cmdlines[pid]
        try:
            value = " ".join(p.cmdline() or [])
        except (psutil.AccessDenied, psutil.NoSuchProcess, OSError):
            value = ""
        self._cmdlines[pid] = value
        return value

    def _proc(self, pid: int) -> Optional["psutil.Process"]:
        p = self._cache.get(pid)
        if p is None:
            try:
                p = psutil.Process(pid)
            except (psutil.NoSuchProcess, psutil.AccessDenied, ValueError):
                return None
            self._cache[pid] = p
        return p

    def _cwd(self, pid: int, p: "psutil.Process") -> Optional[str]:
        """Working directory, cached: a live process never changes its cwd, and
        the query is one of the more expensive psutil calls on Windows."""
        if pid in self._cwds:
            return self._cwds[pid]
        try:
            cwd = p.cwd()
        except (psutil.AccessDenied, psutil.NoSuchProcess, OSError):
            cwd = None
        self._cwds[pid] = cwd
        return cwd

    def _refresh_thread_counts(self) -> None:
        """Thread counts on a slow cadence.

        Deliberately not sampled every poll: it is an informational field, and
        obtaining it was measured at ~74 ms per poll via psutil (~5 ms per
        process) or ~45 ms via a system-wide snapshot -- either of which would
        dwarf everything else the observer does. It may therefore lag by up to
        ``thread_interval`` seconds.
        """
        now = time.time()
        if self._threads and now - self._threads_ts < self.thread_interval:
            return
        counts = thread_counts()
        if counts is None:
            return          # no cheap source; leave the field at its last value
        self._threads = counts
        self._threads_ts = now

    def _sample_pids(self, pids: list[int]) -> ResourceSample:
        """Roll up a resource sample over an explicit pid list.

        Every pid goes through the ``_proc`` cache, so ``cpu_percent()`` returns
        a real delta for spawned children too from their second poll onwards.
        """
        s = ResourceSample(ts=time.time())
        live = 0
        for pid in pids:
            q = self._proc(pid)
            if q is None:
                continue
            try:
                with q.oneshot():
                    s.cpu_percent += q.cpu_percent() or 0.0
                    s.rss_mb += (q.memory_info().rss or 0) / MB
                    s.threads += self._threads.get(pid, 0)
                    try:
                        io = q.io_counters()
                        s.read_mb += (io.read_bytes or 0) / MB
                        s.write_mb += (io.write_bytes or 0) / MB
                    except (psutil.AccessDenied, AttributeError, NotImplementedError):
                        pass
                    try:
                        s.handles += q.num_handles()
                    except (AttributeError, psutil.AccessDenied):
                        pass
                live += 1
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        s.proc_count = max(1, live)
        return s

    def scan(self) -> list[ProcInfo]:
        """Return every matched agent runtime process, with resources sampled.

        The OS process table is walked exactly once per scan and the parent ->
        children map is built in memory. Calling ``Process.children(recursive)``
        per match instead would re-walk the whole table for every agent found.
        """
        if psutil is None:
            self.last_error = "psutil is not installed"
            return []

        # Only pid/ppid/name here: fetching cmdline for every process on the box
        # is what made this scan cost >1s on Windows, and only the
        # cmdline-qualified signatures actually need it. The table itself comes
        # from a single OS call where one is available (see proctable).
        self._refresh_thread_counts()

        table: dict[int, str] = {}
        kids: dict[int, list[int]] = {}
        for pid, ppid, name in process_table():
            if not pid:
                continue
            table[pid] = name
            kids.setdefault(ppid, []).append(pid)

        # A signature with no name list matches on cmdline alone, so gating on
        # names would silently drop it; fall back to no gate in that case.
        name_gated: Optional[set[str]] = set()
        for sig in self.signatures:
            if not sig.names:
                name_gated = None
                break
            name_gated.update(sig.names)

        def descendants(root: int) -> list[int]:
            out: list[int] = []
            stack = list(kids.get(root, ()))
            while stack:
                pid = stack.pop()
                out.append(pid)
                stack.extend(kids.get(pid, ()))
            return out

        found: list[ProcInfo] = []
        keep: set[int] = set()
        for pid, name in table.items():
            if pid == self._own_pid:
                continue
            if name_gated is not None and name.lower() not in name_gated:
                continue                    # cheap reject before any expensive call

            sig, needs_cmdline = self._classify_by_name(name)
            p = self._proc(pid)
            if p is None:
                continue
            cmdline = ""
            if sig is None:
                if not needs_cmdline:
                    continue
                cmdline = self._cmdline(pid, p)
                sig = self._classify(name, cmdline.lower())
                if sig is None:
                    continue

            pi = ProcInfo(pid, name, sig.kind, sig.label)
            pi.cmdline = cmdline or self._cmdline(pid, p)
            try:
                pi.create_time = p.create_time()
            except (psutil.AccessDenied, psutil.NoSuchProcess):
                pi.create_time = None
            pi.cwd = self._cwd(pid, p)
            pi.children = descendants(pid) if self.roll_up_children else []
            pids = [pid] + pi.children
            pi.sample = self._sample_pids(pids)
            found.append(pi)
            keep.update(pids)

        # Drop cached handles for processes we no longer track.
        for pid in [k for k in self._cache if k not in keep]:
            self._cache.pop(pid, None)
            self._cwds.pop(pid, None)
            self._cmdlines.pop(pid, None)
        return found

    def system_sample(self) -> dict:
        """Whole-machine context, so per-agent numbers can be read as a share."""
        if psutil is None:
            return {}
        vm = psutil.virtual_memory()
        return {
            "cpu_percent": psutil.cpu_percent(interval=None),
            "cpu_count": self.cpu_count,
            "mem_total_mb": vm.total / MB,
            "mem_used_mb": (vm.total - vm.available) / MB,
            "mem_percent": vm.percent,
        }
