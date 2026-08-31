"""Reads Claude Code transcripts and turns them into AgentRecords.

Claude Code appends one JSON object per line to
``~/.claude/projects/<project-slug>/<session-id>.jsonl``, and subagent
transcripts to ``.../<session-id>/subagents/agent-<id>.jsonl``. Every assistant
entry carries a full ``usage`` block, so token accounting and cost are exact
rather than estimated; the state machine is derived from the tail of the file.

Parsing is strictly forward-only and streaming: we remember the byte offset of
the last complete line and never re-read what we have already folded into the
aggregate.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from .. import paths
from ..models import AgentRecord, AgentState, TokenUsage
from ..pricing import estimate_cost, is_known_model
from .jsonl import (
    MAX_CHUNK_BYTES,
    MAX_EVENTS,
    STALL_SECONDS,
    IncrementalJsonlCollector,
    hour_key,
    parse_ts,
    read_new_lines,
)

__all__ = [
    "ClaudeCodeCollector",
    "blank_agg",
    "fold_line",
    "MAX_CHUNK_BYTES",
    "MAX_EVENTS",
    "STALL_SECONDS",
    "read_new_lines",
]


def _usage_from(msg: dict) -> tuple[TokenUsage, bool]:
    """Extract a TokenUsage from an assistant message.

    Returns (usage, cache_split_known). When the API response omits the
    ``cache_creation`` split we attribute the whole cache write to the
    5-minute bucket, which is the cheaper of the two -- so an unsplit response
    under-reports cost slightly rather than over-reporting it.
    """
    u = msg.get("usage") or {}
    details = u.get("output_tokens_details") or {}
    stu = u.get("server_tool_use") or {}
    creation = u.get("cache_creation") or {}

    w5 = int(creation.get("ephemeral_5m_input_tokens") or 0)
    w1h = int(creation.get("ephemeral_1h_input_tokens") or 0)
    split_known = bool(creation)
    if not split_known:
        w5 = int(u.get("cache_creation_input_tokens") or 0)

    return (
        TokenUsage(
            input=int(u.get("input_tokens") or 0),
            output=int(u.get("output_tokens") or 0),
            cache_write_5m=w5,
            cache_write_1h=w1h,
            cache_read=int(u.get("cache_read_input_tokens") or 0),
            thinking=int(details.get("thinking_tokens") or 0),
            web_search_requests=int(stu.get("web_search_requests") or 0),
            web_fetch_requests=int(stu.get("web_fetch_requests") or 0),
        ),
        split_known,
    )


def blank_agg() -> dict:
    """A fresh, JSON-serialisable aggregate."""
    return {
        "tokens": TokenUsage().as_dict(),
        "by_model": {},          # model id -> usage dict
        "by_hour": {},           # "YYYY-MM-DDTHH" -> [tokens, cost_usd]
        "fast_tokens": 0,        # tokens billed at fast-mode rates
        "cost_usd": 0.0,
        "prompts": 0,            # human turns
        "assistant_msgs": 0,
        "tool_calls": 0,
        "denials": 0,
        "total_turn_ms": 0,
        "first_ts": None,
        "last_ts": None,
        "session_id": None,
        "model": None,
        "effort": None,
        "version": None,
        "cwd": None,
        "git_branch": None,
        "permission_mode": None,
        "title": None,
        "is_sidechain": False,
        "last_kind": None,
        "last_stop": None,
        "last_tools": [],
        "last_context": 0,
        "unknown_model": False,
        "tool_hist": {},         # tool name -> count
    }


def fold_line(agg: dict, obj: dict, events: Optional[list] = None) -> None:
    """Fold one transcript entry into the running aggregate.

    Incremental and order-dependent only on the file's own append order, which
    is what makes the byte-offset cache correct.
    """
    kind = obj.get("type")
    ts = parse_ts(obj.get("timestamp"))

    # Metadata that any entry may carry; last writer wins.
    for src, dst in (
        ("sessionId", "session_id"),
        ("cwd", "cwd"),
        ("gitBranch", "git_branch"),
        ("version", "version"),
        ("permissionMode", "permission_mode"),
    ):
        v = obj.get(src)
        if v:
            agg[dst] = v
    if obj.get("isSidechain"):
        agg["is_sidechain"] = True
    if obj.get("aiTitle"):
        agg["title"] = obj["aiTitle"]

    # A denial arrives as a 'user' entry carrying toolDenialKind, so the marker
    # has to be applied *after* the type dispatch below -- setting it here would
    # be overwritten by the user branch and the agent would never read as
    # blocked.
    is_denial = bool(obj.get("toolDenialKind"))
    if is_denial:
        agg["denials"] += 1

    if ts:
        if agg["first_ts"] is None or ts < agg["first_ts"]:
            agg["first_ts"] = ts
        if agg["last_ts"] is None or ts > agg["last_ts"]:
            agg["last_ts"] = ts

    if kind == "assistant":
        msg = obj.get("message") or {}
        model = msg.get("model")
        if model:
            agg["model"] = model
            if not is_known_model(model):
                agg["unknown_model"] = True
        if obj.get("effort"):
            agg["effort"] = obj["effort"]

        usage, _ = _usage_from(msg)
        fast = (msg.get("usage") or {}).get("speed") == "fast"

        total = TokenUsage.from_dict(agg["tokens"])
        total.add(usage)
        agg["tokens"] = total.as_dict()

        model_key = model or "unknown"
        cached = agg["by_model"].get(model_key)
        merged = TokenUsage.from_dict(cached) if cached else TokenUsage()
        merged.add(usage)
        agg["by_model"][model_key] = merged.as_dict()

        turn_cost = estimate_cost(usage, model, fast=fast)
        agg["cost_usd"] = float(agg["cost_usd"]) + turn_cost
        if fast:
            agg["fast_tokens"] += usage.total

        hk = hour_key(ts)
        if hk:
            slot = agg["by_hour"].get(hk) or [0, 0.0]
            agg["by_hour"][hk] = [slot[0] + usage.total, round(slot[1] + turn_cost, 6)]

        agg["assistant_msgs"] += 1
        agg["last_context"] = usage.context_tokens

        tools = [
            b.get("name")
            for b in (msg.get("content") or [])
            if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name")
        ]
        agg["tool_calls"] += len(tools)
        for t in tools:
            agg["tool_hist"][t] = agg["tool_hist"].get(t, 0) + 1

        agg["last_kind"] = "assistant"
        agg["last_stop"] = msg.get("stop_reason")
        agg["last_tools"] = tools
        if events is not None:
            label = ", ".join(tools) if tools else (msg.get("stop_reason") or "reply")
            events.append((ts, "assistant", label))

    elif kind == "user":
        is_tool_result = bool(obj.get("toolUseResult"))
        content = (obj.get("message") or {}).get("content")
        if isinstance(content, list) and any(
            isinstance(b, dict) and b.get("type") == "tool_result" for b in content
        ):
            is_tool_result = True
        if is_tool_result:
            agg["last_kind"] = "tool_result"
            if events is not None:
                events.append((ts, "tool_result", "tool returned"))
        elif is_denial:
            # Rejecting a tool call is a user action but not a prompt; counting
            # it as one inflates the turn count.
            if events is not None:
                events.append((ts, "denial", "tool call denied"))
        else:
            agg["prompts"] += 1
            agg["last_kind"] = "prompt"
            agg["last_tools"] = []
            if events is not None:
                events.append((ts, "prompt", "user prompt"))

    elif kind == "system":
        if obj.get("subtype") == "turn_duration":
            agg["total_turn_ms"] += int(obj.get("durationMs") or 0)

    elif kind == "permission-mode":
        if obj.get("permissionMode"):
            agg["permission_mode"] = obj["permissionMode"]

    if is_denial:
        agg["last_kind"] = "denial"


class ClaudeCodeCollector(IncrementalJsonlCollector):
    """Scans the Claude Code projects tree into AgentRecords."""

    kind_main = "claude-code"
    kind_sub = "claude-subagent"
    # 'memory' dirs hold markdown notes, never transcripts.
    skip_dir_names = ("memory",)

    def __init__(self, store, projects_dir: Optional[Path] = None):
        super().__init__(store, projects_dir or paths.claude_projects_dir())

    @property
    def projects_dir(self) -> Path:
        return self.root

    @projects_dir.setter
    def projects_dir(self, value) -> None:
        self.root = Path(value)

    def blank_agg(self) -> dict:
        return blank_agg()

    def fold(self, agg: dict, obj: dict, events: Optional[list]) -> None:
        fold_line(agg, obj, events)

    def build_record(self, path: Path, agg: dict) -> AgentRecord:
        return self._record(path, agg)

    # -- record building ---------------------------------------------------
    def _record(self, path: Path, agg: dict) -> AgentRecord:
        is_sub = path.parent.name == "subagents"
        session_id = agg.get("session_id") or path.stem
        if is_sub:
            key = f"{self.kind_sub}:{path.stem}"
            parent_key = f"{self.kind_main}:{path.parent.parent.name}"
            label = path.stem
        else:
            key = f"{self.kind_main}:{session_id}"
            parent_key = None
            label = agg.get("title") or session_id[:8]

        cwd = agg.get("cwd")
        if not cwd:
            slug = path.parent.parent.parent.name if is_sub else path.parent.name
            cwd = paths.decode_project_slug(slug)

        last_ts = max(
            float(agg.get("_mtime") or 0.0),
            float(agg.get("last_ts") or 0.0),
        ) or None

        rec = AgentRecord(
            key=key,
            kind=self.kind_sub if is_sub else self.kind_main,
            label=label,
            session_id=session_id,
            parent_key=parent_key,
            cwd=cwd,
            project=Path(cwd).name if cwd else None,
            git_branch=agg.get("git_branch"),
            model=agg.get("model"),
            effort=agg.get("effort"),
            version=agg.get("version"),
            permission_mode=agg.get("permission_mode"),
            tokens=TokenUsage.from_dict(agg.get("tokens") or {}),
            cost_usd=float(agg.get("cost_usd") or 0.0),
            last_context_tokens=int(agg.get("last_context") or 0),
            turns=int(agg.get("prompts") or 0),
            tool_calls=int(agg.get("tool_calls") or 0),
            total_turn_ms=int(agg.get("total_turn_ms") or 0),
            started_at=agg.get("first_ts"),
            last_activity=last_ts,
            source_path=str(path),
        )
        rec.state, rec.state_detail = self._state_for(agg, rec, is_sub=is_sub)
        if agg.get("unknown_model"):
            rec.note = "model not in price table; cost excludes it"
        return rec

    def _state_for(self, agg: dict, rec: AgentRecord,
                   is_sub: bool = False) -> tuple[AgentState, str]:
        """Derive state from the tail of the transcript.

        Process liveness is layered on afterwards by the correlator, which is
        what promotes a stale-looking session to ENDED.
        """
        last = agg.get("last_kind")
        stop = agg.get("last_stop")
        idle = rec.idle_seconds

        if last == "denial":
            return AgentState.BLOCKED, "permission denied"
        if last == "assistant":
            if stop == "tool_use":
                detail = ", ".join(t for t in (agg.get("last_tools") or []) if t) or "tool"
                if idle > STALL_SECONDS:
                    # No elapsed-time counter in the text: the "Last seen"
                    # column already carries it, and baking it in here would
                    # make every record change on every poll.
                    return AgentState.IDLE, f"{detail} (stalled)"
                return AgentState.TOOL, detail
            if stop == "refusal":
                return AgentState.WAITING_INPUT, "refusal"
            if stop == "max_tokens":
                return AgentState.WAITING_INPUT, "hit max_tokens"
            if is_sub:
                # A subagent is never waiting on a human: once it stops with
                # end_turn it has returned its result and is finished. Treating
                # it as "waiting" would keep every completed subagent of a live
                # session counted as a live agent.
                return AgentState.ENDED, "returned"
            return AgentState.WAITING_INPUT, "awaiting prompt"
        if last in ("prompt", "tool_result"):
            if idle > STALL_SECONDS:
                return AgentState.IDLE, "no response yet"
            return (
                AgentState.THINKING,
                "generating" if last == "prompt" else "processing result",
            )
        return AgentState.UNKNOWN, ""
