"""Correlation and roll-up: turn raw collector output into what the UI shows.

The interesting problem here is joining two independent views of the same
agent:

* a *transcript* (``~/.claude/projects/.../<session>.jsonl``) knows the model,
  the tokens, the state and the working directory -- but not whether the agent
  is still running;
* a *process* (``claude.exe``) knows CPU, memory and liveness -- but nothing
  about tokens or state.

The join key is the working directory. It is not a perfect key (two sessions
can share a cwd), so ties are broken by recency of activity, and anything left
unmatched is still reported rather than silently dropped.
"""
from __future__ import annotations

import os
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Iterable, Optional

from .models import AgentRecord, AgentState, ResourceSample

# A session with no live process is only declared ENDED once it has been quiet
# for this long -- a process can briefly disappear from a scan while its
# transcript is still being written.
END_GRACE_SECONDS = 30.0

# Sessions untouched for longer than this are hidden from the live view by
# default (still counted in all-time totals).
DEFAULT_ACTIVE_WINDOW_SECONDS = 24 * 3600.0

# How recently a Codex thread must have been touched to count as live while a
# shared Codex host process is running. Codex in VS Code multiplexes every
# thread through one app-server, so per-thread liveness cannot be measured from
# the process table and is inferred from transcript recency instead.
CODEX_HOST_WINDOW = 15 * 60.0

HISTORY_POINTS = 600           # ~20 min at a 2s poll


def norm_path(p: Optional[str]) -> Optional[str]:
    """Case- and separator-insensitive path key for correlation."""
    if not p:
        return None
    try:
        return os.path.normcase(os.path.normpath(p))
    except (ValueError, TypeError):
        return None


@dataclass
class Totals:
    live_agents: int = 0
    total_agents: int = 0
    by_state: dict = field(default_factory=dict)
    cpu_percent: float = 0.0
    rss_mb: float = 0.0
    proc_count: int = 0
    tokens_all_time: int = 0
    cost_all_time: float = 0.0
    tokens_today: int = 0
    cost_today: float = 0.0
    tokens_live: int = 0
    cost_live: float = 0.0
    tokens_this_hour: int = 0
    cost_this_hour: float = 0.0


@dataclass
class Snapshot:
    ts: float = field(default_factory=time.time)
    agents: list[AgentRecord] = field(default_factory=list)
    system: dict = field(default_factory=dict)
    totals: Totals = field(default_factory=Totals)
    scan_ms: int = 0
    errors: list[str] = field(default_factory=list)
    # True while the cold-start backlog is still being folded in. Cumulative
    # totals grow from indexing progress during that time, so rate-of-change
    # measurements must ignore these polls.
    indexing: bool = False


