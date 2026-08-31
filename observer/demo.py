"""Demo mode: run the whole app against invented agents.

Two uses, both real:

* someone who has just cloned this can see what it does without having Claude
  Code or Codex installed, or without waiting for an agent to be busy;
* the screenshots in ``docs/`` are generated from it, so they can be published
  without leaking working directories, project names, session ids or real spend.

Nothing is faked at the presentation layer. This writes genuine session logs in
the exact formats the collectors parse -- Claude Code transcripts and Codex
rollouts -- into a temporary directory, and lets the normal pipeline read them.
If a format detail were wrong, demo mode would show it, which is the point.
"""
from __future__ import annotations

import json
import os
import random
import shutil
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from .models import ResourceSample

# Invented but plausible. Deliberately generic so nothing resembles a real
# internal project.
PROJECTS = [
    ("web-api", "main"),
    ("billing-service", "feat/invoices"),
    ("docs-site", "main"),
    ("data-pipeline", "refactor/loader"),
    ("mobile-client", "main"),
    ("infra-terraform", "main"),
]

CLAUDE_MODELS = ["claude-opus-5", "claude-sonnet-5", "claude-haiku-4-5"]
CODEX_MODELS = ["gpt-5.3-codex", "gpt-5.4", "gpt-5.5"]
TOOLS = ["Bash", "Read", "Edit", "Write", "Grep", "Glob", "Agent", "WebSearch"]
CODEX_TOOLS = ["shell_command", "apply_patch", "update_plan", "exec"]

DEMO_USER_ROOT = r"C:\Users\dev\projects"


def _iso(when: datetime) -> str:
    return when.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


