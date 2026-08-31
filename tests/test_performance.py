"""Invariants that keep the observer's own footprint small.

These are not micro-benchmarks -- they assert the *mechanisms* that took the
steady-state cost from 21.5% of a core down to under 3%. Each one guards a
specific regression that would silently make the app expensive again.
"""
from __future__ import annotations

import os
import time
from pathlib import Path
from unittest import mock

import pytest
from conftest import assistant, append_entries, user_prompt, write_transcript

from observer.collectors import jsonl
from observer.collectors.claude_code import ClaudeCodeCollector
from observer.collectors.processes import DEFAULT_SIGNATURES, ProcessCollector
from observer.config import Config
from observer.models import AgentRecord, ResourceSample, TokenUsage


def tree(root, sessions: int = 12) -> None:
    for i in range(sessions):
        write_transcript(
            root / "projects" / f"C--work-p{i}" / f"s{i}.jsonl",
            [user_prompt(), assistant(out=10)],
        )


def collector(store, root) -> ClaudeCodeCollector:
    return ClaudeCodeCollector(store, projects_dir=root / "projects")


# -- directory listing --------------------------------------------------------
def test_listing_is_cached_within_its_ttl(store, tmp_path, monkeypatch):
    """Re-walking a few hundred files every poll was ~600 stat calls per poll."""
    tree(tmp_path)
    col = collector(store, tmp_path)

    walks = {"n": 0}
    real = col._walk
    monkeypatch.setattr(col, "_walk", lambda: walks.__setitem__("n", walks["n"] + 1) or real())

    first = col.list_sessions()
    for _ in range(20):
        again = col.list_sessions()
    assert walks["n"] == 1, "the listing must not be re-walked on every call"
    assert again is first


def test_listing_refreshes_after_the_ttl(store, tmp_path):
    tree(tmp_path, sessions=2)
    col = collector(store, tmp_path)
    col.listing_ttl = 0.0                      # force expiry
    assert len(col.list_sessions()) == 2
    write_transcript(tmp_path / "projects" / "C--work-new" / "new.jsonl", [assistant()])
    assert len(col.list_sessions()) == 3


def test_force_bypasses_the_listing_cache(store, tmp_path):
    tree(tmp_path, sessions=1)
    col = collector(store, tmp_path)
    col.list_sessions()
    write_transcript(tmp_path / "projects" / "C--work-new" / "new.jsonl", [assistant()])
    assert len(col.list_sessions()) == 1                 # still cached
    assert len(col.list_sessions(force=True)) == 2


def test_listing_carries_stat_data_so_polls_do_not_re_stat(store, tmp_path):
    """size/mtime come from the directory entry, which is free on Windows."""
    tree(tmp_path, sessions=3)
    col = collector(store, tmp_path)
    for sf in col.list_sessions():
        assert sf.size > 0
        assert sf.mtime > 0
        assert sf.key == str(sf.path)


# -- the listing cache must not cost correctness -------------------------------
# Caching the walk once cached the *stat data* with it, and refresh() decides
# whether to re-read a log by comparing sf.size against its consumed offset. A
# live agent's state therefore froze for up to listing_ttl seconds. Every
# collector test used refresh_file(path), which stats afresh, so none of them
# went through the path the engine actually uses -- hence these.
def test_a_growing_session_is_seen_through_the_cached_listing(store, tmp_path):
    """The engine's real path: cached SessionFile -> refresh_record()."""
    path = tmp_path / "projects" / "C--work-live" / "s.jsonl"
    write_transcript(path, [user_prompt()])
    col = collector(store, tmp_path)

    first = col.refresh_record(col.list_sessions()[0])
    assert first.state.value == "thinking"          # prompt sent, no reply yet

    append_entries(path, [assistant(stop="tool_use", tools=("Bash",), out=50)])

    # No force, no TTL expiry -- exactly what a 2-second poll does.
    again = col.refresh_record(col.list_sessions()[0])
    assert again.state.value == "tool", "an append must be visible on the next poll"
    assert again.tokens.total > first.tokens.total


def test_hot_files_are_re_statted_and_cold_ones_are_not(store, tmp_path):
    """The bound on the fix: O(live sessions) stat calls per poll, not O(all)."""
    tree(tmp_path, sessions=6)
    col = collector(store, tmp_path)
    listing = col.list_sessions()

    old = time.time() - 10 * 24 * 3600
    for sf in listing[3:]:                       # three files, long finished
        os.utime(sf.path, (old, old))
    col.list_sessions()                          # let the re-stat see them as cold

    statted: list[str] = []
    real = Path.stat
    monkeypatched = lambda self, **kw: (statted.append(self.name), real(self, **kw))[1]
    with mock.patch.object(Path, "stat", monkeypatched):
        col.list_sessions()

    hot = {sf.path.name for sf in listing[:3]}
    assert hot <= set(statted), "a recently touched file must be re-statted"
    assert not set(statted) & {sf.path.name for sf in listing[3:]}, \
        "statting finished transcripts every poll is what the cache exists to avoid"


