"""Human-readable formatting helpers used across the UI."""
from __future__ import annotations

from typing import Optional


def tokens(n: Optional[float]) -> str:
    n = float(n or 0)
    if n >= 1_000_000_000:
        return f"{n / 1_000_000_000:.2f}B"
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}k"
    return f"{n:.0f}"


def money(v: Optional[float], places: int = 2) -> str:
    v = float(v or 0.0)
    if v >= 10_000:
        return f"${v:,.0f}"
    return f"${v:,.{places}f}"


def mb(v: Optional[float]) -> str:
    v = float(v or 0.0)
    if v >= 1024:
        return f"{v / 1024:.1f} GB"
    return f"{v:.0f} MB"


def pct(v: Optional[float], places: int = 1) -> str:
    return f"{float(v or 0.0):.{places}f}%"


def duration(seconds: Optional[float]) -> str:
    s = float(seconds or 0.0)
    if s <= 0:
        return "-"
    if s == float("inf"):
        return "-"
    if s < 60:
        return f"{int(s)}s"
    if s < 3600:
        return f"{int(s // 60)}m {int(s % 60)}s"
    if s < 86400:
        return f"{int(s // 3600)}h {int((s % 3600) // 60)}m"
    return f"{int(s // 86400)}d {int((s % 86400) // 3600)}h"


def ago(seconds: Optional[float]) -> str:
    s = float(seconds or 0.0)
    if s == float("inf"):
        return "never"
    if s < 2:
        return "now"
    return duration(s) + " ago"


def rate(tok_per_sec: Optional[float]) -> str:
    v = float(tok_per_sec or 0.0)
    if v <= 0:
        return "-"
    if v >= 1000:
        return f"{v / 1000:.1f}k tok/s"
    return f"{v:.0f} tok/s"


def model_short(model: Optional[str]) -> str:
    """Compact model name for a table cell.

    ``claude-opus-5`` -> ``Opus 5``, ``gpt-5.3-codex`` -> ``GPT-5.3 codex``.
    Anything unrecognised passes through unchanged rather than being mangled.
    """
    if not model:
        return "-"
    m = model.strip()
    # "claude-opus-5[1m]" is the same model as "claude-opus-5"; the Context
    # column already reports the window, so the suffix is noise in a cell.
    if "[" in m:
        m = m.split("[", 1)[0]

    def drop_date(parts: list[str]) -> list[str]:
        # Trailing 8-digit date snapshots add nothing in a table cell.
        if parts and len(parts[-1]) == 8 and parts[-1].isdigit():
            return parts[:-1]
        return parts

    if m.lower().startswith("gpt"):
        parts = drop_date(m.split("-"))
        version = parts[1] if len(parts) > 1 else ""
        suffix = " ".join(parts[2:])
        head = f"GPT-{version}" if version else "GPT"
        return f"{head} {suffix}".strip()

    if m.startswith("claude-"):
        parts = drop_date(m[len("claude-"):].split("-"))
        if not parts:
            return "Claude"
        family = parts[0].capitalize()
        rest = parts[1:]
        return f"{family} {'.'.join(rest)}" if rest else family

    return m


def path_tail(p: Optional[str], parts: int = 2) -> str:
    if not p:
        return "-"
    chunks = str(p).replace("/", "\\").rstrip("\\").split("\\")
    return "\\".join(chunks[-parts:]) if len(chunks) > parts else str(p)
