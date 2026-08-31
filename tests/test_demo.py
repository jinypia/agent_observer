"""Demo mode: real formats in, no real identity out.

Demo mode has two jobs and both are load-bearing. It has to produce data the
*actual* collectors parse -- otherwise it would drift away from the formats and
quietly stop proving anything -- and it must not contain the operator's identity,
because the published screenshots are generated from it.
"""
from __future__ import annotations

import os
import re

import pytest

from observer.config import Config
from observer.demo import DEMO_USER_ROOT, DemoWorkspace
from observer.engine import Engine
from observer.models import AgentState


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    """A demo workspace rooted in tmp_path, so tests never touch the shared one."""
    saved = {k: os.environ.get(k)
             for k in ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "LOCALAPPDATA")}
    ws = DemoWorkspace(root=tmp_path / "demo")
    ws.activate()
    ws.populate()
    yield ws
    for key, value in saved.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value


def engine_for(ws, store) -> Engine:
    engine = Engine(Config(cold_budget_seconds=30.0), store=store)
    engine.claude.projects_dir = ws.claude_home / "projects"
    engine.codex.sessions_dir = ws.codex_home / "sessions"
    engine.procs.scan = lambda: ws.processes
    engine.procs.system_sample = lambda: {"cpu_percent": 40.0, "cpu_count": 8,
                                          "mem_total_mb": 32768.0,
                                          "mem_used_mb": 16000.0,
                                          "mem_percent": 49.0}
    while True:
        engine.poll()
        if engine.pending_files == 0:
            break
    return engine


# -- it must parse through the real pipeline ----------------------------------
def test_demo_data_parses_through_the_real_collectors(workspace, store):
    engine = engine_for(workspace, store)
    snap = engine.poll()
    t = snap.totals
    assert t.total_agents > 20, "demo should look like a real week of work"
    assert t.tokens_all_time > 0
    assert t.cost_all_time > 0, "if this is 0, the model ids stopped matching"
    engine.close()


def test_demo_covers_every_interesting_state(workspace, store):
    """A screenshot is only useful if it shows the states people care about."""
    engine = engine_for(workspace, store)
    snap = engine.poll()
    states = {a.state for a in snap.agents}
    for wanted in (AgentState.TOOL, AgentState.THINKING,
                   AgentState.WAITING_INPUT, AgentState.ENDED):
        assert wanted in states, f"demo produced no {wanted.value} agent"
    engine.close()


def test_demo_includes_both_providers(workspace, store):
    engine = engine_for(workspace, store)
    engine.poll()
    providers = engine.provider_breakdown()
    assert "anthropic" in providers
    assert "openai" in providers, "the Claude-vs-Codex comparison needs both"
    assert providers["anthropic"]["cost"] > 0
    assert providers["openai"]["cost"] > 0
    engine.close()


def test_demo_exercises_the_codex_cumulative_counter(workspace, store):
    """Codex reports cumulative usage; if the demo emitted per-turn numbers the
    delta logic would never be tested by a demo run."""
    engine = engine_for(workspace, store)
    snap = engine.poll()
    codex = [a for a in snap.agents if a.kind == "codex" and a.tokens.total]
    assert codex, "no codex sessions with usage"
    for agent in codex:
        # total == input + output is Codex's own invariant; a double-counted
        # cumulative read would break it.
        u = agent.tokens
        assert u.total == u.input + u.cache_read + u.cache_write_5m + u.output
    engine.close()


def test_demo_populates_the_charts(workspace, store):
    engine = engine_for(workspace, store)
    engine.poll()
    hourly = engine.merged_hourly()
    assert len(hourly) >= 12, "48-hour charts would look empty"
    engine.close()


def test_demo_is_reproducible(tmp_path, store):
    """Same seed, same numbers -- so a screenshot can be regenerated."""
    saved = {k: os.environ.get(k)
             for k in ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "LOCALAPPDATA")}
    try:
        totals = []
        for i in (1, 2):
            ws = DemoWorkspace(seed=42, root=tmp_path / f"run{i}")
            ws.activate()
            ws.populate()
            from observer.index_store import IndexStore

            eng = Engine(Config(cold_budget_seconds=30.0),
                         store=IndexStore(tmp_path / f"idx{i}.db"))
            eng.claude.projects_dir = ws.claude_home / "projects"
            eng.codex.sessions_dir = ws.codex_home / "sessions"
            eng.procs.scan = lambda: []
            eng.procs.system_sample = lambda: {}
            while True:
                eng.poll()
                if eng.pending_files == 0:
                    break
            totals.append(eng.poll().totals.tokens_all_time)
            eng.close()
        assert totals[0] == totals[1]
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


