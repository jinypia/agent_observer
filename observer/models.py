"""Core data structures shared by collectors, the registry and the UI.

Everything here is plain-stdlib so the collectors and their tests can run
without PySide6 installed.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Optional


class AgentState(str, Enum):
    """What an agent is doing right now.

    Ordered loosely from "busiest" to "gone" -- the table sorts on this so an
    agent that needs attention floats to the top.
    """

    THINKING = "thinking"          # model is generating
    TOOL = "tool"                  # a tool call is in flight
    WAITING_INPUT = "waiting"      # turn finished, waiting on the human
    BLOCKED = "blocked"            # waiting on a permission prompt / denial
    IDLE = "idle"                  # process alive, nothing happening
    ENDED = "ended"                # session closed, kept for accounting
    UNKNOWN = "unknown"

    @property
    def is_live(self) -> bool:
        return self in (
            AgentState.THINKING,
            AgentState.TOOL,
            AgentState.WAITING_INPUT,
            AgentState.BLOCKED,
            AgentState.IDLE,
        )


# Sort weight: lower sorts first.
STATE_ORDER = {
    AgentState.THINKING: 0,
    AgentState.TOOL: 1,
    AgentState.BLOCKED: 2,
    AgentState.WAITING_INPUT: 3,
    AgentState.IDLE: 4,
    AgentState.UNKNOWN: 5,
    AgentState.ENDED: 6,
}


@dataclass
class TokenUsage:
    """Token counters, kept in the same buckets the API bills in.

    ``cache_write_5m`` / ``cache_write_1h`` are split because they are priced
    differently (1.25x vs 2.0x the base input rate).
    """

    input: int = 0
    output: int = 0
    cache_write_5m: int = 0
    cache_write_1h: int = 0
    cache_read: int = 0
    thinking: int = 0            # subset of output, reported for insight only
    web_search_requests: int = 0
    web_fetch_requests: int = 0

    def add(self, other: "TokenUsage") -> None:
        self.input += other.input
        self.output += other.output
        self.cache_write_5m += other.cache_write_5m
        self.cache_write_1h += other.cache_write_1h
        self.cache_read += other.cache_read
        self.thinking += other.thinking
        self.web_search_requests += other.web_search_requests
        self.web_fetch_requests += other.web_fetch_requests

    def __add__(self, other: "TokenUsage") -> "TokenUsage":
        out = replace(self)
        out.add(other)
        return out

    @property
    def total(self) -> int:
        """Every token that was billed, in any bucket."""
        return (
            self.input
            + self.output
            + self.cache_write_5m
            + self.cache_write_1h
            + self.cache_read
        )

    @property
    def context_tokens(self) -> int:
        """Tokens the model read on the last/most recent turn's prefix."""
        return self.input + self.cache_read + self.cache_write_5m + self.cache_write_1h

    def as_dict(self) -> dict:
        return {
            "input": self.input,
            "output": self.output,
            "cache_write_5m": self.cache_write_5m,
            "cache_write_1h": self.cache_write_1h,
            "cache_read": self.cache_read,
            "thinking": self.thinking,
            "web_search_requests": self.web_search_requests,
            "web_fetch_requests": self.web_fetch_requests,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "TokenUsage":
        return cls(**{k: int(v or 0) for k, v in d.items() if k in cls.__annotations__})


@dataclass
class ResourceSample:
    """One process-level resource reading."""

    ts: float = field(default_factory=time.time)
    cpu_percent: float = 0.0
    rss_mb: float = 0.0
    threads: int = 0
    read_mb: float = 0.0
    write_mb: float = 0.0
    handles: int = 0
    proc_count: int = 0          # process + descendants rolled up


@dataclass
class AgentRecord:
    """A single observed agent.

    ``key`` is stable across polls so the UI can diff rather than rebuild:
    ``"<kind>:<identity>"`` (session id for transcript-backed agents, pid for
    process-only ones).
    """

    key: str
    kind: str                                # claude-code | claude-subagent | codex | ollama | process
    label: str = ""
    state: AgentState = AgentState.UNKNOWN
    state_detail: str = ""                   # e.g. the in-flight tool name

    session_id: Optional[str] = None
    parent_key: Optional[str] = None
    cwd: Optional[str] = None
    project: Optional[str] = None
    git_branch: Optional[str] = None

    model: Optional[str] = None
    effort: Optional[str] = None
    version: Optional[str] = None
    permission_mode: Optional[str] = None

    tokens: TokenUsage = field(default_factory=TokenUsage)
    cost_usd: float = 0.0
    # Codex bills in credits (25 per USD); 0.0 for providers that don't.
    credits: float = 0.0
    last_context_tokens: int = 0             # prefix size of the newest turn
    context_window: int = 0                  # 0 when the runtime doesn't report it
    turns: int = 0
    tool_calls: int = 0
    total_turn_ms: int = 0

    started_at: Optional[float] = None
    last_activity: Optional[float] = None

    pid: Optional[int] = None
    proc_name: Optional[str] = None
    resources: ResourceSample = field(default_factory=ResourceSample)
    # True only for the record that actually *owns* ``pid``. Subagents report
    # their parent's pid for context but do not own it, so resource roll-ups can
    # sum ``owns_process`` records without double-counting a shared process.
    owns_process: bool = False

    source_path: Optional[str] = None
    note: str = ""

    @property
    def idle_seconds(self) -> float:
        if not self.last_activity:
            return float("inf")
        return max(0.0, time.time() - self.last_activity)

    @property
    def duration_seconds(self) -> float:
        if not self.started_at:
            return 0.0
        end = self.last_activity or time.time()
        return max(0.0, end - self.started_at)

    def clone(self) -> "AgentRecord":
        """A fast shallow copy.

        Called for every memoised record on every poll, so it bypasses
        ``copy.copy`` (which goes through ``__reduce_ex__`` and measured several
        times slower). ``tokens`` is never mutated after construction and
        ``resources`` is replaced wholesale rather than mutated, so sharing
        those references is safe.
        """
        new = object.__new__(AgentRecord)
        new.__dict__.update(self.__dict__)
        return new

    @property
    def sort_key(self) -> tuple:
        return (STATE_ORDER.get(self.state, 9), -(self.last_activity or 0.0))
