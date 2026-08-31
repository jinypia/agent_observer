"""Engine-level behaviour: the cold-start budget and the index cache."""
from __future__ import annotations

import time
from pathlib import Path

from conftest import (append_entries, assistant, tool_result, user_prompt,
                      write_transcript)

from observer.config import Config
from observer.engine import Engine
from observer.index_store import IndexStore


def make_tree(root: Path, sessions: int = 25, entries_each: int = 40) -> Path:
    projects = root / "projects"
    for s in range(sessions):
        path = projects / f"C--work-p{s}" / f"session-{s}.jsonl"
        body = []
        for i in range(entries_each):
            body += [user_prompt(at=i, session=f"session-{s}"),
                     assistant(out=10, session=f"session-{s}")]
        write_transcript(path, body)
    return projects


def build(root: Path, store: IndexStore, **cfg_kwargs) -> Engine:
    cfg = Config(**cfg_kwargs)
    engine = Engine(cfg, store=store)
    engine.claude.projects_dir = root / "projects"
    # Point Codex at an empty temp dir too: both sources are always collected
    # now, and a test must not read the developer's real session history.
    engine.codex.sessions_dir = root / "codex-sessions"
    # Process scanning is the OS's business, not this test's.
    engine.procs.scan = lambda: []
    engine.procs.system_sample = lambda: {}
    return engine


def test_cold_budget_bounds_the_parse_not_the_worklist(tmp_path, store):
    """The original bug: the deadline was checked while building the file list,
    so the first poll parsed everything anyway."""
    make_tree(tmp_path, sessions=30, entries_each=60)
    engine = build(tmp_path, store, cold_budget_seconds=0.1)

    first = engine.poll()
    assert engine.pending_files > 0, "a tiny budget must defer some files"
    assert first.indexing is True

    # Repeated polls drain the backlog and then stop reporting progress.
    for _ in range(60):
        snap = engine.poll()
        if engine.pending_files == 0:
            break
    assert engine.pending_files == 0
    assert snap.indexing is False
    assert snap.totals.total_agents == 30


def test_totals_stabilise_and_do_not_drift(tmp_path, store):
    make_tree(tmp_path, sessions=6, entries_each=20)
    engine = build(tmp_path, store, cold_budget_seconds=30.0)

    first = engine.poll()
    assert engine.pending_files == 0
    baseline = first.totals.tokens_all_time
    assert baseline > 0
    for _ in range(4):
        snap = engine.poll()
        assert snap.totals.tokens_all_time == baseline
        assert snap.totals.cost_all_time == first.totals.cost_all_time


def test_second_run_reuses_the_cache(tmp_path, store):
    make_tree(tmp_path, sessions=8, entries_each=30)
    first = build(tmp_path, store, cold_budget_seconds=30.0)
    expected = first.poll().totals.tokens_all_time

    # A brand new Engine over the same store stands in for an app relaunch.
    second = build(tmp_path, store, cold_budget_seconds=30.0)
    t0 = time.time()
    snap = second.poll()
    warm_seconds = time.time() - t0
    assert snap.totals.tokens_all_time == expected
    assert warm_seconds < 5.0


def test_breakdowns_are_consistent_with_totals(tmp_path, store):
    make_tree(tmp_path, sessions=5, entries_each=10)
    engine = build(tmp_path, store, cold_budget_seconds=30.0)
    snap = engine.poll()

    models = engine.model_breakdown()
    assert sum(v["tokens"] for v in models.values()) == snap.totals.tokens_all_time

    hourly = engine.merged_hourly()
    assert sum(v[0] for v in hourly.values()) == snap.totals.tokens_all_time

    projects = engine.project_breakdown(snap.agents)
    assert sum(v["tokens"] for v in projects.values()) == snap.totals.tokens_all_time


def test_ollama_is_off_by_default(tmp_path, store):
    """Ollama polls a network endpoint, so it stays opt-in."""
    engine = build(tmp_path, store)
    assert engine.config.enable_ollama is False

    called = {"ollama": False}
    engine.ollama.scan = lambda: called.__setitem__("ollama", True) or []
    engine.poll()
    assert called == {"ollama": False}


def test_enabling_ollama_includes_its_rows(tmp_path, store):
    engine = build(tmp_path, store)
    engine.config.enable_ollama = True
    from observer.models import AgentRecord

    engine.ollama.scan = lambda: [
        AgentRecord(key="ollama-model:x", kind="ollama-model", label="x")
    ]
    snap = engine.poll()
    assert any(a.kind == "ollama-model" for a in snap.agents)


def test_codex_is_always_collected(tmp_path, store):
    """Codex is a primary runtime here, not an optional extra."""
    engine = build(tmp_path, store)
    assert not hasattr(engine.config, "enable_codex")
    assert engine.codex in engine.sources

    called = {"codex": False}
    real = engine.codex.list_sessions
    engine.codex.list_sessions = (
        lambda *a, **kw: called.__setitem__("codex", True) or real(*a, **kw)
    )
    engine.poll()
    assert called["codex"] is True


def test_poll_survives_a_collector_failure(tmp_path, store):
    make_tree(tmp_path, sessions=2, entries_each=5)
    engine = build(tmp_path, store, cold_budget_seconds=30.0)

    def boom():
        raise OSError("process table unavailable")

    engine.procs.scan = boom
    try:
        engine.poll()
    except OSError:
        pass          # the worker thread catches this and keeps polling
    engine.procs.scan = lambda: []
    assert engine.poll().totals.total_agents == 2


def test_detail_for_returns_events_and_aggregate(tmp_path, store):
    make_tree(tmp_path, sessions=1, entries_each=4)
    engine = build(tmp_path, store, cold_budget_seconds=30.0)
    snap = engine.poll()
    rec = snap.agents[0]
    detail = engine.detail_for(rec)
    assert detail["events"], "the timeline needs recent events"
    assert detail["agg"]["assistant_msgs"] == 4


def test_a_live_agents_state_changes_within_one_poll(tmp_path, store):
    """A poll must see what an agent wrote since the previous poll.

    This is the whole product in one assertion, and it regressed once: the
    listing cache carried each file's size along with the walk, so refresh()
    compared a stale size against its consumed offset and concluded nothing had
    changed. Every state froze for up to listing_ttl seconds.
    """
    path = tmp_path / "projects" / "C--work-live" / "live.jsonl"
    write_transcript(path, [user_prompt(session="live")])
    engine = build(tmp_path, store)

    def state_of(snap):
        return next(a.state.value for a in snap.agents if a.session_id == "live")

    assert state_of(engine.poll()) == "thinking"

    append_entries(path, [assistant(session="live", stop="tool_use",
                                    tools=("Bash",), out=40)])
    assert state_of(engine.poll()) == "tool"

    append_entries(path, [tool_result(session="live"),
                          assistant(session="live", stop="end_turn", out=80)])
    assert state_of(engine.poll()) == "waiting"
