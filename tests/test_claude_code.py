"""Transcript parsing, incremental correctness, and the state machine."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import (
    SESSION,
    append_entries,
    assistant,
    tool_result,
    turn_duration,
    user_prompt,
    write_transcript,
)

from observer.collectors import claude_code as cc
from observer.collectors.claude_code import ClaudeCodeCollector, blank_agg, fold_line
from observer.models import AgentState, TokenUsage


def project_dir(root: Path) -> Path:
    return root / "projects" / "C--work-proj"


def session_path(root: Path) -> Path:
    return project_dir(root) / f"{SESSION}.jsonl"


def subagent_path(root: Path) -> Path:
    return project_dir(root) / SESSION / "subagents" / "agent-abc123.jsonl"


def collector(store, root: Path) -> ClaudeCodeCollector:
    return ClaudeCodeCollector(store, projects_dir=root / "projects")


# -- aggregation --------------------------------------------------------------
def test_fold_line_accumulates_usage_and_metadata():
    agg = blank_agg()
    fold_line(agg, user_prompt())
    fold_line(agg, assistant(tools=("Bash",), stop="tool_use", out=50, cache_read=900))
    fold_line(agg, tool_result())
    fold_line(agg, assistant(out=70, cache_read=1000))
    fold_line(agg, turn_duration(4200))

    tokens = TokenUsage.from_dict(agg["tokens"])
    assert agg["prompts"] == 1
    assert agg["assistant_msgs"] == 2
    assert agg["tool_calls"] == 1
    assert agg["tool_hist"] == {"Bash": 1}
    assert tokens.output == 120
    assert tokens.cache_read == 1900
    assert agg["total_turn_ms"] == 4200
    assert agg["cwd"] == r"C:\work\proj"
    assert agg["git_branch"] == "main"
    assert agg["effort"] == "high"
    assert agg["cost_usd"] > 0


def test_unsplit_cache_creation_falls_back_to_the_cheaper_bucket():
    """Older responses omit the 5m/1h split; under-report rather than over-report."""
    entry = assistant(cache_5m=0, cache_1h=0)
    entry["message"]["usage"]["cache_creation_input_tokens"] = 5000
    del entry["message"]["usage"]["cache_creation"]
    agg = blank_agg()
    fold_line(agg, entry)
    tokens = TokenUsage.from_dict(agg["tokens"])
    assert tokens.cache_write_5m == 5000
    assert tokens.cache_write_1h == 0


def test_by_model_and_by_hour_are_tracked():
    agg = blank_agg()
    fold_line(agg, assistant(model="claude-opus-5", out=100))
    fold_line(agg, assistant(model="claude-sonnet-5", out=200))
    assert set(agg["by_model"]) == {"claude-opus-5", "claude-sonnet-5"}
    assert TokenUsage.from_dict(agg["by_model"]["claude-sonnet-5"]).output == 200
    assert sum(v[0] for v in agg["by_hour"].values()) == TokenUsage.from_dict(
        agg["tokens"]).total


# -- incremental parsing ------------------------------------------------------
def test_incremental_parse_matches_full_parse(store, tmp_path):
    entries = []
    for i in range(30):
        entries += [user_prompt(at=i), assistant(out=10 + i, cache_read=100 * i)]
    path = write_transcript(session_path(tmp_path), entries)

    truth = blank_agg()
    for line in path.read_text(encoding="utf-8").splitlines():
        fold_line(truth, json.loads(line))

    col = collector(store, tmp_path)
    agg = col.refresh_file(path)
    assert agg["tokens"] == truth["tokens"]
    assert agg["prompts"] == truth["prompts"]
    assert agg["cost_usd"] == pytest.approx(truth["cost_usd"])


def test_repeated_polls_do_not_double_count(store, tmp_path):
    """The offset bug this guards against inflated every total on every poll."""
    path = write_transcript(session_path(tmp_path),
                            [user_prompt(), assistant(out=100, cache_read=5000)])
    col = collector(store, tmp_path)
    first = TokenUsage.from_dict(col.refresh_file(path)["tokens"]).total
    for _ in range(5):
        again = TokenUsage.from_dict(col.refresh_file(path)["tokens"]).total
        assert again == first


def test_appended_entries_are_picked_up(store, tmp_path):
    path = write_transcript(session_path(tmp_path), [user_prompt(), assistant(out=100)])
    col = collector(store, tmp_path)
    before = TokenUsage.from_dict(col.refresh_file(path)["tokens"]).total
    append_entries(path, [assistant(out=250)])
    after = TokenUsage.from_dict(col.refresh_file(path)["tokens"]).total
    assert after == before + 250 + 10       # +output +input


def test_partial_trailing_line_is_not_consumed(store, tmp_path):
    """A transcript caught mid-write must not yield a half-parsed entry."""
    path = write_transcript(
        session_path(tmp_path),
        [user_prompt(), assistant(out=100)],
        partial_tail='{"type":"assistant","message":{"model":"claude-opus-5"',
    )
    col = collector(store, tmp_path)
    agg = col.refresh_file(path)
    assert agg["assistant_msgs"] == 1
    assert agg["_offset"] < agg["_size"]           # tail deliberately left unread

    # Completing the line makes it count, exactly once.
    with open(path, "a", encoding="utf-8", newline="") as fh:
        fh.write(',"usage":{"output_tokens":42},"stop_reason":"end_turn"},'
                 '"timestamp":null,"sessionId":"' + SESSION + '"}\n')
    agg = col.refresh_file(path)
    assert agg["assistant_msgs"] == 2
    assert TokenUsage.from_dict(agg["tokens"]).output == 142


def test_truncated_file_is_reindexed_from_scratch(store, tmp_path):
    path = write_transcript(session_path(tmp_path),
                            [user_prompt(), assistant(out=100), assistant(out=100)])
    col = collector(store, tmp_path)
    assert TokenUsage.from_dict(col.refresh_file(path)["tokens"]).output == 200

    write_transcript(session_path(tmp_path), [assistant(out=7)])      # rotated, shorter
    agg = col.refresh_file(path)
    assert TokenUsage.from_dict(agg["tokens"]).output == 7


def test_cache_survives_a_new_collector(store, tmp_path):
    path = write_transcript(session_path(tmp_path), [user_prompt(), assistant(out=123)])
    first = collector(store, tmp_path)
    expected = TokenUsage.from_dict(first.refresh_file(path)["tokens"]).total

    # A fresh collector sharing the store stands in for an app relaunch.
    second = collector(store, tmp_path)
    assert TokenUsage.from_dict(second.refresh_file(path)["tokens"]).total == expected


def test_chunk_limit_catches_up_across_polls(store, tmp_path, monkeypatch):
    """Large appends are read in bounded chunks; totals must still converge."""
    entries = [assistant(out=10) for _ in range(200)]
    path = write_transcript(session_path(tmp_path), entries)
    monkeypatch.setattr(cc, "MAX_CHUNK_BYTES", 2048)

    col = collector(store, tmp_path)
    seen = set()
    for _ in range(200):
        agg = col.refresh_file(path)
        total = TokenUsage.from_dict(agg["tokens"]).total
        if total in seen and agg["_offset"] == agg["_size"]:
            break
        seen.add(total)
    assert agg["_offset"] == agg["_size"]
    assert agg["assistant_msgs"] == 200


# -- state machine ------------------------------------------------------------
def test_state_tool_use(store, tmp_path):
    path = write_transcript(session_path(tmp_path),
                            [user_prompt(), assistant(stop="tool_use", tools=("Bash", "Read"))])
    rec = collector(store, tmp_path).refresh_record(path)
    assert rec.state is AgentState.TOOL
    assert "Bash" in rec.state_detail and "Read" in rec.state_detail


def test_state_waiting_after_end_turn(store, tmp_path):
    path = write_transcript(session_path(tmp_path), [user_prompt(), assistant(stop="end_turn")])
    rec = collector(store, tmp_path).refresh_record(path)
    assert rec.state is AgentState.WAITING_INPUT


def test_state_thinking_after_prompt(store, tmp_path):
    path = write_transcript(session_path(tmp_path), [user_prompt()])
    rec = collector(store, tmp_path).refresh_record(path)
    assert rec.state is AgentState.THINKING


def test_state_blocked_on_tool_denial(store, tmp_path):
    denial = {"type": "user", "toolDenialKind": "user_reject", "sessionId": SESSION,
              "timestamp": None, "cwd": r"C:\work\proj",
              "message": {"role": "user", "content": "no"}}
    path = write_transcript(session_path(tmp_path),
                            [user_prompt(), assistant(stop="tool_use", tools=("Bash",)), denial])
    rec = collector(store, tmp_path).refresh_record(path)
    assert rec.state is AgentState.BLOCKED


def test_stalled_tool_call_reports_idle(store, tmp_path, monkeypatch):
    monkeypatch.setattr(cc, "STALL_SECONDS", 0.0)
    path = write_transcript(session_path(tmp_path),
                            [user_prompt(), assistant(stop="tool_use", tools=("Bash",))])
    rec = collector(store, tmp_path).refresh_record(path)
    assert rec.state is AgentState.IDLE
    assert "stalled" in rec.state_detail


def test_finished_subagent_is_ended_not_waiting(store, tmp_path):
    """A subagent never waits on a human: end_turn means it returned.

    Without this, every completed subagent of a live session was counted as a
    live agent -- 32 'live' agents on a machine running 3.
    """
    path = write_transcript(subagent_path(tmp_path), [user_prompt(), assistant(stop="end_turn")])
    rec = collector(store, tmp_path).refresh_record(path)
    assert rec.kind == "claude-subagent"
    assert rec.state is AgentState.ENDED
    assert rec.state_detail == "returned"
    assert rec.parent_key == f"claude-code:{SESSION}"


def test_working_subagent_still_reports_tool(store, tmp_path):
    path = write_transcript(subagent_path(tmp_path),
                            [user_prompt(), assistant(stop="tool_use", tools=("Grep",))])
    rec = collector(store, tmp_path).refresh_record(path)
    assert rec.state is AgentState.TOOL


def test_unknown_model_is_flagged(store, tmp_path):
    path = write_transcript(session_path(tmp_path), [assistant(model="<synthetic>")])
    rec = collector(store, tmp_path).refresh_record(path)
    assert rec.cost_usd == 0.0
    assert "price table" in rec.note


# -- discovery ----------------------------------------------------------------
def test_transcript_discovery_finds_subagents_and_skips_memory(store, tmp_path):
    write_transcript(session_path(tmp_path), [assistant()])
    write_transcript(subagent_path(tmp_path), [assistant()])
    memo = project_dir(tmp_path) / "memory" / "note.jsonl"
    write_transcript(memo, [assistant()])

    found = {p.name for p in collector(store, tmp_path).transcript_files()}
    assert f"{SESSION}.jsonl" in found
    assert "agent-abc123.jsonl" in found
    assert "note.jsonl" not in found


def test_scan_returns_a_record_per_transcript(store, tmp_path):
    write_transcript(session_path(tmp_path), [user_prompt(), assistant()])
    write_transcript(subagent_path(tmp_path), [user_prompt(), assistant()])
    recs = collector(store, tmp_path).scan()
    assert {r.kind for r in recs} == {"claude-code", "claude-subagent"}
    assert all(r.cwd == r"C:\work\proj" for r in recs)


def test_denial_marker_survives_the_user_branch(store, tmp_path):
    """A denial is a 'user' entry, so the marker must be applied after the type
    dispatch -- otherwise it is overwritten and the agent never reads blocked."""
    agg = blank_agg()
    fold_line(agg, user_prompt())
    fold_line(agg, assistant(stop="tool_use", tools=("Bash",)))
    fold_line(agg, {"type": "user", "toolDenialKind": "user_reject",
                    "sessionId": SESSION, "timestamp": None,
                    "message": {"role": "user", "content": "no"}})
    assert agg["last_kind"] == "denial"
    assert agg["denials"] == 1
    # The denial is not a human turn.
    assert agg["prompts"] == 1