def test_a_vanished_file_does_not_break_the_re_stat(store, tmp_path):
    tree(tmp_path, sessions=3)
    col = collector(store, tmp_path)
    listing = col.list_sessions()
    listing[0].path.unlink()
    assert len(col.list_sessions()) == 3         # stale entry, but no exception
    assert col.refresh_record(listing[0]) is None


# -- record memoisation -------------------------------------------------------
def test_settled_records_are_not_rebuilt(store, tmp_path, monkeypatch):
    """Rebuilding every historical record each poll was the single largest cost."""
    path = write_transcript(tmp_path / "projects" / "C--work-p" / "s.jsonl",
                            [user_prompt(at=-9999), assistant(at=-9999)])
    col = collector(store, tmp_path)
    monkeypatch.setattr(jsonl, "STALL_SECONDS", 0.0)     # everything is settled

    builds = {"n": 0}
    real = col.build_record
    monkeypatch.setattr(col, "build_record",
                        lambda p, a: builds.__setitem__("n", builds["n"] + 1) or real(p, a))

    sf = col.list_sessions()[0]
    col.refresh_record(sf)
    assert builds["n"] == 1
    for _ in range(10):
        col.refresh_record(sf)
    assert builds["n"] == 1, "an unchanged, settled session must reuse its record"


def test_changed_session_is_always_rebuilt(store, tmp_path, monkeypatch):
    path = write_transcript(tmp_path / "projects" / "C--work-p" / "s.jsonl",
                            [user_prompt(), assistant(out=10)])
    col = collector(store, tmp_path)
    monkeypatch.setattr(jsonl, "STALL_SECONDS", 0.0)

    before = col.refresh_record(col.list_sessions(force=True)[0])
    append_entries(path, [assistant(out=500)])
    after = col.refresh_record(col.list_sessions(force=True)[0])
    assert after.tokens.total > before.tokens.total


def test_live_records_are_rebuilt_every_poll(store, tmp_path, monkeypatch):
    """A live agent's derived state is time-sensitive and must not be frozen."""
    write_transcript(tmp_path / "projects" / "C--work-p" / "s.jsonl",
                     [user_prompt(), assistant(stop="tool_use", tools=("Bash",))])
    col = collector(store, tmp_path)

    builds = {"n": 0}
    real = col.build_record
    monkeypatch.setattr(col, "build_record",
                        lambda p, a: builds.__setitem__("n", builds["n"] + 1) or real(p, a))
    sf = col.list_sessions()[0]
    for _ in range(3):
        col.refresh_record(sf)
    assert builds["n"] == 3


def test_handed_out_records_are_independent_copies(store, tmp_path, monkeypatch):
    """The registry mutates what it is handed; that must not stick to the
    memoised template."""
    write_transcript(tmp_path / "projects" / "C--work-p" / "s.jsonl",
                     [user_prompt(at=-9999), assistant(at=-9999)])
    col = collector(store, tmp_path)
    monkeypatch.setattr(jsonl, "STALL_SECONDS", 0.0)
    sf = col.list_sessions()[0]

    first = col.refresh_record(sf)
    first.pid = 4242
    first.resources = ResourceSample(cpu_percent=99.0)
    second = col.refresh_record(sf)
    assert second is not first
    assert second.pid is None
    assert second.resources.cpu_percent == 0.0


def test_clone_is_independent_and_shares_immutables():
    rec = AgentRecord(key="k", kind="claude-code", label="x",
                      tokens=TokenUsage(output=5))
    twin = rec.clone()
    twin.pid = 7
    twin.state_detail = "changed"
    assert rec.pid is None and rec.state_detail == ""
    # tokens is never mutated after construction, so sharing it is intended.
    assert twin.tokens is rec.tokens


def test_state_detail_carries_no_live_counter(store, tmp_path, monkeypatch):
    """A counter in the text would change every second and defeat memoisation.

    Note the two bindings: ``jsonl.STALL_SECONDS`` gates the memoisation check,
    while each collector holds its own imported copy for its state machine.
    """
    from observer.collectors import claude_code as cc

    monkeypatch.setattr(cc, "STALL_SECONDS", 0.0)
    write_transcript(tmp_path / "projects" / "C--work-p" / "s.jsonl",
                     [user_prompt(), assistant(stop="tool_use", tools=("Bash",))])
    col = collector(store, tmp_path)
    rec = col.refresh_record(col.list_sessions()[0])
    assert "stalled" in rec.state_detail
    assert not any(ch.isdigit() for ch in rec.state_detail)


# -- engine-level memoisation -------------------------------------------------
def test_breakdowns_are_memoised_until_a_session_changes(tmp_path, store):
    from observer.engine import Engine

    tree(tmp_path, sessions=4)
    engine = Engine(Config(cold_budget_seconds=30.0), store=store)
    engine.claude.projects_dir = tmp_path / "projects"
    engine.codex.sessions_dir = tmp_path / "codex"
    engine.procs.scan = lambda: []
    engine.procs.system_sample = lambda: {}
    engine.poll()

    first_hourly = engine.merged_hourly()
    first_models = engine.model_breakdown()
    assert engine.merged_hourly() is first_hourly, "unchanged sources must reuse"
    assert engine.model_breakdown() is first_models

    # A real change must invalidate both.
    engine.claude.revision += 1
    assert engine.merged_hourly() is not first_hourly
    assert engine.model_breakdown() is not first_models


