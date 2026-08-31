"""Reads Codex CLI / Codex-in-VS-Code session rollouts into AgentRecords.

Codex writes one JSON object per line to
``~/.codex/sessions/YYYY/MM/DD/rollout-<iso>-<uuid>.jsonl``. The shapes that
matter:

* ``session_meta``  -- session id, cwd, originator, cli version, provider
* ``turn_context``  -- one per turn: model, effort, cwd, approval policy
* ``event_msg`` with ``payload.type``:
  ``token_count`` (usage), ``user_message``, ``agent_message``, ``task_started``,
  ``task_complete``, ``turn_aborted``, ``context_compacted``, ``error``
* ``response_item`` with ``payload.type``:
  ``function_call`` / ``function_call_output`` (shell_command, apply_patch, ...),
  ``custom_tool_call`` / ``custom_tool_call_output`` (exec, js), ``web_search_call``

Two things differ from the Claude transcript format and drive the design here:

1. **``total_token_usage`` is cumulative for the session**, not per-turn, so usage
   is folded in as deltas against the previous reading.
2. **``input_tokens`` includes ``cached_input_tokens``** and
   ``total_tokens == input_tokens + output_tokens``. To keep one token model
   across both providers, the non-cached remainder goes in ``input`` and the
   cached part in ``cache_read`` -- so ``TokenUsage.total`` reproduces Codex's
   own ``total_tokens`` exactly rather than double-counting the cached part.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from .. import paths
from ..models import AgentRecord, AgentState, TokenUsage
from ..pricing import credits_for, estimate_cost, is_known_model
from .jsonl import STALL_SECONDS, IncrementalJsonlCollector, hour_key, parse_ts

# Tool payload kinds that open a call and later get a matching ``*_output``.
PAIRED_CALLS = ("function_call", "custom_tool_call")

USAGE_FIELDS = (
    "input_tokens",
    "cached_input_tokens",
    "cache_write_input_tokens",
    "output_tokens",
    "reasoning_output_tokens",
    "total_tokens",
)


def blank_agg() -> dict:
    return {
        "tokens": TokenUsage().as_dict(),
        "by_model": {},
        "by_hour": {},
        "cost_usd": 0.0,
        "credits": 0.0,
        "prompts": 0,            # user_message
        "agent_msgs": 0,
        "turns_started": 0,
        "turns_done": 0,
        "tool_calls": 0,
        "tool_hist": {},
        "compactions": 0,
        "errors": 0,
        "aborts": 0,
        "first_ts": None,
        "last_ts": None,
        "session_id": None,
        "parent_thread_id": None,
        "cwd": None,
        "model": None,
        "effort": None,
        "cli_version": None,
        "source": None,          # "vscode" | "cli" | ...
        "originator": None,
        "provider": None,
        "approval_policy": None,
        "context_window": 0,
        "last_context": 0,
        "prev_total": None,      # cumulative usage baseline for deltas
        "open_calls": {},        # call_id -> tool name
        "last_kind": None,
        "last_tool": None,
        "unknown_model": False,
    }


def _as_int(value) -> Optional[int]:
    """Coerce to int, or None when the field is not a number.

    Needed because Codex reuses field names for different shapes: on
    ``session_meta`` the key ``context_window`` is an *identifier*
    (``{"window_id": ...}``), while ``info.model_context_window`` is the token
    count. Assuming the former was numeric raised a TypeError on real data.
    """
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return None
    return None


def _usage_delta(agg: dict, total: dict) -> Optional[dict]:
    """Delta of the cumulative counter, or None when there is nothing new.

    A compaction or rollback can move the counter backwards; in that case the
    reading becomes the new baseline instead of producing negative usage.
    """
    if not isinstance(total, dict):
        return None
    current = {f: (_as_int(total.get(f)) or 0) for f in USAGE_FIELDS}
    previous = agg.get("prev_total")
    agg["prev_total"] = current
    if not isinstance(previous, dict):
        delta = current
    else:
        delta = {f: current[f] - (_as_int(previous.get(f)) or 0) for f in USAGE_FIELDS}
    if any(v < 0 for v in delta.values()) or delta["total_tokens"] <= 0:
        return None
    return delta


def _to_token_usage(delta: dict) -> TokenUsage:
    cached = delta["cached_input_tokens"]
    return TokenUsage(
        # input_tokens includes the cached part; keep them in separate buckets so
        # the total is not counted twice.
        input=max(0, delta["input_tokens"] - cached),
        output=delta["output_tokens"],
        cache_read=cached,
        cache_write_5m=delta["cache_write_input_tokens"],
        thinking=delta["reasoning_output_tokens"],
    )


def fold_line(agg: dict, obj: dict, events: Optional[list] = None) -> None:
    """Fold one rollout entry into the running aggregate."""
    kind = obj.get("type")
    ts = parse_ts(obj.get("timestamp"))
    payload = obj.get("payload")
    if not isinstance(payload, dict):
        payload = {}
    ptype = payload.get("type")

    if ts:
        if agg["first_ts"] is None or ts < agg["first_ts"]:
            agg["first_ts"] = ts
        if agg["last_ts"] is None or ts > agg["last_ts"]:
            agg["last_ts"] = ts

    if kind == "session_meta":
        agg["session_id"] = payload.get("id") or payload.get("session_id") or agg["session_id"]
        agg["cwd"] = payload.get("cwd") or agg["cwd"]
        agg["cli_version"] = payload.get("cli_version") or agg["cli_version"]
        agg["source"] = payload.get("source") or agg["source"]
        agg["originator"] = payload.get("originator") or agg["originator"]
        agg["provider"] = payload.get("model_provider") or agg["provider"]
        agg["parent_thread_id"] = payload.get("parent_thread_id") or agg["parent_thread_id"]
        # Not the token window: on session_meta this key is an identifier dict.
        window = _as_int(payload.get("context_window"))
        if window:
            agg["context_window"] = window
        return

    if kind == "turn_context":
        # One per turn; the model can change mid-session, and usage is attributed
        # to whichever model was current when the token_count arrived.
        agg["model"] = payload.get("model") or agg["model"]
        agg["effort"] = payload.get("effort") or agg["effort"]
        agg["cwd"] = payload.get("cwd") or agg["cwd"]
        agg["approval_policy"] = payload.get("approval_policy") or agg["approval_policy"]
        if agg["model"] and not is_known_model(agg["model"]):
            agg["unknown_model"] = True
        return

    if kind == "compacted":
        agg["compactions"] += 1
        return

    if kind == "event_msg":
        if ptype == "token_count":
            info = payload.get("info") or {}
            window = _as_int(info.get("model_context_window"))
            if window:
                agg["context_window"] = window
            last = info.get("last_token_usage") or {}
            if isinstance(last, dict) and last:
                agg["last_context"] = _as_int(last.get("input_tokens")) or 0

            total = info.get("total_token_usage")
            if not total:
                return
            delta = _usage_delta(agg, total)
            if delta is None:
                return

            usage = _to_token_usage(delta)
            model = agg.get("model")

            running = TokenUsage.from_dict(agg["tokens"])
            running.add(usage)
            agg["tokens"] = running.as_dict()

            key = model or "unknown"
            prior = agg["by_model"].get(key)
            merged = TokenUsage.from_dict(prior) if prior else TokenUsage()
            merged.add(usage)
            agg["by_model"][key] = merged.as_dict()

            cost = estimate_cost(usage, model)
            agg["cost_usd"] = float(agg["cost_usd"]) + cost
            cr = credits_for(usage, model)
            if cr:
                agg["credits"] = float(agg["credits"]) + cr

            hk = hour_key(ts)
            if hk:
                slot = agg["by_hour"].get(hk) or [0, 0.0]
                agg["by_hour"][hk] = [slot[0] + usage.total, round(slot[1] + cost, 6)]
            return

        if ptype == "user_message":
            agg["prompts"] += 1
            agg["last_kind"] = "prompt"
            if events is not None:
                events.append((ts, "prompt", "user prompt"))
            return
        if ptype == "agent_message":
            agg["agent_msgs"] += 1
            agg["last_kind"] = "assistant"
            if events is not None:
                events.append((ts, "assistant", "reply"))
            return
        if ptype == "task_started":
            agg["turns_started"] += 1
            agg["last_kind"] = "task_started"
            return
        if ptype == "task_complete":
            agg["turns_done"] += 1
            agg["last_kind"] = "task_complete"
            # A finished turn cannot leave calls outstanding.
            agg["open_calls"] = {}
            if events is not None:
                events.append((ts, "assistant", "turn complete"))
            return
        if ptype == "turn_aborted":
            agg["aborts"] += 1
            agg["last_kind"] = "aborted"
            agg["open_calls"] = {}
            if events is not None:
                events.append((ts, "denial", "turn aborted"))
            return
        if ptype == "context_compacted":
            agg["compactions"] += 1
            if events is not None:
                events.append((ts, "tool_result", "context compacted"))
            return
        if ptype == "error":
            agg["errors"] += 1
            agg["last_kind"] = "error"
            if events is not None:
                events.append((ts, "denial", str(payload.get("message") or "error")[:60]))
            return
        return

    if kind == "response_item":
        if ptype in PAIRED_CALLS:
            name = payload.get("name") or ptype
            call_id = payload.get("call_id") or payload.get("id")
            agg["tool_calls"] += 1
            agg["tool_hist"][name] = agg["tool_hist"].get(name, 0) + 1
            if call_id:
                agg["open_calls"][str(call_id)] = name
            agg["last_kind"] = "tool_call"
            agg["last_tool"] = name
            if events is not None:
                events.append((ts, "assistant", name))
            return

        if ptype in ("function_call_output", "custom_tool_call_output"):
            call_id = payload.get("call_id") or payload.get("id")
            if call_id:
                agg["open_calls"].pop(str(call_id), None)
            agg["last_kind"] = "tool_result"
            if events is not None:
                events.append((ts, "tool_result", "tool returned"))
            return

        if ptype == "web_search_call":
            # No paired output item; treat as instantaneous.
            agg["tool_calls"] += 1
            agg["tool_hist"]["web_search"] = agg["tool_hist"].get("web_search", 0) + 1
            agg["last_kind"] = "tool_result"
            if events is not None:
                events.append((ts, "assistant", "web_search"))
            return
        return


class CodexCollector(IncrementalJsonlCollector):
    """Scans the Codex sessions tree into AgentRecords."""

    kind = "codex"

    def __init__(self, store, sessions_dir: Optional[Path] = None):
        super().__init__(store, sessions_dir or (paths.codex_home() / "sessions"))

    @property
    def sessions_dir(self) -> Path:
        return self.root

    @sessions_dir.setter
    def sessions_dir(self, value) -> None:
        self.root = Path(value)

    def blank_agg(self) -> dict:
        return blank_agg()

    def fold(self, agg: dict, obj: dict, events: Optional[list]) -> None:
        fold_line(agg, obj, events)

    def build_record(self, path: Path, agg: dict) -> AgentRecord:
        return self._record(path, agg)

    # -- record building ---------------------------------------------------
    def _record(self, path: Path, agg: dict) -> AgentRecord:
        session_id = agg.get("session_id") or path.stem
        cwd = agg.get("cwd")
        last_ts = max(
            float(agg.get("_mtime") or 0.0),
            float(agg.get("last_ts") or 0.0),
        ) or None

        source = agg.get("source") or ""
        label = session_id[:8] if len(session_id) > 8 else session_id
        if source:
            label = f"{label} ({source})"

        rec = AgentRecord(
            key=f"{self.kind}:{session_id}",
            kind=self.kind,
            label=label,
            session_id=session_id,
            cwd=cwd,
            project=Path(cwd).name if cwd else None,
            model=agg.get("model"),
            effort=agg.get("effort"),
            version=agg.get("cli_version"),
            permission_mode=agg.get("approval_policy"),
            tokens=TokenUsage.from_dict(agg.get("tokens") or {}),
            cost_usd=float(agg.get("cost_usd") or 0.0),
            last_context_tokens=int(agg.get("last_context") or 0),
            turns=int(agg.get("prompts") or 0),
            tool_calls=int(agg.get("tool_calls") or 0),
            started_at=agg.get("first_ts"),
            last_activity=last_ts,
            source_path=str(path),
        )
        rec.context_window = int(agg.get("context_window") or 0)
        rec.credits = float(agg.get("credits") or 0.0)
        rec.state, rec.state_detail = self._state_for(agg, rec)
        if agg.get("unknown_model"):
            rec.note = f"no published rate for {agg.get('model')}; cost excludes it"
        return rec

    def _state_for(self, agg: dict, rec: AgentRecord) -> tuple[AgentState, str]:
        last = agg.get("last_kind")
        idle = rec.idle_seconds
        open_calls = agg.get("open_calls") or {}

        if open_calls:
            detail = ", ".join(sorted(set(open_calls.values()))) or "tool"
            if idle > STALL_SECONDS:
                return AgentState.IDLE, f"{detail} (stalled)"
            return AgentState.TOOL, detail
        if last == "task_complete":
            return AgentState.WAITING_INPUT, "turn complete"
        if last == "aborted":
            return AgentState.WAITING_INPUT, "turn aborted"
        if last == "error":
            return AgentState.WAITING_INPUT, "errored"
        if last in ("prompt", "assistant", "task_started", "tool_call", "tool_result"):
            if idle > STALL_SECONDS:
                return AgentState.IDLE, "no response yet"
            return AgentState.THINKING, "generating"
        return AgentState.UNKNOWN, ""
