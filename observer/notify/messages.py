"""Render an event as Slack message text.

Kept apart from the sending so it can be tested without a network, and so the
detail level -- which decides what leaves the machine -- is one small, readable
function rather than string building scattered through a transport.

Three levels, because the tradeoff is real: a Slack message lands on Slack's
servers and stays in a channel's history. ``full`` is the most actionable and the
most revealing; ``brief`` keeps the project name but never a path, branch or
session id; ``numbers`` identifies nothing at all.

Nothing here ever touches message or tool-result *content* -- only metadata the
app already displays.
"""
from __future__ import annotations

from typing import Optional

from ..ui import fmt
from .events import AgentEvent, EventKind

DETAIL_LEVELS = ("full", "brief", "numbers")

HEADINGS = {
    EventKind.NEEDS_ATTENTION: ":warning: *Agent needs attention*",
    EventKind.FINISHED: ":white_check_mark: *Agent finished a turn*",
}

TAILS = {
    EventKind.NEEDS_ATTENTION: "",
    EventKind.FINISHED: " — waiting for you",
}


def _usage_line(event: AgentEvent) -> str:
    agent = event.agent
    bits = [f"{fmt.tokens(agent.tokens.total)} tokens", fmt.money(agent.cost_usd)]
    if agent.credits:
        bits.append(f"{agent.credits:,.0f} credits")
    bits.append(f"{agent.turns} turns")
    bits.append(f"{agent.tool_calls} tools")
    return " · ".join(bits)


def _footer(event: AgentEvent) -> str:
    t = event.totals
    if t is None:
        return ""
    return (f"_{t.live_agents} live · today {fmt.tokens(t.tokens_today)} tokens"
            f" · {fmt.money(t.cost_today)}_")


def build_text(event: AgentEvent, detail: str = "full") -> str:
    """The message body. ``detail`` is one of DETAIL_LEVELS."""
    if detail not in DETAIL_LEVELS:
        detail = "full"
    agent = event.agent
    head = HEADINGS[event.kind] + TAILS[event.kind]
    # The reason is what makes "needs attention" actionable -- "permission
    # denied" and "stalled" want different responses. For "finished" it only
    # ever restates the tail, because the state detail of a waiting session is
    # "awaiting prompt", and "finished a turn - waiting for you - awaiting
    # prompt" says the same thing three times.
    if event.reason and event.kind is EventKind.NEEDS_ATTENTION:
        head += f" — {event.reason}"

    lines = [head]

    if detail == "numbers":
        t = event.totals
        if t is not None:
            counts = " · ".join(
                f"{n} {state}" for state, n in sorted(
                    t.by_state.items(), key=lambda kv: -kv[1]) if n)
            lines.append(counts)
        lines.append(_footer(event))
        return "\n".join(line for line in lines if line)

    if detail == "full":
        where = f"`{agent.cwd or agent.project or '?'}`"
        if agent.git_branch:
            where += f" ({agent.git_branch})"
        lines.append(where)
        if agent.label and agent.label != (agent.session_id or "")[:8]:
            lines.append(f'"{agent.label}"')
        meta = [fmt.model_short(agent.model)]
        if agent.effort:
            meta.append(agent.effort)
        if agent.session_id:
            meta.append(f"session {agent.session_id[:8]}")
        if agent.pid:
            meta.append(f"pid {agent.pid}")
        lines.append(" · ".join(meta))
    else:  # brief -- project name, but no path, branch or session id
        lines.append(f"*{agent.project or '?'}* · {fmt.model_short(agent.model)}")

    lines.append(_usage_line(event))
    lines.append(_footer(event))
    return "\n".join(line for line in lines if line)


def build_payload(event: AgentEvent, detail: str = "full") -> dict:
    """The JSON body for a Slack incoming webhook.

    ``text`` is set as well as blocks so the notification preview and any
    integration that ignores blocks still reads correctly.
    """
    text = build_text(event, detail)
    return {
        "text": text,
        "blocks": [
            {"type": "section",
             "text": {"type": "mrkdwn", "text": text}},
        ],
    }


def build_test_payload(app_version: str = "") -> dict:
    suffix = f" {app_version}" if app_version else ""
    text = (f":satellite_antenna: *Agent Observer{suffix}* — Slack notifications "
            "are working.\nYou will get a message when an agent needs you, and "
            "when one finishes a turn.")
    return {"text": text,
            "blocks": [{"type": "section",
                        "text": {"type": "mrkdwn", "text": text}}]}


def redact(url: Optional[str]) -> str:
    """A webhook URL is a credential. Never log or display it whole."""
    if not url:
        return "(not set)"
    tail = url.rstrip("/").rsplit("/", 1)[-1]
    return f"…/{tail[:4]}…" if tail else "(set)"
