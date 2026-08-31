"""Session <-> process correlation and roll-up."""
from __future__ import annotations

import time

from conftest import FakeProc

from observer.models import AgentRecord, AgentState, ResourceSample, TokenUsage
from observer.registry import Registry, Snapshot, norm_path


def session(key: str, cwd: str, *, last_activity: float | None = None,
            state: AgentState = AgentState.WAITING_INPUT, kind: str = "claude-code",
            parent: str | None = None, tokens: int = 0, cost: float = 0.0) -> AgentRecord:
    return AgentRecord(
        key=key,
        kind=kind,
        label=key,
        state=state,
        cwd=cwd,
        parent_key=parent,
        tokens=TokenUsage(output=tokens),
        cost_usd=cost,
        last_activity=last_activity if last_activity is not None else time.time(),
    )


def test_norm_path_is_case_and_separator_insensitive():
    assert norm_path(r"C:\Work\MyProj") == norm_path("c:/work/myproj")
    assert norm_path(None) is None


def test_process_attaches_to_session_by_cwd():
    reg = Registry()
    # Casing differs between psutil's cwd and the transcript's, as it does live.
    out = reg.correlate([session("s1", r"C:\Work\MyProj")],
                        [FakeProc(4242, r"c:\work\myproj", cpu=12.5, rss=500.0)])
    rec = next(r for r in out if r.key == "s1")
    assert rec.pid == 4242
    assert rec.resources.cpu_percent == 12.5
    assert rec.resources.rss_mb == 500.0


def test_session_without_process_is_ended():
    reg = Registry()
    stale = session("s1", r"C:\gone", last_activity=time.time() - 600)
    out = reg.correlate([stale], [])
    assert out[0].state is AgentState.ENDED
    assert out[0].pid is None


def test_recently_active_session_gets_a_grace_period():
    """A process can vanish from one scan while its transcript is still live."""
    reg = Registry()
    fresh = session("s1", r"C:\here", last_activity=time.time(),
                    state=AgentState.THINKING)
    out = reg.correlate([fresh], [])
    assert out[0].state is AgentState.THINKING


def test_contested_cwd_goes_to_the_newest_process_and_is_not_shared():
    reg = Registry()
    older = session("old", r"C:\proj", last_activity=time.time() - 300)
    newer = session("new", r"C:\proj", last_activity=time.time())
    out = reg.correlate(
        [older, newer],
        [FakeProc(1, r"C:\proj", create_time=100.0),
         FakeProc(2, r"C:\proj", create_time=200.0)],
    )
    by_key = {r.key: r for r in out}
    # Most recently active session is served first, and takes the youngest process.
    assert by_key["new"].pid == 2
    assert by_key["old"].pid == 1
    assert by_key["new"].pid != by_key["old"].pid


def test_subagent_inherits_pid_but_not_resources():
    """Subagents run inside the parent process; counting their RSS double-counts."""
    reg = Registry()
    parent = session("claude-code:p", r"C:\proj")
    sub = session("claude-subagent:a", r"C:\proj", kind="claude-subagent",
                  parent="claude-code:p", state=AgentState.TOOL)
    out = reg.correlate([parent, sub], [FakeProc(77, r"C:\proj", rss=800.0)])
    got = next(r for r in out if r.kind == "claude-subagent")
    assert got.pid == 77
    assert got.resources.rss_mb == 0.0
    assert "parent process" in got.note


def test_subagent_ends_when_its_parent_ends():
    reg = Registry()
    parent = session("claude-code:p", r"C:\gone", last_activity=time.time() - 900)
    sub = session("claude-subagent:a", r"C:\gone", kind="claude-subagent",
                  parent="claude-code:p", state=AgentState.TOOL,
                  last_activity=time.time() - 900)
    out = reg.correlate([parent, sub], [])
    assert all(r.state is AgentState.ENDED for r in out)


def test_unmatched_runtime_still_gets_a_row():
    """A stray runtime must not be invisible just because no session log could
    be attributed to it."""
    reg = Registry()
    out = reg.correlate([], [FakeProc(999, r"C:\tmp", kind="gemini-cli",
                                      name="gemini.exe", label="Gemini CLI",
                                      cpu=0.0, rss=64.0)])
    assert len(out) == 1
    assert out[0].kind == "gemini-cli"
    assert out[0].pid == 999
    assert out[0].tokens.total == 0
    assert out[0].owns_process is True
    assert "no session log" in out[0].note


