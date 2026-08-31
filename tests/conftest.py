"""Shared fixtures and synthetic transcript builders."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from observer.index_store import IndexStore

SESSION = "11111111-2222-3333-4444-555555555555"


@pytest.fixture
def store(tmp_path: Path) -> IndexStore:
    s = IndexStore(tmp_path / "index.db")
    yield s
    s.close()


def ts(offset_seconds: float = 0.0) -> str:
    when = datetime.now(timezone.utc) + timedelta(seconds=offset_seconds)
    return when.isoformat().replace("+00:00", "Z")


def assistant(
    *,
    model: str = "claude-opus-5",
    stop: str = "end_turn",
    tools: tuple[str, ...] = (),
    inp: int = 10,
    out: int = 100,
    cache_read: int = 0,
    cache_5m: int = 0,
    cache_1h: int = 0,
    thinking: int = 0,
    effort: str = "high",
    at: float = 0.0,
    speed: str = "standard",
    session: str = SESSION,
    cwd: str = r"C:\work\proj",
) -> dict:
    content: list[dict] = []
    for name in tools:
        content.append({"type": "tool_use", "name": name, "id": f"t_{name}", "input": {}})
    return {
        "type": "assistant",
        "timestamp": ts(at),
        "sessionId": session,
        "cwd": cwd,
        "gitBranch": "main",
        "version": "2.1.248",
        "effort": effort,
        "message": {
            "model": model,
            "role": "assistant",
            "content": content,
            "stop_reason": stop,
            "usage": {
                "input_tokens": inp,
                "output_tokens": out,
                "cache_read_input_tokens": cache_read,
                "cache_creation_input_tokens": cache_5m + cache_1h,
                "cache_creation": {
                    "ephemeral_5m_input_tokens": cache_5m,
                    "ephemeral_1h_input_tokens": cache_1h,
                },
                "output_tokens_details": {"thinking_tokens": thinking},
                "server_tool_use": {"web_search_requests": 0, "web_fetch_requests": 0},
                "speed": speed,
            },
        },
    }


def user_prompt(at: float = 0.0, session: str = SESSION, cwd: str = r"C:\work\proj") -> dict:
    return {
        "type": "user",
        "timestamp": ts(at),
        "sessionId": session,
        "cwd": cwd,
        "origin": {"kind": "human"},
        "promptSource": "typed",
        "message": {"role": "user", "content": "do the thing"},
    }


def tool_result(at: float = 0.0, session: str = SESSION, cwd: str = r"C:\work\proj") -> dict:
    return {
        "type": "user",
        "timestamp": ts(at),
        "sessionId": session,
        "cwd": cwd,
        "toolUseResult": {"stdout": "ok"},
        "message": {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": "t_Bash", "content": "ok"}],
        },
    }


def turn_duration(ms: int, at: float = 0.0, session: str = SESSION) -> dict:
    return {
        "type": "system",
        "subtype": "turn_duration",
        "durationMs": ms,
        "timestamp": ts(at),
        "sessionId": session,
    }


def write_transcript(path: Path, entries: list[dict], *, partial_tail: str = "") -> Path:
    """Write entries as JSONL, optionally leaving an unterminated final line."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        for e in entries:
            fh.write(json.dumps(e, ensure_ascii=False) + "\n")
        if partial_tail:
            fh.write(partial_tail)          # no trailing newline: mid-write
    return path


def append_entries(path: Path, entries: list[dict]) -> None:
    with open(path, "a", encoding="utf-8", newline="") as fh:
        for e in entries:
            fh.write(json.dumps(e, ensure_ascii=False) + "\n")


class FakeProc:
    """Stand-in for collectors.processes.ProcInfo."""

    def __init__(self, pid: int, cwd: str | None, kind: str = "claude-code",
                 create_time: float = 1000.0, cpu: float = 5.0, rss: float = 100.0,
                 name: str = "claude.exe", label: str = "Claude Code"):
        from observer.models import ResourceSample

        self.pid = pid
        self.cwd = cwd
        self.kind = kind
        self.name = name
        self.label = label
        self.create_time = create_time
        self.cmdline = name
        self.children: list[int] = []
        self.sample = ResourceSample(cpu_percent=cpu, rss_mb=rss, threads=10, proc_count=1)


# ---------------------------------------------------------------- Codex builders
CODEX_SESSION = "01a03c5c-9269-79c2-8efe-2c98d174f036"
CODEX_CWD = r"D:\work\proj"


def cx_session_meta(*, session: str = CODEX_SESSION, cwd: str = CODEX_CWD,
                    at: float = 0.0, context_window=None, source: str = "vscode") -> dict:
    payload = {
        "id": session,
        "timestamp": ts(at),
        "cwd": cwd,
        "originator": "codex_vscode",
        "cli_version": "0.149.0",
        "source": source,
        "model_provider": "openai",
    }
    if context_window is not None:
        payload["context_window"] = context_window
    return {"timestamp": ts(at), "type": "session_meta", "payload": payload}


def cx_turn_context(*, model: str = "gpt-5.3-codex", effort: str = "high",
                    cwd: str = CODEX_CWD, at: float = 0.0) -> dict:
    return {
        "timestamp": ts(at),
        "type": "turn_context",
        "payload": {
            "turn_id": "t1", "cwd": cwd, "model": model, "effort": effort,
            "approval_policy": "on-request",
        },
    }


def cx_token_count(*, input_tokens: int, cached: int, output: int, reasoning: int = 0,
                   cache_write: int = 0, window: int = 258_400, at: float = 0.0) -> dict:
    """A cumulative usage reading, as Codex emits it."""
    total = {
        "input_tokens": input_tokens,
        "cached_input_tokens": cached,
        "cache_write_input_tokens": cache_write,
        "output_tokens": output,
        "reasoning_output_tokens": reasoning,
        "total_tokens": input_tokens + output,
    }
    return {
        "timestamp": ts(at),
        "type": "event_msg",
        "payload": {
            "type": "token_count",
            "info": {
                "total_token_usage": total,
                "last_token_usage": dict(total),
                "model_context_window": window,
            },
        },
    }


def cx_event(ptype: str, at: float = 0.0, **payload) -> dict:
    payload["type"] = ptype
    return {"timestamp": ts(at), "type": "event_msg", "payload": payload}


def cx_call(name: str = "shell_command", call_id: str = "call_1", at: float = 0.0,
            custom: bool = False) -> dict:
    return {
        "timestamp": ts(at),
        "type": "response_item",
        "payload": {
            "type": "custom_tool_call" if custom else "function_call",
            "name": name,
            "call_id": call_id,
        },
    }


def cx_call_output(call_id: str = "call_1", at: float = 0.0, custom: bool = False) -> dict:
    return {
        "timestamp": ts(at),
        "type": "response_item",
        "payload": {
            "type": "custom_tool_call_output" if custom else "function_call_output",
            "call_id": call_id,
            "output": "ok",
        },
    }
