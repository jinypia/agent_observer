"""Optional collector for locally hosted models.

Disabled by default (see ``observer.config``) because it performs a local HTTP
request rather than reading files the agents already wrote. Codex is *not* here
-- it is a primary runtime alongside Claude Code and lives in
``observer.collectors.codex``.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from typing import Optional

from ..models import AgentRecord, AgentState

OLLAMA_DEFAULT_URL = "http://localhost:11434"


class OllamaCollector:
    """Lists models currently resident in a local Ollama server.

    ``/api/ps`` reports loaded models, their VRAM/RAM footprint and when they
    expire out of memory. There is no token telemetry, so these rows carry
    resource information only.
    """

    kind = "ollama-model"

    def __init__(self, base_url: str = OLLAMA_DEFAULT_URL, timeout: float = 1.5):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.last_error: Optional[str] = None

    def scan(self) -> list[AgentRecord]:
        try:
            with urllib.request.urlopen(f"{self.base_url}/api/ps", timeout=self.timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8", "replace"))
        except (urllib.error.URLError, OSError, ValueError, TimeoutError) as exc:
            self.last_error = f"ollama unreachable: {exc}"
            return []

        self.last_error = None
        out: list[AgentRecord] = []
        for m in payload.get("models") or []:
            name = m.get("name") or m.get("model") or "?"
            size_mb = float(m.get("size") or 0) / (1024.0 * 1024.0)
            vram_mb = float(m.get("size_vram") or 0) / (1024.0 * 1024.0)
            expires = m.get("expires_at")
            detail = "loaded"
            if expires:
                try:
                    dt = datetime.fromisoformat(str(expires).replace("Z", "+00:00"))
                    secs = (dt - datetime.now(timezone.utc)).total_seconds()
                    if secs > 0:
                        detail = f"unloads in {int(secs)}s"
                except ValueError:
                    pass
            rec = AgentRecord(
                key=f"{self.kind}:{name}",
                kind=self.kind,
                label=name,
                state=AgentState.IDLE,
                state_detail=detail,
                model=name,
                last_activity=time.time(),
                note="local model; no token telemetry exposed",
            )
            rec.resources.rss_mb = size_mb
            rec.resources.proc_count = 0
            rec.note = (
                f"resident {size_mb:,.0f} MB"
                + (f" ({vram_mb:,.0f} MB in VRAM)" if vram_mb else "")
            )
            out.append(rec)
        return out
