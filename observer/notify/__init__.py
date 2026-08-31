"""Outbound notifications.

The only part of this app that talks to the network on its own initiative, so it
is off by default, opt-in per event, and never sends message or tool-result
content -- only the metadata already shown in the UI.
"""
from .events import AgentEvent, EventKind, EventWatcher, needs_attention
from .messages import build_payload, build_test_payload, build_text, redact
from .slack import SlackSender, looks_like_webhook

__all__ = [
    "AgentEvent", "EventKind", "EventWatcher", "needs_attention",
    "build_payload", "build_test_payload", "build_text", "redact",
    "SlackSender", "looks_like_webhook",
]