def test_process_only_records_are_never_reported_as_thinking():
    """A busy host process tells us it is busy, not that a model is generating."""
    reg = Registry()
    out = reg.correlate([], [FakeProc(5, r"C:\tmp", kind="codex", name="codex.exe",
                                      cpu=95.0, rss=500.0)])
    assert out[0].state is AgentState.IDLE


def test_codex_host_row_explains_where_its_tokens_went():
    reg = Registry()
    out = reg.correlate([], [FakeProc(26072, r"C:\vscode", kind="codex",
                                      name="codex.exe", label="Codex")])
    assert "per-thread tokens" in out[0].note
    assert out[0].state_detail == "runtime host"


def test_totals_do_not_double_count_a_shared_pid():
    reg = Registry()
    parent = session("claude-code:p", r"C:\proj", tokens=100, cost=1.0)
    sub = session("claude-subagent:a", r"C:\proj", kind="claude-subagent",
                  parent="claude-code:p", tokens=50, cost=0.5)
    agents = reg.correlate([parent, sub], [FakeProc(5, r"C:\proj", cpu=30.0, rss=400.0)])
    totals = reg.totals_for(agents)
    # Tokens are per-agent and add up; CPU/RAM are per-process and must not.
    assert totals.tokens_all_time == 150
    assert totals.cost_all_time == 1.5
    assert totals.cpu_percent == 30.0
    assert totals.rss_mb == 400.0


def test_totals_today_and_this_hour_from_hour_buckets():
    from datetime import datetime, timezone

    reg = Registry()
    now_hour = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H")
    hourly = {now_hour: [1000, 2.5], "2001-01-01T00": [999999, 500.0]}
    totals = reg.totals_for([], hourly=hourly)
    assert totals.tokens_this_hour == 1000
    assert totals.cost_this_hour == 2.5
    assert totals.tokens_today == 1000          # the 2001 bucket is not today
    assert totals.cost_today == 2.5


def test_history_is_not_sampled_while_indexing():
    """Cumulative totals grow from indexing progress, which would otherwise be
    reported as an absurd token rate."""
    reg = Registry()
    reg.push(Snapshot(ts=1.0, indexing=True))
    reg.push(Snapshot(ts=2.0, indexing=True))
    assert len(reg.token_history) == 0
    assert reg.token_rate() == 0.0

    reg.push(Snapshot(ts=3.0, indexing=False))
    reg.push(Snapshot(ts=4.0, indexing=False))
    assert len(reg.token_history) == 2


def test_token_rate_measures_growth():
    reg = Registry()
    for i, total in enumerate([0, 100, 200, 300]):
        snap = Snapshot(ts=float(i), indexing=False)
        snap.totals.tokens_all_time = total
        reg.push(snap)
    assert reg.token_rate(window=10.0) == 100.0        # 300 tokens over 3 seconds


def test_history_drops_agents_that_disappear():
    reg = Registry()
    a = session("s1", r"C:\p")
    snap = Snapshot(agents=[a])
    reg.push(snap)
    assert "s1" in reg.agent_history
    reg.push(Snapshot(agents=[]))
    assert "s1" not in reg.agent_history


def test_visible_filters_by_window():
    reg = Registry(active_window=60.0)
    live = session("live", r"C:\p", state=AgentState.TOOL)
    recent = session("recent", r"C:\p", state=AgentState.ENDED,
                     last_activity=time.time() - 10)
    ancient = session("old", r"C:\p", state=AgentState.ENDED,
                      last_activity=time.time() - 10_000)
    agents = [live, recent, ancient]
    keys = {a.key for a in reg.visible(agents, show_ended=False)}
    assert keys == {"live", "recent"}
    assert len(reg.visible(agents, show_ended=True)) == 3


def test_state_sort_puts_busy_agents_first():
    reg = Registry()
    agents = [
        session("idle", r"C:\a", state=AgentState.IDLE),
        session("think", r"C:\b", state=AgentState.THINKING),
        session("blocked", r"C:\c", state=AgentState.BLOCKED),
        session("tool", r"C:\d", state=AgentState.TOOL),
    ]
    ordered = [a.key for a in sorted(agents, key=lambda r: r.sort_key)]
    assert ordered == ["think", "tool", "blocked", "idle"]


def test_resource_sample_defaults_are_zero():
    s = ResourceSample()
    assert s.cpu_percent == 0.0 and s.rss_mb == 0.0