# -- it must not leak who generated it ----------------------------------------
def test_no_real_identity_in_the_agent_rows(workspace, store):
    """Everything the Agents tab and detail panel show must be invented.

    Note what is *not* asserted here: this fixture roots the workspace in
    pytest's tmp_path, which lives under the real user profile, so the on-disk
    log paths legitimately contain the account name. Those paths are not shown
    anywhere in the UI. The paths that *are* shown -- the Settings tab's data
    locations -- come from the shipping root, and are covered by
    ``test_shipping_demo_root_is_free_of_identity`` below.
    """
    engine = engine_for(workspace, store)
    snap = engine.poll()

    secrets = [v for v in (os.environ.get("USERNAME"),
                           os.environ.get("USERDOMAIN")) if v]
    surfaces: list[str] = []
    for agent in snap.agents:
        surfaces += [str(agent.cwd or ""), str(agent.project or ""),
                     str(agent.label or ""), str(agent.model or ""),
                     str(agent.git_branch or ""), str(agent.state_detail or "")]
    blob = "\n".join(surfaces)
    for secret in secrets:
        assert secret not in blob, f"demo leaked {secret!r} into an agent row"
    engine.close()


def test_shipping_demo_root_is_free_of_identity(monkeypatch):
    """The regression this guards: the demo workspace originally lived under
    %TEMP%, which on Windows contains the account name -- so the Settings tab
    put the operator's username into every published screenshot, four times.

    These are exactly the strings the Settings tab renders.
    """
    root = DemoWorkspace._pick_root()
    shown = [
        str(root),
        str(root / "claude" / "projects"),      # Settings > Data sources
        str(root / "codex" / "sessions"),
        str(root / "appdata" / "agent_observer" / "index.db"),   # Data locations
        str(root / "appdata" / "agent_observer" / "config.json"),
    ]
    blob = "\n".join(shown)
    username = os.environ.get("USERNAME")
    if username:
        assert username not in blob, f"the shipping demo root leaks {username!r}"
    home = os.path.expanduser("~")
    assert home.lower() not in blob.lower(), "the shipping demo root is under $HOME"


def test_demo_projects_are_invented(workspace, store):
    engine = engine_for(workspace, store)
    snap = engine.poll()
    cwds = [a.cwd for a in snap.agents if a.cwd and a.kind != "codex-host"]
    assert cwds
    for cwd in cwds:
        # Every demo agent lives under the invented root, never a real one.
        assert cwd.startswith(DEMO_USER_ROOT) or "Public" in cwd or "VS Code" in cwd, cwd
    engine.close()


def test_demo_costs_are_plausible_not_real(workspace, store):
    """Small enough to be obviously illustrative, large enough to render."""
    engine = engine_for(workspace, store)
    total = engine.poll().totals.cost_all_time
    assert 1.0 < total < 5000.0, total
    engine.close()


def test_public_root_has_no_username(monkeypatch):
    monkeypatch.setenv("PUBLIC", r"C:\Users\Public")
    root = DemoWorkspace._pick_root()
    username = os.environ.get("USERNAME")
    if username:
        assert username not in str(root)


def test_demo_session_ids_are_synthetic(workspace, store):
    engine = engine_for(workspace, store)
    snap = engine.poll()
    ids = [a.session_id for a in snap.agents if a.session_id]
    assert ids
    uuid_re = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-"
                         r"[0-9a-f]{4}-[0-9a-f]{12}$")
    assert any(uuid_re.match(i) for i in ids), "expected uuid-shaped session ids"
    engine.close()


def test_cleanup_removes_everything(tmp_path):
    saved = {k: os.environ.get(k)
             for k in ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "LOCALAPPDATA")}
    try:
        ws = DemoWorkspace(root=tmp_path / "gone")
        ws.activate()
        ws.populate()
        assert ws.root.exists()
        ws.cleanup()
        assert not ws.root.exists()
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