class Registry:
    """Holds the current agent set plus rolling history for the charts."""

    def __init__(self, active_window: float = DEFAULT_ACTIVE_WINDOW_SECONDS):
        self.active_window = active_window
        self.system_history: deque = deque(maxlen=HISTORY_POINTS)   # (ts, cpu%, mem%)
        self.agent_history: dict[str, deque] = {}                   # key -> (ts, cpu, rss)
        self.token_history: deque = deque(maxlen=HISTORY_POINTS)    # (ts, cumulative tokens)
        self.last_snapshot: Optional[Snapshot] = None

    # -- correlation -------------------------------------------------------
    def correlate(
        self,
        session_recs: Iterable[AgentRecord],
        proc_infos: Iterable,
    ) -> list[AgentRecord]:
        """Attach processes to sessions and synthesise records for the rest."""
        sessions = list(session_recs)
        procs = list(proc_infos)

        # cwd -> processes that could serve a Claude Code session there
        by_cwd: dict[str, list] = {}
        for pi in procs:
            key = norm_path(pi.cwd)
            if key:
                by_cwd.setdefault(key, []).append(pi)

        claimed: set[int] = set()
        main = [r for r in sessions if r.kind == "claude-code"]
        codex = [r for r in sessions if r.kind == "codex"]
        subs = [r for r in sessions if r.kind not in ("claude-code", "codex")]

        # Most recently active session wins a contested cwd.
        main.sort(key=lambda r: -(r.last_activity or 0.0))
        codex.sort(key=lambda r: -(r.last_activity or 0.0))

        for rec in main:
            cands = [
                pi for pi in by_cwd.get(norm_path(rec.cwd) or "", [])
                if pi.kind == "claude-code" and pi.pid not in claimed
            ]
            if cands:
                # Prefer the youngest matching process: after a restart in the
                # same directory the newest process owns the newest session.
                pi = max(cands, key=lambda p: p.create_time or 0.0)
                claimed.add(pi.pid)
                self._attach(rec, pi)
            else:
                self._mark_dead(rec)

        # Codex needs its own rule. A codex CLI launched inside a project has
        # that project as its cwd and correlates like Claude does. But Codex in
        # VS Code runs a single shared app-server whose cwd is the VS Code
        # install directory, so it cannot tell us *which* thread is active --
        # only that some Codex runtime is alive. In that case liveness is
        # inferred from transcript recency and the record says so, rather than
        # reporting 41 historical threads as live because one host is running.
        codex_hosts = [pi for pi in procs if pi.kind == "codex"]
        for rec in codex:
            cands = [
                pi for pi in by_cwd.get(norm_path(rec.cwd) or "", [])
                if pi.kind == "codex" and pi.pid not in claimed
            ]
            if cands:
                pi = max(cands, key=lambda p: p.create_time or 0.0)
                claimed.add(pi.pid)
                self._attach(rec, pi)
                continue
            host = max(codex_hosts, key=lambda p: p.create_time or 0.0) if codex_hosts else None
            if host is not None and rec.idle_seconds <= CODEX_HOST_WINDOW:
                rec.pid = host.pid
                rec.proc_name = host.name
                rec.owns_process = False
                rec.resources = ResourceSample(proc_count=0)
                rec.note = (
                    f"hosted by {host.name} pid {host.pid}; that process serves every "
                    "Codex thread, so its CPU and memory are reported on its own row"
                )
            else:
                self._mark_dead(rec)

        by_key = {r.key: r for r in main}
        for rec in subs:
            # Subagents execute inside their parent's process, so they have no
            # separately measurable footprint. Report the parent's pid for
            # context but leave resources at zero rather than double-counting.
            parent = by_key.get(rec.parent_key or "")
            if parent is not None:
                rec.pid = parent.pid
                rec.proc_name = parent.proc_name
                rec.owns_process = False
                rec.resources = ResourceSample(proc_count=0)
                if parent.state is AgentState.ENDED and rec.state.is_live:
                    rec.state = AgentState.ENDED
                    rec.state_detail = "parent ended"
                rec.note = rec.note or "runs inside the parent process"
            else:
                self._mark_dead(rec)

        out = main + codex + subs

        # Runtimes with no transcript at all (Codex, Ollama, a stray CLI) still
        # deserve a row -- the point of the app is that nothing is invisible.
        for pi in procs:
            if pi.pid in claimed:
                continue
            out.append(self._process_only_record(pi))

        out.sort(key=lambda r: r.sort_key)
        return out

    @staticmethod
    def _attach(rec: AgentRecord, pi) -> None:
        rec.pid = pi.pid
        rec.proc_name = pi.name
        rec.resources = pi.sample
        rec.owns_process = True
        if rec.started_at is None and pi.create_time:
            rec.started_at = pi.create_time
        if rec.state is AgentState.UNKNOWN:
            rec.state = AgentState.IDLE
            rec.state_detail = "process alive, no transcript activity"

    @staticmethod
    def _mark_dead(rec: AgentRecord) -> None:
        if rec.idle_seconds > END_GRACE_SECONDS:
            rec.state = AgentState.ENDED
            rec.state_detail = ""
        rec.pid = None
        rec.owns_process = False
        rec.resources = ResourceSample(cpu_percent=0.0, rss_mb=0.0, threads=0, proc_count=0)

    @staticmethod
    def _process_only_record(pi) -> AgentRecord:
        """A runtime process with no session attributable to it.

        Reported as IDLE rather than THINKING regardless of CPU: a running host
        process tells us it is busy, not that a model is generating -- and for
        Codex it is one app-server multiplexing every thread, so claiming it is
        "thinking" would attribute work we cannot attribute.
        """
        if pi.kind == "codex":
            note = ("Codex host process. It serves every Codex thread, so its CPU "
                    "and memory are counted here once; per-thread tokens and cost "
                    "appear on the Codex session rows.")
        else:
            note = "resource-only: no session log found for this process"
        rec = AgentRecord(
            key=f"{pi.kind}:pid{pi.pid}",
            kind=pi.kind,
            label=f"{pi.label} (pid {pi.pid})",
            state=AgentState.IDLE,
            state_detail="runtime host" if pi.kind == "codex" else "no session log",
            cwd=pi.cwd,
            project=os.path.basename(pi.cwd) if pi.cwd else None,
            pid=pi.pid,
            proc_name=pi.name,
            resources=pi.sample,
            started_at=pi.create_time,
            last_activity=time.time(),
            note=note,
        )
        rec.owns_process = True
        return rec

    # -- roll-up -----------------------------------------------------------
    def totals_for(self, agents: list[AgentRecord], hourly: Optional[dict] = None) -> Totals:
        t = Totals()
        t.total_agents = len(agents)
        for a in agents:
            t.by_state[a.state.value] = t.by_state.get(a.state.value, 0) + 1
            t.tokens_all_time += a.tokens.total
            t.cost_all_time += a.cost_usd
            if a.state.is_live:
                t.live_agents += 1
                t.tokens_live += a.tokens.total
                t.cost_live += a.cost_usd
            # Resource totals are per-process. Summing only the records that
            # own their pid keeps a shared process from being counted twice --
            # and, unlike de-duplicating by pid as we iterate, does not depend
            # on which record happens to come first.
            if a.owns_process:
                t.cpu_percent += a.resources.cpu_percent
                t.rss_mb += a.resources.rss_mb
                t.proc_count += a.resources.proc_count

        if hourly:
            today = datetime.now().strftime("%Y-%m-%d")
            this_hour = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H")
            for hour_key, (tokens, cost) in hourly.items():
                # by_hour keys are UTC; compare on the local calendar day.
                try:
                    local = datetime.fromisoformat(hour_key + ":00:00+00:00").astimezone()
                except ValueError:
                    continue
                if local.strftime("%Y-%m-%d") == today:
                    t.tokens_today += int(tokens)
                    t.cost_today += float(cost)
                if hour_key == this_hour:
                    t.tokens_this_hour += int(tokens)
                    t.cost_this_hour += float(cost)
        return t

    def push(self, snap: Snapshot) -> None:
        """Record one poll into the rolling history buffers."""
        self.last_snapshot = snap
        sysinfo = snap.system or {}
        self.system_history.append(
            (snap.ts, float(sysinfo.get("cpu_percent") or 0.0), float(sysinfo.get("mem_percent") or 0.0))
        )
        # Only sample the cumulative counter once the backlog is indexed --
        # otherwise the "rate" measures how fast we are reading old files.
        if not snap.indexing:
            self.token_history.append((snap.ts, snap.totals.tokens_all_time))
        seen = set()
        for a in snap.agents:
            seen.add(a.key)
            buf = self.agent_history.get(a.key)
            if buf is None:
                buf = self.agent_history[a.key] = deque(maxlen=HISTORY_POINTS)
            buf.append((snap.ts, a.resources.cpu_percent, a.resources.rss_mb))
        # Forget history for agents that have dropped out entirely.
        for key in [k for k in self.agent_history if k not in seen]:
            del self.agent_history[key]

    def hourly_token_rate(self) -> float:
        """Tokens per second averaged over the current clock hour.

        Derived from the transcripts' own hour buckets rather than from polling
        deltas, so it is unaffected by indexing progress and survives a restart.
        """
        snap = self.last_snapshot
        if snap is None:
            return 0.0
        now = datetime.now(timezone.utc)
        elapsed = now.minute * 60 + now.second
        if elapsed < 1:
            return 0.0
        return snap.totals.tokens_this_hour / float(elapsed)

    def token_rate(self, window: float = 60.0) -> float:
        """Instantaneous tokens/second from polling deltas.

        Returns 0.0 until at least two post-indexing samples exist.
        """
        if len(self.token_history) < 2:
            return 0.0
        now = self.token_history[-1]
        cutoff = now[0] - window
        base = None
        for point in self.token_history:
            if point[0] >= cutoff:
                base = point
                break
        if base is None or base[0] >= now[0]:
            return 0.0
        return max(0.0, (now[1] - base[1]) / (now[0] - base[0]))

    def visible(self, agents: list[AgentRecord], show_ended: bool) -> list[AgentRecord]:
        if show_ended:
            return agents
        cutoff = time.time() - self.active_window
        return [
            a for a in agents
            if a.state.is_live or (a.last_activity or 0.0) >= cutoff
        ]