def test_only_the_owner_of_a_pid_reports_resources():
    reg = Registry()
    parent = session("claude-code:p", r"C:\proj")
    sub = session("claude-subagent:a", r"C:\proj", kind="claude-subagent",
                  parent="claude-code:p")
    agents = reg.correlate([parent, sub], [FakeProc(5, r"C:\proj", cpu=30.0, rss=400.0)])
    owners = [a for a in agents if a.owns_process]
    assert len(owners) == 1
    assert owners[0].kind == "claude-code"
    assert owners[0].resources.cpu_percent == 30.0


def test_totals_are_independent_of_agent_order():
    """The bug this guards: whichever record came first claimed the pid, so a
    zero-resource subagent could suppress its parent's real CPU and memory."""
    reg = Registry()
    parent = session("claude-code:p", r"C:\proj")
    sub = session("claude-subagent:a", r"C:\proj", kind="claude-subagent",
                  parent="claude-code:p")
    agents = reg.correlate([parent, sub], [FakeProc(5, r"C:\proj", cpu=30.0, rss=400.0)])
    forward = reg.totals_for(agents)
    backward = reg.totals_for(list(reversed(agents)))
    assert forward.cpu_percent == backward.cpu_percent == 30.0
    assert forward.rss_mb == backward.rss_mb == 400.0


# ---------------------------------------------------------------- Codex hosting
def codex_session(key: str = "codex:s1", cwd: str = r"D:\work\proj",
                  idle: float = 0.0, state: AgentState = AgentState.WAITING_INPUT) -> AgentRecord:
    return session(key, cwd, kind="codex", state=state,
                   last_activity=time.time() - idle)


def test_codex_cli_correlates_by_cwd_like_claude():
    """A codex CLI launched inside a project has that project as its cwd."""
    reg = Registry()
    out = reg.correlate(
        [codex_session()],
        [FakeProc(700, r"d:\work\proj", kind="codex", name="codex.exe", cpu=9.0, rss=120.0)],
    )
    rec = next(r for r in out if r.kind == "codex")
    assert rec.pid == 700
    assert rec.owns_process is True
    assert rec.resources.cpu_percent == 9.0


def test_codex_in_vscode_attaches_to_the_shared_host_without_owning_it():
    """The VS Code app-server's cwd is the VS Code install dir, so it cannot be
    matched to a project -- and it serves every thread, so it must not be
    attributed to one."""
    reg = Registry()
    host = FakeProc(26072, r"C:\Program Files\Microsoft VS Code", kind="codex",
                    name="codex.exe", cpu=4.0, rss=70.0)
    out = reg.correlate([codex_session(idle=60)], [host])
    rec = next(r for r in out if r.kind == "codex" and r.key == "codex:s1")
    assert rec.pid == 26072
    assert rec.owns_process is False
    assert rec.resources.cpu_percent == 0.0
    assert "serves every" in rec.note
    # The host still gets its own row and owns the resources exactly once.
    owner = next(r for r in out if r.owns_process)
    assert owner.pid == 26072
    assert owner.resources.cpu_percent == 4.0
    assert reg.totals_for(out).cpu_percent == 4.0


def test_stale_codex_threads_are_not_live_just_because_a_host_runs():
    """41 historical threads must not all read as live because one app-server
    is up -- the same mistake as counting finished subagents."""
    from observer.registry import CODEX_HOST_WINDOW

    reg = Registry()
    host = FakeProc(26072, r"C:\vscode", kind="codex", name="codex.exe")
    fresh = codex_session("codex:new", idle=30)
    stale = codex_session("codex:old", idle=CODEX_HOST_WINDOW + 60)
    out = {r.key: r for r in reg.correlate([fresh, stale], [host])}
    assert out["codex:new"].state.is_live
    assert out["codex:old"].state is AgentState.ENDED


def test_codex_session_with_no_host_is_ended():
    reg = Registry()
    out = reg.correlate([codex_session(idle=3600)], [])
    rec = next(r for r in out if r.key == "codex:s1")
    assert rec.state is AgentState.ENDED
    assert rec.pid is None


def test_codex_sessions_are_not_treated_as_claude_subagents():
    """Codex records have no parent_key; the subagent branch must not claim them."""
    reg = Registry()
    out = reg.correlate([codex_session(idle=10)],
                        [FakeProc(1, r"C:\vscode", kind="codex", name="codex.exe")])
    rec = next(r for r in out if r.key == "codex:s1")
    assert "parent process" not in (rec.note or "")