class DemoWorkspace:
    """A throwaway tree of synthetic session logs, plus fake agent processes."""

    @staticmethod
    def _pick_root() -> Path:
        """Choose a workspace root that contains no real user name.

        The Settings tab displays these paths, so a workspace under
        ``%TEMP%`` would put the operator's Windows account name into every
        screenshot -- which is exactly what demo mode exists to avoid.
        ``C:\\Users\\Public`` is writable by a standard user and names nobody.
        """
        public = os.environ.get("PUBLIC") or r"C:\Users\Public"
        candidate = Path(public) / "agent-observer-demo"
        try:
            candidate.mkdir(parents=True, exist_ok=True)
            probe = candidate / ".writable"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
            return candidate
        except OSError:
            # Fall back rather than fail: a private temp dir still runs, it just
            # shows a real path in the Settings tab.
            return Path(tempfile.mkdtemp(prefix="agent-observer-demo-"))

    def __init__(self, seed: int = 7, root: Optional[Path] = None):
        self.rng = random.Random(seed)          # reproducible screenshots
        self.root = Path(root) if root else self._pick_root()
        # The root may be reused between runs, so clear it: otherwise sessions
        # from a previous demo would accumulate and the totals would drift.
        for stale in ("claude", "codex", "appdata"):
            shutil.rmtree(self.root / stale, ignore_errors=True)
        self.claude_home = self.root / "claude"
        self.codex_home = self.root / "codex"
        self.appdata = self.root / "appdata"
        for d in (self.claude_home / "projects", self.codex_home / "sessions",
                  self.appdata):
            d.mkdir(parents=True, exist_ok=True)
        self.processes: list = []

    # -- environment -------------------------------------------------------
    def activate(self) -> None:
        """Point the collectors and the cache at this workspace."""
        os.environ["CLAUDE_CONFIG_DIR"] = str(self.claude_home)
        os.environ["CODEX_HOME"] = str(self.codex_home)
        os.environ["LOCALAPPDATA"] = str(self.appdata)

    def cleanup(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    # -- Claude Code transcripts -------------------------------------------
    def _claude_slug(self, project: str) -> str:
        return "C--Users-dev-projects-" + project

    def write_claude_session(
        self,
        project: str,
        branch: str,
        *,
        model: str,
        turns: int,
        ended_minutes_ago: float,
        state: str = "waiting",
        title: Optional[str] = None,
        subagents: int = 0,
    ) -> str:
        session_id = str(uuid.UUID(int=self.rng.getrandbits(128)))
        base = self.claude_home / "projects" / self._claude_slug(project)
        base.mkdir(parents=True, exist_ok=True)
        path = base / f"{session_id}.jsonl"
        cwd = f"{DEMO_USER_ROOT}\\{project}"
        start = datetime.now(timezone.utc) - timedelta(
            minutes=ended_minutes_ago + turns * 3)

        rows: list[dict] = [
            {"type": "mode", "mode": "normal", "sessionId": session_id},
            {"type": "permission-mode", "permissionMode": "default",
             "sessionId": session_id},
        ]
        if title:
            rows.append({"type": "ai-title", "aiTitle": title,
                         "sessionId": session_id})

        common = {"sessionId": session_id, "cwd": cwd, "gitBranch": branch,
                  "version": "2.1.248", "userType": "external",
                  "entrypoint": "cli", "isSidechain": False}
        when = start
        cached = 0
        for turn in range(turns):
            when += timedelta(seconds=self.rng.randint(20, 90))
            rows.append({**common, "type": "user", "timestamp": _iso(when),
                         "origin": {"kind": "human"}, "promptSource": "typed",
                         "message": {"role": "user", "content": "(demo prompt)"}})

            for _ in range(self.rng.randint(1, 3)):
                when += timedelta(seconds=self.rng.randint(5, 40))
                tools = [self.rng.choice(TOOLS)]
                cached += self.rng.randint(9000, 30000)
                rows.append(self._claude_assistant(
                    common, when, model, "tool_use", tools, cached))
                when += timedelta(seconds=self.rng.randint(1, 20))
                rows.append({**common, "type": "user", "timestamp": _iso(when),
                             "toolUseResult": {"stdout": "(demo)"},
                             "message": {"role": "user", "content": [
                                 {"type": "tool_result", "content": "ok"}]}})

            when += timedelta(seconds=self.rng.randint(5, 30))
            last_is_open = (turn == turns - 1) and state in ("tool", "thinking")
            if last_is_open and state == "tool":
                rows.append(self._claude_assistant(
                    common, when, model, "tool_use",
                    [self.rng.choice(["Bash", "Edit", "Agent"])], cached))
            elif last_is_open and state == "thinking":
                rows.append({**common, "type": "user", "timestamp": _iso(when),
                             "toolUseResult": {"stdout": "(demo)"},
                             "message": {"role": "user", "content": [
                                 {"type": "tool_result", "content": "ok"}]}})
            else:
                rows.append(self._claude_assistant(
                    common, when, model, "end_turn", [], cached))
                rows.append({**common, "type": "system",
                             "subtype": "turn_duration",
                             "durationMs": self.rng.randint(8000, 90000),
                             "timestamp": _iso(when)})

        end = datetime.now(timezone.utc) - timedelta(minutes=ended_minutes_ago)
        self._anchor(rows, end)
        self._write(path, rows)
        os.utime(path, (end.timestamp(), end.timestamp()))

        for _ in range(subagents):
            self.write_claude_subagent(base, session_id, model, cwd, branch, end)
        return session_id

    def _claude_assistant(self, common, when, model, stop, tools, cached) -> dict:
        content = [{"type": "tool_use", "name": t, "id": f"t_{t}", "input": {}}
                   for t in tools]
        out = self.rng.randint(200, 2500)
        return {
            **common, "type": "assistant", "timestamp": _iso(when),
            "effort": "xhigh", "requestId": uuid.uuid4().hex[:16],
            "message": {
                "model": model, "role": "assistant", "content": content,
                "stop_reason": stop,
                "usage": {
                    "input_tokens": self.rng.randint(2, 60),
                    "output_tokens": out,
                    "cache_read_input_tokens": cached,
                    "cache_creation_input_tokens": self.rng.randint(2000, 18000),
                    "cache_creation": {
                        "ephemeral_5m_input_tokens": 0,
                        "ephemeral_1h_input_tokens": self.rng.randint(2000, 18000),
                    },
                    "output_tokens_details": {
                        "thinking_tokens": int(out * self.rng.uniform(0.1, 0.5))},
                    "server_tool_use": {"web_search_requests": 0,
                                        "web_fetch_requests": 0},
                    "speed": "standard",
                },
            },
        }

    def write_claude_subagent(self, base, parent_id, model, cwd, branch, when) -> None:
        sub_dir = base / parent_id / "subagents"
        sub_dir.mkdir(parents=True, exist_ok=True)
        path = sub_dir / f"agent-{uuid.uuid4().hex[:16]}.jsonl"
        common = {"sessionId": parent_id, "cwd": cwd, "gitBranch": branch,
                  "version": "2.1.248", "isSidechain": True}
        rows = [
            {**common, "type": "user", "timestamp": _iso(when),
             "origin": {"kind": "human"}, "promptSource": "typed",
             "message": {"role": "user", "content": "(demo subagent task)"}},
            self._claude_assistant(common, when, model, "end_turn", [],
                                   self.rng.randint(50_000, 400_000)),
        ]
        self._anchor(rows, when)
        self._write(path, rows)
        os.utime(path, (when.timestamp(), when.timestamp()))

    # -- Codex rollouts ----------------------------------------------------
    def write_codex_session(self, project: str, *, model: str, turns: int,
                            ended_minutes_ago: float, state: str = "waiting") -> None:
        session_id = str(uuid.UUID(int=self.rng.getrandbits(128)))
        start = datetime.now(timezone.utc) - timedelta(
            minutes=ended_minutes_ago + turns * 4)
        day = start.astimezone()
        base = (self.codex_home / "sessions" / f"{day:%Y}" / f"{day:%m}" / f"{day:%d}")
        base.mkdir(parents=True, exist_ok=True)
        path = base / f"rollout-{start:%Y-%m-%dT%H-%M-%S}-{session_id}.jsonl"
        cwd = f"{DEMO_USER_ROOT}\\{project}"

        rows: list[dict] = [{
            "timestamp": _iso(start), "type": "session_meta",
            "payload": {"id": session_id, "timestamp": _iso(start), "cwd": cwd,
                        "originator": "codex_vscode", "cli_version": "0.149.0",
                        "source": "vscode", "model_provider": "openai"},
        }]

        when = start
        # Codex reports a cumulative counter, so the demo must too -- otherwise
        # the delta logic would not be exercised at all.
        total_in = total_out = total_cached = 0
        for turn in range(turns):
            when += timedelta(seconds=self.rng.randint(20, 80))
            rows.append({"timestamp": _iso(when), "type": "turn_context",
                         "payload": {"turn_id": uuid.uuid4().hex[:12], "cwd": cwd,
                                     "model": model, "effort": "high",
                                     "approval_policy": "on-request"}})
            rows.append({"timestamp": _iso(when), "type": "event_msg",
                         "payload": {"type": "task_started",
                                     "turn_id": uuid.uuid4().hex[:12]}})
            rows.append({"timestamp": _iso(when), "type": "event_msg",
                         "payload": {"type": "user_message",
                                     "message": "(demo prompt)"}})

            for i in range(self.rng.randint(1, 4)):
                when += timedelta(seconds=self.rng.randint(3, 30))
                call_id = f"call_{uuid.uuid4().hex[:12]}"
                name = self.rng.choice(CODEX_TOOLS)
                rows.append({"timestamp": _iso(when), "type": "response_item",
                             "payload": {"type": "function_call", "name": name,
                                         "call_id": call_id}})
                open_at_end = (turn == turns - 1 and state == "tool"
                               and i == 0)
                if not open_at_end:
                    when += timedelta(seconds=self.rng.randint(1, 15))
                    rows.append({"timestamp": _iso(when), "type": "response_item",
                                 "payload": {"type": "function_call_output",
                                             "call_id": call_id, "output": "ok"}})

                delta_cached = self.rng.randint(8000, 40000)
                total_cached += delta_cached
                total_in += delta_cached + self.rng.randint(500, 4000)
                total_out += self.rng.randint(150, 1800)
                rows.append(self._codex_token_count(when, total_in, total_cached,
                                                    total_out))

            if not (turn == turns - 1 and state in ("tool", "thinking")):
                when += timedelta(seconds=self.rng.randint(2, 20))
                rows.append({"timestamp": _iso(when), "type": "event_msg",
                             "payload": {"type": "task_complete",
                                         "turn_id": uuid.uuid4().hex[:12],
                                         "last_agent_message": "(demo)"}})

        end = datetime.now(timezone.utc) - timedelta(minutes=ended_minutes_ago)
        self._anchor(rows, end)
        self._write(path, rows)
        os.utime(path, (end.timestamp(), end.timestamp()))

    def _codex_token_count(self, when, total_in, cached, total_out) -> dict:
        usage = {"input_tokens": total_in, "cached_input_tokens": cached,
                 "cache_write_input_tokens": 0, "output_tokens": total_out,
                 "reasoning_output_tokens": int(total_out * 0.3),
                 "total_tokens": total_in + total_out}
        return {"timestamp": _iso(when), "type": "event_msg",
                "payload": {"type": "token_count",
                            "info": {"total_token_usage": usage,
                                     "last_token_usage": dict(usage),
                                     "model_context_window": 258400}}}

    # -- fake agent processes ----------------------------------------------
    def build_processes(self) -> list:
        """Synthetic ProcInfo objects so CPU/RAM columns have something real
        to show. Matched to the demo cwds so correlation runs for real."""
        from .collectors.processes import ProcInfo

        specs = [
            ("web-api", "claude.exe", "claude-code", "Claude Code", 41.5, 612.0, 7),
            ("billing-service", "claude.exe", "claude-code", "Claude Code",
             18.2, 488.0, 4),
            ("data-pipeline", "claude.exe", "claude-code", "Claude Code",
             0.4, 265.0, 1),
            (None, "codex.exe", "codex", "Codex", 2.1, 74.0, 2),
        ]
        out = []
        for pid, (project, name, kind, label, cpu, rss, procs) in enumerate(
                specs, start=4100):
            info = ProcInfo(pid, name, kind, label)
            info.cwd = (f"{DEMO_USER_ROOT}\\{project}" if project
                        else r"C:\Users\dev\AppData\Local\Programs\Microsoft VS Code")
            info.create_time = 1_780_000_000.0
            info.sample = ResourceSample(cpu_percent=cpu, rss_mb=rss,
                                         threads=procs * 9, proc_count=procs,
                                         read_mb=cpu * 12, write_mb=cpu * 4)
            out.append(info)
        self.processes = out
        return out

    # -- helpers -----------------------------------------------------------
    @staticmethod
    def _anchor(rows: list[dict], end: datetime) -> None:
        """Shift every timestamp so the newest entry lands on ``end``.

        Timestamps are generated forward with random gaps, so the finishing time
        is not known in advance. Anchoring at the start instead left the last
        entry minutes in the past and every "live" demo agent read as stalled --
        the state machine treats a session untouched for three minutes as
        stalled, and it was right to.
        """
        stamps = [r["timestamp"] for r in rows if r.get("timestamp")]
        if not stamps:
            return
        newest = max(
            datetime.fromisoformat(t.replace("Z", "+00:00")) for t in stamps)
        shift = end - newest
        for row in rows:
            if row.get("timestamp"):
                moved = datetime.fromisoformat(
                    row["timestamp"].replace("Z", "+00:00")) + shift
                row["timestamp"] = _iso(moved)
                payload = row.get("payload")
                if isinstance(payload, dict) and payload.get("timestamp"):
                    payload["timestamp"] = _iso(moved)

    @staticmethod
    def _write(path: Path, rows: list[dict]) -> None:
        with open(path, "w", encoding="utf-8", newline="") as fh:
            for row in rows:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")

    def populate(self) -> "DemoWorkspace":
        """A believable spread: a couple of busy agents, one blocked, history."""
        self.write_claude_session(
            "web-api", "main", model="claude-opus-5", turns=6,
            ended_minutes_ago=0.05, state="tool",
            title="Add pagination to the orders endpoint", subagents=2)
        self.write_claude_session(
            "billing-service", "feat/invoices", model="claude-opus-5", turns=4,
            ended_minutes_ago=0.1, state="thinking",
            title="Reconcile invoice rounding")
        self.write_claude_session(
            "data-pipeline", "refactor/loader", model="claude-sonnet-5", turns=3,
            ended_minutes_ago=9.0, state="waiting", title="Split the loader module")
        self.write_claude_session(
            "docs-site", "main", model="claude-haiku-4-5", turns=2,
            ended_minutes_ago=140.0, state="waiting")
        # Enough history for the 48-hour charts and the by-project/by-model
        # breakdowns to look like a real week of work rather than a stub.
        for project, branch in PROJECTS:
            for _ in range(self.rng.randint(3, 6)):
                self.write_claude_session(
                    project, branch, model=self.rng.choice(CLAUDE_MODELS),
                    turns=self.rng.randint(4, 12),
                    ended_minutes_ago=self.rng.uniform(90, 2800),
                    subagents=self.rng.randint(0, 3))

        self.write_codex_session("mobile-client", model="gpt-5.3-codex", turns=4,
                                 ended_minutes_ago=1.0, state="tool")
        self.write_codex_session("infra-terraform", model="gpt-5.4", turns=3,
                                 ended_minutes_ago=25.0)
        for project, _ in PROJECTS:
            for _ in range(self.rng.randint(1, 3)):
                self.write_codex_session(
                    project, model=self.rng.choice(CODEX_MODELS),
                    turns=self.rng.randint(3, 8),
                    ended_minutes_ago=self.rng.uniform(120, 2700))
        self.build_processes()
        return self