def test_revision_only_advances_on_real_growth(store, tmp_path):
    path = write_transcript(tmp_path / "projects" / "C--work-p" / "s.jsonl",
                            [user_prompt(), assistant()])
    col = collector(store, tmp_path)
    sf = col.list_sessions()[0]
    col.refresh(sf)
    settled = col.revision
    for _ in range(5):
        col.refresh(col.list_sessions(force=True)[0])
    assert col.revision == settled

    append_entries(path, [assistant()])
    col.refresh(col.list_sessions(force=True)[0])
    assert col.revision > settled


# -- process sampling ---------------------------------------------------------
def test_thread_counts_are_not_sampled_every_scan():
    """num_threads() cost ~5 ms per process on Windows -- ~74 ms per poll."""
    col = ProcessCollector()
    calls = {"n": 0}

    from observer.collectors import processes as mod

    real = mod.thread_counts
    mod.thread_counts = lambda: calls.__setitem__("n", calls["n"] + 1) or {1: 1}
    try:
        for _ in range(5):
            col._refresh_thread_counts()
        assert calls["n"] == 1, "thread counts must be on a slow cadence"
        col.thread_interval = 0.0
        col._refresh_thread_counts()
        assert calls["n"] == 2
    finally:
        mod.thread_counts = real


def test_name_only_signatures_never_need_a_command_line():
    """Reading a command line per process is expensive; claude.exe and
    codex.exe are identified by name alone."""
    col = ProcessCollector()
    for name in ("claude.exe", "codex.exe", "ollama.exe"):
        sig, needs_cmdline = col._classify_by_name(name)
        assert sig is not None
        assert needs_cmdline is False


def test_python_hosted_signature_does_need_a_command_line():
    col = ProcessCollector()
    sig, needs_cmdline = col._classify_by_name("python.exe")
    assert sig is None
    assert needs_cmdline is True


def test_unmatched_name_is_rejected_without_any_syscall():
    col = ProcessCollector()
    sig, needs_cmdline = col._classify_by_name("explorer.exe")
    assert sig is None and needs_cmdline is False


def test_command_lines_are_cached_per_pid():
    col = ProcessCollector()

    class FakeProcess:
        def __init__(self):
            self.calls = 0

        def cmdline(self):
            self.calls += 1
            return ["python.exe", "-m", "langchain"]

    fake = FakeProcess()
    for _ in range(4):
        assert "langchain" in col._cmdline(999, fake)
    assert fake.calls == 1


def test_process_table_returns_pid_ppid_name():
    from observer.collectors.proctable import process_table

    rows = process_table()
    assert rows, "the process table must not be empty"
    pid, ppid, name = rows[0]
    assert isinstance(pid, int) and isinstance(ppid, int) and isinstance(name, str)
    assert any(n.lower().endswith(".exe") or n for _p, _pp, n in rows)


def test_process_table_agrees_with_psutil_on_a_known_pid():
    import os

    import psutil

    from observer.collectors.proctable import process_table

    rows = {pid: (ppid, name) for pid, ppid, name in process_table()}
    me = os.getpid()
    assert me in rows
    ppid, name = rows[me]
    assert ppid == os.getppid()
    assert name.lower() == psutil.Process(me).name().lower()


# -- cadence configuration ----------------------------------------------------
def test_cadences_are_ordered_fast_to_slow():
    cfg = Config()
    assert cfg.poll_interval_ms < cfg.idle_interval_ms < cfg.hidden_interval_ms


def test_cadence_config_survives_a_round_trip(tmp_path, monkeypatch):
    from observer import paths

    monkeypatch.setattr(paths, "cache_dir", lambda: tmp_path)
    cfg = Config(poll_interval_ms=1500, idle_interval_ms=9000, hidden_interval_ms=30000)
    cfg.save()
    again = Config.load()
    assert (again.poll_interval_ms, again.idle_interval_ms, again.hidden_interval_ms) \
        == (1500, 9000, 30000)


# -- a coarse guard on the poll itself ---------------------------------------
def test_steady_state_poll_is_cheap(tmp_path, store):
    """A generous ceiling: this exists to catch an order-of-magnitude
    regression, not to police milliseconds on a loaded CI box."""
    from observer.engine import Engine

    tree(tmp_path, sessions=60)
    engine = Engine(Config(cold_budget_seconds=30.0), store=store)
    engine.claude.projects_dir = tmp_path / "projects"
    engine.codex.sessions_dir = tmp_path / "codex"
    engine.procs.scan = lambda: []
    engine.procs.system_sample = lambda: {}
    while True:
        engine.poll()
        if engine.pending_files == 0:
            break

    t0 = time.perf_counter()
    for _ in range(10):
        engine.poll()
    per_poll_ms = (time.perf_counter() - t0) / 10 * 1000
    assert per_poll_ms < 150, f"steady-state poll took {per_poll_ms:.0f} ms for 60 sessions"
