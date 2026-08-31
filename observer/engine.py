"""The polling engine: one ``poll()`` produces one Snapshot.

Deliberately Qt-free so it can be driven from a test or a script; the GUI wraps
it in a worker thread (``observer.ui.workers``).

Both primary runtimes -- Claude Code and Codex -- are first-class sources here
and are always scanned. Cold-start behaviour matters: a developer machine
accumulates hundreds of megabytes of session history, and indexing all of it
takes several seconds. Rather than block, each poll spends a bounded amount of
time on files it has not seen yet, newest first, alternating between sources so
neither starves. Live sessions therefore appear immediately and history fills in
over the next few polls.
"""
from __future__ import annotations

import time
from typing import Optional

from .collectors.claude_code import ClaudeCodeCollector
from .collectors.codex import CodexCollector
from .collectors.extra import OllamaCollector
from .collectors.processes import ProcessCollector
from .config import Config
from .index_store import IndexStore
from .models import AgentRecord, TokenUsage
from .notify import EventKind, EventWatcher, SlackSender, build_payload
from .paths import index_db_path
from .pricing import estimate_cost, provider_of
from .registry import Registry, Snapshot


class Engine:
    def __init__(self, config: Optional[Config] = None, store: Optional[IndexStore] = None):
        self.config = config or Config()
        self.store = store or IndexStore(index_db_path())
        self.claude = ClaudeCodeCollector(self.store)
        self.codex = CodexCollector(self.store)
        self.procs = ProcessCollector(roll_up_children=self.config.roll_up_children)
        self.registry = Registry(active_window=self.config.active_window_hours * 3600.0)
        self.ollama = OllamaCollector(self.config.ollama_url)

        self._seen: set[str] = set()          # session files folded in this run
        self.pending_files = 0                # not yet indexed (cold start)
        self.indexed_files = 0
        # Notifications live here rather than in the window on purpose: they
        # must keep working while the app is in the tray, and this keeps the
        # policy testable without Qt.
        self.events = EventWatcher(
            cooldown_seconds=self.config.slack_cooldown_seconds)
        self.slack = SlackSender(self.config.slack_webhook_url)

        self._hourly_cache: Optional[dict] = None
        self._hourly_rev = -1
        self._models_cache: Optional[dict] = None
        self._models_rev = -1

    @property
    def sources(self) -> tuple:
        """The transcript-backed collectors, in display priority order."""
        return (self.claude, self.codex)

    # -- indexing ----------------------------------------------------------
    def _scan_sessions(self) -> list[AgentRecord]:
        """Refresh known sessions, then spend the cold budget on new ones.

        The budget is enforced around the *parse*, not around building the
        worklist, and cold files are taken round-robin from each source so a
        large Claude backlog cannot starve Codex (or vice versa).
        """
        deadline = time.time() + max(0.05, self.config.cold_budget_seconds)
        recs: list[AgentRecord] = []
        cold_queues: list[tuple] = []

        for src in self.sources:
            known: list = []
            cold: list = []
            # list_sessions() is a cached walk carrying size/mtime from the
            # directory entry, so a steady-state poll performs no stat calls.
            for sf in src.list_sessions():
                (known if sf.key in self._seen else cold).append(sf)
            # Known files are cache hits and effectively free, and they are where
            # the live sessions are -- always refresh them, ignoring the budget.
            for sf in known:
                rec = src.refresh_record(sf)
                if rec is not None:
                    recs.append(rec)
            cold_queues.append((src, cold))

        skipped = 0
        cursor = 0
        remaining = sum(len(q) for _s, q in cold_queues)
        while remaining:
            src, queue = cold_queues[cursor % len(cold_queues)]
            cursor += 1
            if not queue:
                if all(not q for _s, q in cold_queues):
                    break
                continue
            # Always admit at least one cold file per poll so a slow machine
            # still makes forward progress through the backlog.
            if recs and time.time() >= deadline:
                skipped = remaining
                break
            sf = queue.pop(0)
            remaining -= 1
            rec = src.refresh_record(sf)
            self._seen.add(sf.key)
            if rec is not None:
                recs.append(rec)

        self.pending_files = skipped
        self.indexed_files = len(self._seen)
        return recs

    # -- polling -----------------------------------------------------------
    def poll(self) -> Snapshot:
        t0 = time.time()
        errors: list[str] = []

        procs = self.procs.scan()
        if self.procs.last_error:
            errors.append(self.procs.last_error)

        sessions = self._scan_sessions()
        for src in self.sources:
            if src.last_error:
                errors.append(src.last_error)

        agents = self.registry.correlate(sessions, procs)

        if self.config.enable_ollama:
            agents.extend(self.ollama.scan())
            if self.ollama.last_error:
                errors.append(self.ollama.last_error)

        agents.sort(key=lambda r: r.sort_key)

        totals = self.registry.totals_for(agents, hourly=self.merged_hourly())
        snap = Snapshot(
            ts=time.time(),
            agents=agents,
            system=self.procs.system_sample(),
            totals=totals,
            scan_ms=int((time.time() - t0) * 1000),
            errors=errors,
            indexing=self.pending_files > 0,
        )
        self.registry.push(snap)
        self._notify(snap)
        return snap

    # -- notifications -----------------------------------------------------
    def _notify(self, snap: Snapshot) -> None:
        """Emit Slack messages for the events this snapshot revealed.

        Always runs the watcher, even with Slack switched off, so that turning
        it on mid-session does not then announce a backlog of transitions that
        happened while nobody was listening.
        """
        cfg = self.config
        self.events.cooldown_seconds = float(cfg.slack_cooldown_seconds)
        events = self.events.observe(snap)
        if not cfg.slack_enabled or not events:
            return

        if self.slack.url != cfg.slack_webhook_url:
            self.slack.url = cfg.slack_webhook_url      # picked up from Settings

        wanted = set()
        if cfg.slack_notify_attention:
            wanted.add(EventKind.NEEDS_ATTENTION)
        if cfg.slack_notify_finished:
            wanted.add(EventKind.FINISHED)

        for event in events:
            if event.kind in wanted:
                self.slack.send(build_payload(event, cfg.slack_detail))

    # -- derived views -----------------------------------------------------
    def _all_aggregates(self):
        for src in self.sources:
            yield from src.aggregates().values()

    def _revision(self) -> int:
        """Sum of every source's aggregate revision -- changes only when a
        session log actually grows."""
        return sum(src.revision for src in self.sources)

    def merged_hourly(self) -> dict:
        """Token/cost totals per UTC hour, merged across every known session.

        Memoised on the sources' revision counters: this walks a few hundred
        aggregates, and in a steady state none of them have changed.
        """
        rev = self._revision()
        if self._hourly_cache is not None and self._hourly_rev == rev:
            return self._hourly_cache

        out: dict[str, list] = {}
        for agg in self._all_aggregates():
            for hour, (tokens, cost) in (agg.get("by_hour") or {}).items():
                slot = out.get(hour)
                if slot is None:
                    out[hour] = [int(tokens), float(cost)]
                else:
                    slot[0] += int(tokens)
                    slot[1] += float(cost)
        self._hourly_cache, self._hourly_rev = out, rev
        return out

    def model_breakdown(self) -> dict[str, dict]:
        """Token totals per model across every known session, both providers.

        Memoised on the revision counters like ``merged_hourly``.
        """
        rev = self._revision()
        if self._models_cache is not None and self._models_rev == rev:
            return self._models_cache
        merged: dict[str, TokenUsage] = {}
        for agg in self._all_aggregates():
            for model, usage in (agg.get("by_model") or {}).items():
                cur = merged.setdefault(model, TokenUsage())
                cur.add(TokenUsage.from_dict(usage))
        out = {
            model: {
                "tokens": u.total,
                "usage": u,
                "cost": estimate_cost(u, model),
                "provider": provider_of(model),
            }
            for model, u in sorted(merged.items(), key=lambda kv: -kv[1].total)
        }
        self._models_cache, self._models_rev = out, rev
        return out

    def provider_breakdown(self) -> dict[str, dict]:
        """Tokens and cost split by provider -- the headline comparison."""
        out: dict[str, dict] = {}
        for _model, v in self.model_breakdown().items():
            if not v["tokens"]:
                continue          # e.g. the placeholder "unknown" model key
            slot = out.setdefault(
                v["provider"], {"tokens": 0, "cost": 0.0, "models": 0})
            slot["tokens"] += v["tokens"]
            slot["cost"] += v["cost"]
            slot["models"] += 1
        return dict(sorted(out.items(), key=lambda kv: -kv[1]["tokens"]))

    def project_breakdown(self, agents: list[AgentRecord]) -> dict[str, dict]:
        out: dict[str, dict] = {}
        for a in agents:
            name = a.project or "(unknown)"
            slot = out.setdefault(name, {"tokens": 0, "cost": 0.0, "agents": 0})
            slot["tokens"] += a.tokens.total
            slot["cost"] += a.cost_usd
            slot["agents"] += 1
        return dict(sorted(out.items(), key=lambda kv: -kv[1]["tokens"]))

    def total_credits(self) -> float:
        """Codex credits across all sessions (Claude does not bill in credits)."""
        return sum(float(a.get("credits") or 0.0) for a in self.codex.aggregates().values())

    def detail_for(self, rec: AgentRecord) -> dict:
        """Everything the detail panel needs for one agent."""
        if not rec.source_path:
            return {"events": [], "agg": {}}
        src = self.codex if rec.kind == self.codex.kind else self.claude
        return {
            "events": src.events_for(rec.source_path),
            "agg": src.aggregate_for(rec.source_path),
        }

    def close(self) -> None:
        self.slack.stop()
        self.store.close()
