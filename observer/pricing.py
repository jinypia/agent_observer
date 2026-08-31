"""Model price tables and cost estimation, for both LLMs in use here.

**Claude** rates are Anthropic first-party API rates in USD per million tokens,
current as of 2026-06-24 (source: the bundled ``claude-api`` skill's model
table). Bedrock and Vertex are partner-operated with separate pricing, so a cost
shown for a session that actually ran on a partner platform is approximate.

**Codex** rates are published in *credits* per million tokens rather than
dollars, at 25 credits per USD; the table below is transcribed from that
pricing and converted. In it the cached-input rate is exactly one tenth of the
input rate for every model -- the same ratio as ``CACHE_READ_MULT`` -- so both
providers share one cost function.

Both tables are point-in-time snapshots. Check them against current pricing
before trusting a figure, and see ``CODEX_CREDITS_PER_USD`` if the credit rate
changes.

Cache pricing multipliers on the model's base input rate: a 5-minute cache write
costs 1.25x, a 1-hour cache write 2.0x, and a cache read 0.1x.
"""
from __future__ import annotations

from typing import Optional

from .models import TokenUsage

# per-million-token rates: model id -> (input, output)
ANTHROPIC_PRICES: dict[str, tuple[float, float]] = {
    "claude-fable-5": (10.00, 50.00),
    "claude-mythos-5": (10.00, 50.00),
    "claude-opus-5": (5.00, 25.00),
    "claude-opus-4-8": (5.00, 25.00),
    "claude-opus-4-7": (5.00, 25.00),
    "claude-opus-4-6": (5.00, 25.00),
    "claude-sonnet-5": (2.00, 10.00),
    "claude-sonnet-4-6": (3.00, 15.00),
    "claude-haiku-4-5": (1.00, 5.00),
}

# How many credits one US dollar buys.
CODEX_CREDITS_PER_USD = 25.0

# Codex rates in CREDITS per million tokens:
# model -> (input, cached_input, output). Converted to USD below.
CODEX_CREDIT_RATES: dict[str, tuple[float, float, float]] = {
    "gpt-5.5": (125.00, 12.500, 750.0),
    "gpt-5.4": (62.50, 6.250, 375.0),
    "gpt-5.3-codex": (43.75, 4.375, 350.0),
    "gpt-5.2-codex": (43.75, 4.375, 350.0),
    "gpt-5.2": (43.75, 4.375, 350.0),
    "gpt-5.1-codex-max": (31.25, 3.125, 250.0),
    "gpt-5.1-codex-mini": (6.25, 0.625, 50.0),
}

CODEX_PRICES: dict[str, tuple[float, float]] = {
    model: (credits[0] / CODEX_CREDITS_PER_USD, credits[2] / CODEX_CREDITS_PER_USD)
    for model, credits in CODEX_CREDIT_RATES.items()
}

# Both tables, consulted in turn. Kept separate above so each stays traceable
# to its own provider.
PRICES: dict[str, tuple[float, float]] = {**ANTHROPIC_PRICES, **CODEX_PRICES}

# Fast mode (research preview) reprices Opus 5 / 4.8 at Fable-tier rates.
FAST_MODE_PRICES: dict[str, tuple[float, float]] = {
    "claude-opus-5": (10.00, 50.00),
    "claude-opus-4-8": (10.00, 50.00),
}

CACHE_WRITE_5M_MULT = 1.25
CACHE_WRITE_1H_MULT = 2.00
CACHE_READ_MULT = 0.10

# Server-side tool call pricing, USD per 1000 requests.
WEB_SEARCH_PER_1K = 10.00
WEB_FETCH_PER_1K = 0.00

_MTOK = 1_000_000.0


def provider_of(model: Optional[str]) -> str:
    """``anthropic`` | ``openai`` | ``unknown`` -- used to group the UI."""
    key = normalize_model(model) or ""
    if key.startswith("claude"):
        return "anthropic"
    if key.startswith("gpt") or key.startswith("codex") or key.startswith("o1"):
        return "openai"
    return "unknown"


def credits_for(usage: TokenUsage, model: Optional[str]) -> Optional[float]:
    """Codex credits for a usage bucket, or None for a non-Codex model.

    Non-cached input at the input rate, cached input at the cached rate, output
    at the output rate -- which is how Codex itself accounts for credits.
    """
    key = normalize_model(model)
    rates = CODEX_CREDIT_RATES.get(key or "")
    if rates is None:
        return None
    rate_in, rate_cached, rate_out = rates
    return (
        usage.input * rate_in
        + usage.cache_read * rate_cached
        + usage.output * rate_out
    ) / _MTOK


def normalize_model(model: Optional[str]) -> Optional[str]:
    """Strip suffixes Claude Code adds to the model id (``[1m]``, provider
    prefixes, date snapshots) so it matches the price table."""
    if not model:
        return None
    m = model.strip().lower()
    # "claude-opus-5[1m]" -> "claude-opus-5"
    if "[" in m:
        m = m.split("[", 1)[0]
    # "anthropic.claude-opus-5" / "us.anthropic.claude-opus-5"
    if ".claude-" in m:
        m = "claude-" + m.split(".claude-", 1)[1]
    # "claude-opus-4-5@20251101" (Vertex) -> "claude-opus-4-5"
    if "@" in m:
        m = m.split("@", 1)[0]
    if m in PRICES:
        return m
    # A dated snapshot we don't carry: drop a trailing -<8 digits>.
    parts = m.rsplit("-", 1)
    if len(parts) == 2 and parts[1].isdigit() and len(parts[1]) == 8 and parts[0] in PRICES:
        return parts[0]
    return m


def rates_for(model: Optional[str], fast: bool = False) -> Optional[tuple[float, float]]:
    """(input, output) USD per million tokens, or None if the model is unknown."""
    key = normalize_model(model)
    if not key:
        return None
    if fast and key in FAST_MODE_PRICES:
        return FAST_MODE_PRICES[key]
    return PRICES.get(key)


def estimate_cost(usage: TokenUsage, model: Optional[str], fast: bool = False) -> float:
    """Estimated USD for one usage bucket. Unknown models cost 0.0.

    Returning 0.0 rather than guessing keeps an unrecognised model from
    silently inflating a total; the UI flags it separately.
    """
    rates = rates_for(model, fast=fast)
    if rates is None:
        return 0.0
    rate_in, rate_out = rates
    cost = (
        usage.input * rate_in
        + usage.cache_write_5m * rate_in * CACHE_WRITE_5M_MULT
        + usage.cache_write_1h * rate_in * CACHE_WRITE_1H_MULT
        + usage.cache_read * rate_in * CACHE_READ_MULT
        + usage.output * rate_out
    ) / _MTOK
    cost += usage.web_search_requests * WEB_SEARCH_PER_1K / 1000.0
    cost += usage.web_fetch_requests * WEB_FETCH_PER_1K / 1000.0
    return cost


def is_known_model(model: Optional[str]) -> bool:
    return rates_for(model) is not None
