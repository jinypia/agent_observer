"""Turn a stream of snapshots into the handful of events worth interrupting for.

Only two things justify a notification, and both are moments where the agent has
stopped making progress without you:

* **needs attention** -- blocked on a permission prompt, or stalled mid-tool
* **finished** -- a turn ended and it is waiting for your next prompt

Everything else an agent does is its own business. "An agent started working"
was considered and rejected: with several agents it fires many times an hour and
the notifications get muted, which costs you the two above as well.

The awkward part is not detecting the transitions, it is *not* firing for history.
On the first poll every one of several hundred past sessions is sitting in
``waiting``, and while the cold-start backlog is still being indexed they arrive
in batches. Both would produce a flood. Hence the priming rule and the indexing
guard below.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional

from ..models import AgentRecord, AgentState
from ..registry import Snapshot, Totals

# Notifications about a claude subagent are noise: it has no separate permission
# prompt (its parent gets those), and its returning is an internal step of the
# parent's turn rather than something you act on.
IGNORED_KINDS = frozenset({"claude-subagent"})

WORKING_STATES = frozenset({AgentState.THINKING, AgentState.TOOL})


class EventKind(str, Enum):
    NEEDS_ATTENTION = "needs_attention"
    FINISHED = "finished"


@dataclass
class AgentEvent:
    kind: EventKind
    agent: AgentRecord
    reason: str = ""
    at: float = field(default_factory=time.time)
    totals: Optional[Totals] = None

    @property
    def dedupe_key(self) -> tuple[str, str]:
        return (self.agent.key, self.kind.value)


def needs_attention(agent: AgentRecord) -> tuple[bool, str]:
    """Is this agent waiting on a human right now, and why."""
    if agent.state is AgentState.BLOCKED:
        return True, agent.state_detail or "blocked"
    if agent.state is AgentState.IDLE and "stalled" in (agent.state_detail or ""):
        return True, agent.state_detail or "stalled"
    return False, ""


class EventWatcher:
    """Diffs consecutive snapshots and yields events, with the guards."""

    def __init__(self, cooldown_seconds: float = 300.0):
        self.cooldown_seconds = cooldown_seconds
        # key -> (state, attention flag) as of the previous snapshot
        self._prev: dict[str, tuple[AgentState, bool]] = {}
        self._last_sent: dict[tuple[str, str], float] = {}
        self._primed = False

    @property
    def primed(self) -> bool:
        """False until a baseline snapshot has been absorbed."""
        return self._primed

    def observe(self, snap: Snapshot, *, now: Optional[float] = None) -> list[AgentEvent]:
        now = time.time() if now is None else now
        events: list[AgentEvent] = []

        current: dict[str, tuple[AgentState, bool]] = {}
        for agent in snap.agents:
            attention, _reason = needs_attention(agent)
            current[agent.key] = (agent.state, attention)

        # The first snapshot only establishes a baseline. Without this, launching
        # the app would announce every historical session at once.
        if not self._primed:
            self._prev = current
            self._primed = True
            return events

        # While the backlog is still being folded in, sessions appear in batches
        # and their states are not transitions -- they are just now visible.
        if snap.indexing:
            self._prev.update(current)
            return events

        for agent in snap.agents:
            if agent.kind in IGNORED_KINDS:
                continue
            previous = self._prev.get(agent.key)
            if previous is None:
                # Newly visible. Record it and decide next time: a session that
                # merely came into view has not transitioned into anything.
                continue

            prev_state, prev_attention = previous
            attention, reason = needs_attention(agent)

            if attention and not prev_attention:
                events.append(AgentEvent(EventKind.NEEDS_ATTENTION, agent,
                                         reason=reason, at=now,
                                         totals=snap.totals))
            elif (agent.state is AgentState.WAITING_INPUT
                    and prev_state in WORKING_STATES):
                events.append(AgentEvent(EventKind.FINISHED, agent,
                                         reason=agent.state_detail or "",
                                         at=now, totals=snap.totals))

        self._prev = current
        return [e for e in events if self._allow(e, now)]

    def _allow(self, event: AgentEvent, now: float) -> bool:
        """One notification per agent per kind per cooldown.

        A session that flaps between states -- a tool that stalls, resumes and
        stalls again -- should not produce a message each time.
        """
        key = event.dedupe_key
        last = self._last_sent.get(key)
        if last is not None and now - last < self.cooldown_seconds:
            return False
        self._last_sent[key] = now
        return True

    def forget(self, keys: Optional[set[str]] = None) -> None:
        """Drop remembered state, for agents that disappeared or on reset."""
        if keys is None:
            self._prev.clear()
            self._last_sent.clear()
            self._primed = False
            return
        for key in keys:
            self._prev.pop(key, None)
