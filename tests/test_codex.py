"""Codex rollout parsing: cumulative usage deltas, cost, and state."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import (
    CODEX_CWD,
    CODEX_SESSION,
    append_entries,
    cx_call,
    cx_call_output,
    cx_event,
    cx_session_meta,
    cx_token_count,
    cx_turn_context,
    write_transcript,
)

from observer.collectors.codex import CodexCollector, blank_agg, fold_line
from observer.models import AgentState, TokenUsage
from observer.pricing import CODEX_CREDIT_RATES, CODEX_CREDITS_PER_USD


def rollout(root: Path, name: str = "rollout-a") -> Path:
    return root / "sessions" / "2026" / "08" / "26" / f"{name}.jsonl"


def collector(store, root: Path) -> CodexCollector:
    return CodexCollector(store, sessions_dir=root / "sessions")


def opening(model: str = "gpt-5.3-codex") -> list[dict]:
    return [cx_session_meta(), cx_turn_context(model=model)]


# -- usage accounting ---------------------------------------------------------
def test_cumulative_readings_are_folded_as_deltas():
    """``total_token_usage`` is cumulative for the session. Summing the readings
    instead of differencing them would multiply usage by the number of turns."""
    agg = blank_agg()
    for e in opening():
        fold_line(agg, e)
    fold_line(agg, cx_token_count(input_tokens=1000, cached=400, output=100))
    fold_line(agg, cx_token_count(input_tokens=2500, cached=1200, output=260))

    u = TokenUsage.from_dict(agg["tokens"])
    # Final cumulative reading is the session total, not 3500/1600/360.
    assert u.cache_read == 1200
    assert u.input == 2500 - 1200
    assert u.output == 260
    assert u.total == 2500 + 260


def test_token_total_reproduces_codex_total_tokens():
    """input_tokens includes cached, and total = input + output. Bucketing must
    not count the cached part twice."""
    agg = blank_agg()
    for e in opening():
        fold_line(agg, e)
    fold_line(agg, cx_token_count(input_tokens=19_062, cached=9_984, output=227,
                                  reasoning=61))
    u = TokenUsage.from_dict(agg["tokens"])
    assert u.total == 19_062 + 227          # Codex's own total_tokens
    assert u.input + u.cache_read == 19_062
    assert u.thinking == 61                 # reported, not billed separately


def test_reasoning_tokens_are_not_billed_twice():
    a, b = blank_agg(), blank_agg()
    for e in opening():
        fold_line(a, e)
        fold_line(b, e)
    fold_line(a, cx_token_count(input_tokens=1000, cached=0, output=500, reasoning=400))
    fold_line(b, cx_token_count(input_tokens=1000, cached=0, output=500, reasoning=0))
    assert a["cost_usd"] == pytest.approx(b["cost_usd"])


def test_cost_and_credits_match_the_workspace_rate_table():
    agg = blank_agg()
    for e in opening("gpt-5.3-codex"):
        fold_line(agg, e)
    fold_line(agg, cx_token_count(input_tokens=1_000_000, cached=400_000, output=100_000))

    rate_in, rate_cached, rate_out = CODEX_CREDIT_RATES["gpt-5.3-codex"]
    expected_credits = (
        600_000 / 1e6 * rate_in + 400_000 / 1e6 * rate_cached + 100_000 / 1e6 * rate_out
    )
    assert agg["credits"] == pytest.approx(expected_credits)
    assert agg["cost_usd"] == pytest.approx(expected_credits / CODEX_CREDITS_PER_USD)


def test_unpriced_model_is_flagged_and_costs_nothing():
    """gpt-5.6-* is newer than the workspace rate table; never invent a rate."""
    agg = blank_agg()
    for e in opening("gpt-5.6-luna"):
        fold_line(agg, e)
    fold_line(agg, cx_token_count(input_tokens=500_000, cached=0, output=50_000))
    assert agg["unknown_model"] is True
    assert agg["cost_usd"] == 0.0
    assert agg["credits"] == 0.0
    assert TokenUsage.from_dict(agg["tokens"]).total > 0      # tokens still counted


def test_model_switch_attributes_usage_to_the_current_model():
    agg = blank_agg()
    fold_line(agg, cx_session_meta())
    fold_line(agg, cx_turn_context(model="gpt-5.3-codex"))
    fold_line(agg, cx_token_count(input_tokens=1000, cached=0, output=100))
    fold_line(agg, cx_turn_context(model="gpt-5.5"))
    fold_line(agg, cx_token_count(input_tokens=3000, cached=0, output=300))

    assert set(agg["by_model"]) == {"gpt-5.3-codex", "gpt-5.5"}
    assert TokenUsage.from_dict(agg["by_model"]["gpt-5.3-codex"]).output == 100
    assert TokenUsage.from_dict(agg["by_model"]["gpt-5.5"]).output == 200


def test_counter_going_backwards_does_not_produce_negative_usage():
    """A compaction or rollback can reset the cumulative counter."""
    agg = blank_agg()
    for e in opening():
        fold_line(agg, e)
    fold_line(agg, cx_token_count(input_tokens=5000, cached=0, output=500))
    before = TokenUsage.from_dict(agg["tokens"]).total
    fold_line(agg, cx_token_count(input_tokens=100, cached=0, output=10))   # reset
    after = TokenUsage.from_dict(agg["tokens"])
    assert after.total == before
    assert all(v >= 0 for v in after.as_dict().values())
    # The reset reading becomes the new baseline, so growth resumes from it.
    fold_line(agg, cx_token_count(input_tokens=300, cached=0, output=30))
    assert TokenUsage.from_dict(agg["tokens"]).total == before + 200 + 20


def test_session_meta_context_window_may_be_a_dict():
    """Regression: on session_meta this key is an identifier
    (``{"window_id": ...}``), not the token count -- coercing it raised."""
    agg = blank_agg()
    fold_line(agg, cx_session_meta(context_window={"window_id": "abc"}))
    assert agg["context_window"] == 0
    fold_line(agg, cx_turn_context())
    fold_line(agg, cx_token_count(input_tokens=10, cached=0, output=1, window=258_400))
    assert agg["context_window"] == 258_400        # this one is the real window


def test_numeric_context_window_on_session_meta_is_accepted():
    agg = blank_agg()
    fold_line(agg, cx_session_meta(context_window=272_000))
    assert agg["context_window"] == 272_000


# -- metadata & counts --------------------------------------------------------
def test_metadata_is_captured(store, tmp_path):
    path = write_transcript(rollout(tmp_path), [
        cx_session_meta(), cx_turn_context(model="gpt-5.4", effort="xhigh"),
        cx_event("user_message", message="hi"),
        cx_token_count(input_tokens=100, cached=0, output=10),
        cx_event("task_complete", turn_id="t1"),
    ])
    rec = collector(store, tmp_path).refresh_record(path)
    assert rec.kind == "codex"
    assert rec.session_id == CODEX_SESSION
    assert rec.cwd == CODEX_CWD
    assert rec.model == "gpt-5.4"
    assert rec.effort == "xhigh"
    assert rec.version == "0.149.0"
    assert rec.permission_mode == "on-request"
    assert rec.turns == 1
    assert rec.context_window == 258_400


def test_tool_calls_are_counted_by_name():
    agg = blank_agg()
    for e in opening():
        fold_line(agg, e)
    fold_line(agg, cx_call("shell_command", "c1"))
    fold_line(agg, cx_call_output("c1"))
    fold_line(agg, cx_call("apply_patch", "c2"))
    fold_line(agg, cx_call_output("c2"))
    fold_line(agg, cx_call("exec", "c3", custom=True))
    fold_line(agg, cx_call_output("c3", custom=True))
    assert agg["tool_calls"] == 3
    assert agg["tool_hist"] == {"shell_command": 1, "apply_patch": 1, "exec": 1}


# -- state machine ------------------------------------------------------------
def test_open_tool_call_reports_tool_state(store, tmp_path):
    path = write_transcript(rollout(tmp_path), [
        *opening(), cx_event("task_started", turn_id="t1"), cx_call("shell_command", "c1"),
    ])
    rec = collector(store, tmp_path).refresh_record(path)
    assert rec.state is AgentState.TOOL
    assert "shell_command" in rec.state_detail


def test_tool_output_closes_the_call(store, tmp_path):
    path = write_transcript(rollout(tmp_path), [
        *opening(), cx_call("shell_command", "c1"), cx_call_output("c1"),
    ])
    rec = collector(store, tmp_path).refresh_record(path)
    assert rec.state is AgentState.THINKING


def test_task_complete_is_waiting(store, tmp_path):
    path = write_transcript(rollout(tmp_path), [
        *opening(), cx_event("task_started", turn_id="t1"),
        cx_event("task_complete", turn_id="t1"),
    ])
    rec = collector(store, tmp_path).refresh_record(path)
    assert rec.state is AgentState.WAITING_INPUT
    assert rec.state_detail == "turn complete"


def test_task_complete_clears_outstanding_calls(store, tmp_path):
    """A finished turn cannot still be inside a tool call."""
    path = write_transcript(rollout(tmp_path), [
        *opening(), cx_call("shell_command", "c1"),
        cx_event("task_complete", turn_id="t1"),
    ])
    rec = collector(store, tmp_path).refresh_record(path)
    assert rec.state is AgentState.WAITING_INPUT


def test_turn_aborted_and_error_states(store, tmp_path):
    aborted = write_transcript(rollout(tmp_path, "a"), [
        *opening(), cx_call("shell_command", "c1"), cx_event("turn_aborted"),
    ])
    errored = write_transcript(rollout(tmp_path, "b"), [
        *opening(), cx_event("error", message="boom"),
    ])
    col = collector(store, tmp_path)
    a = col.refresh_record(aborted)
    b = col.refresh_record(errored)
    assert a.state is AgentState.WAITING_INPUT and a.state_detail == "turn aborted"
    assert b.state is AgentState.WAITING_INPUT and b.state_detail == "errored"


def test_stalled_tool_call_reports_idle(store, tmp_path, monkeypatch):
    from observer.collectors import codex as cx

    monkeypatch.setattr(cx, "STALL_SECONDS", 0.0)
    path = write_transcript(rollout(tmp_path), [*opening(), cx_call("shell_command", "c1")])
    rec = collector(store, tmp_path).refresh_record(path)
    assert rec.state is AgentState.IDLE
    assert "stalled" in rec.state_detail


# -- incremental parsing ------------------------------------------------------
def test_incremental_parse_matches_full_parse(store, tmp_path):
    entries = list(opening())
    running_in = running_out = 0
    for i in range(25):
        running_in += 1000
        running_out += 120
        entries += [
            cx_event("user_message", at=i, message="go"),
            cx_call("shell_command", f"c{i}", at=i),
            cx_call_output(f"c{i}", at=i),
            cx_token_count(input_tokens=running_in, cached=running_in // 2,
                           output=running_out, at=i),
            cx_event("task_complete", at=i, turn_id=f"t{i}"),
        ]
    path = write_transcript(rollout(tmp_path), entries)

    truth = blank_agg()
    for line in path.read_text(encoding="utf-8").splitlines():
        fold_line(truth, json.loads(line))

    agg = collector(store, tmp_path).refresh_file(path)
    assert agg["tokens"] == truth["tokens"]
    assert agg["cost_usd"] == pytest.approx(truth["cost_usd"])
    assert agg["tool_calls"] == truth["tool_calls"]
    assert agg["prompts"] == truth["prompts"]


def test_repeated_polls_do_not_double_count(store, tmp_path):
    path = write_transcript(rollout(tmp_path), [
        *opening(), cx_token_count(input_tokens=5000, cached=2000, output=400),
    ])
    col = collector(store, tmp_path)
    first = TokenUsage.from_dict(col.refresh_file(path)["tokens"]).total
    for _ in range(5):
        assert TokenUsage.from_dict(col.refresh_file(path)["tokens"]).total == first


def test_appended_turns_are_picked_up(store, tmp_path):
    path = write_transcript(rollout(tmp_path), [
        *opening(), cx_token_count(input_tokens=1000, cached=0, output=100),
    ])
    col = collector(store, tmp_path)
    before = TokenUsage.from_dict(col.refresh_file(path)["tokens"]).total
    append_entries(path, [cx_token_count(input_tokens=1500, cached=0, output=150)])
    after = TokenUsage.from_dict(col.refresh_file(path)["tokens"]).total
    assert after == before + 500 + 50


def test_cache_survives_a_new_collector(store, tmp_path):
    """The cumulative baseline must be restored from the cache, or the next
    delta would be measured against zero and re-count the whole session."""
    path = write_transcript(rollout(tmp_path), [
        *opening(), cx_token_count(input_tokens=4000, cached=1000, output=300),
    ])
    first = collector(store, tmp_path)
    expected = TokenUsage.from_dict(first.refresh_file(path)["tokens"]).total

    second = collector(store, tmp_path)          # stands in for a relaunch
    agg = second.refresh_file(path)
    assert TokenUsage.from_dict(agg["tokens"]).total == expected

    append_entries(path, [cx_token_count(input_tokens=4200, cached=1000, output=320)])
    agg = second.refresh_file(path)
    assert TokenUsage.from_dict(agg["tokens"]).total == expected + 200 + 20


def test_partial_trailing_line_is_not_consumed(store, tmp_path):
    path = write_transcript(
        rollout(tmp_path),
        [*opening(), cx_token_count(input_tokens=1000, cached=0, output=100)],
        partial_tail='{"type":"event_msg","payload":{"type":"token_count"',
    )
    agg = collector(store, tmp_path).refresh_file(path)
    assert agg["_offset"] < agg["_size"]
    assert TokenUsage.from_dict(agg["tokens"]).total == 1100


def test_discovery_finds_nested_date_directories(store, tmp_path):
    write_transcript(rollout(tmp_path, "one"), [*opening()])
    write_transcript(tmp_path / "sessions" / "2026" / "07" / "01" / "two.jsonl", [*opening()])
    found = {p.stem for p in collector(store, tmp_path).transcript_files()}
    assert found == {"one", "two"}


def test_missing_sessions_dir_is_not_an_error(store, tmp_path):
    col = CodexCollector(store, sessions_dir=tmp_path / "nope")
    assert col.scan() == []
    assert col.last_error is None
