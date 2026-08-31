"""User-editable settings, persisted next to the index cache."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, fields
from typing import Any, Optional

from . import paths


@dataclass
class Config:
    # Three cadences. The observer must not tax the machine it is watching, so
    # it only polls quickly when there is something changing *and* someone
    # looking at it.
    poll_interval_ms: int = 2000        # an agent is actively working
    idle_interval_ms: int = 8000        # visible, but nothing is working
    mini_interval_ms: int = 4000        # mini strip only -- still wants to look live
    hidden_interval_ms: int = 20000     # minimised or hidden to the tray
    # Wall-clock budget for indexing not-yet-seen transcripts per poll. Keeps
    # the very first run responsive instead of blocking on ~490 MB of history.
    cold_budget_seconds: float = 1.5
    roll_up_children: bool = True
    show_ended: bool = False
    active_window_hours: float = 24.0

    # Claude Code and Codex are both primary runtimes and always collected.
    # Ollama is off by default because it polls a local HTTP endpoint rather
    # than reading session files the agents already wrote.
    enable_ollama: bool = False
    ollama_url: str = "http://localhost:11434"

    chart_window_minutes: float = 10.0

    # Slack notifications. Off by default: this is the only feature that sends
    # anything off the machine on its own initiative. Only the two events worth
    # interrupting for, and only metadata the UI already shows -- never message
    # or tool-result content.
    #
    # NOTE: slack_webhook_url is a credential. It lives in this file, which sits
    # in %LOCALAPPDATA% and is covered by .gitignore; it is never logged or
    # displayed in full (see notify.messages.redact).
    slack_enabled: bool = False
    slack_webhook_url: str = ""
    slack_notify_attention: bool = True     # blocked, or stalled mid-tool
    slack_notify_finished: bool = True      # turn ended, waiting for you
    slack_detail: str = "full"              # full | brief | numbers
    slack_cooldown_seconds: float = 300.0   # per agent, per event kind

    # Mini mode. ``mini_docked`` is the user's intent, kept even when the
    # taskbar cannot be used at that moment; ``mini_pos`` is only consulted for
    # an undocked strip.
    # Auto-shrink to the strip when the window is buried behind other windows.
    # The observer is a glance-at-it app: if you cannot see it, the strip is a
    # better place for it than a full window nobody is looking at.
    auto_mini_when_obscured: bool = True
    # Minimise once less than this fraction of the window is actually visible.
    auto_mini_visible_fraction: float = 0.20
    # ...and only after it has stayed that way this long, so alt-tabbing past it
    # or a momentary overlap does not shrink it out from under you.
    auto_mini_grace_seconds: float = 4.0
    # How often to measure visibility. Only runs while the full window is on
    # screen and unfocused; each measurement costs ~2 ms.
    auto_mini_check_ms: int = 1500

    mini_docked: bool = True
    mini_pos: Optional[list] = None     # [x, y] in logical pixels
    start_in_mini: bool = False

    @classmethod
    def load(cls) -> "Config":
        path = paths.cache_dir() / "config.json"
        if not path.exists():
            return cls()
        try:
            data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls()
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})

    def save(self) -> None:
        path = paths.cache_dir() / "config.json"
        try:
            path.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")
        except OSError:
            pass                                  # settings are a convenience
