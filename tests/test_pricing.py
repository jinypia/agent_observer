"""Cost arithmetic. Rates come from the bundled claude-api model table."""
from __future__ import annotations

import pytest

from observer.models import TokenUsage
from observer.pricing import (
    CACHE_READ_MULT,
    CACHE_WRITE_1H_MULT,
    CACHE_WRITE_5M_MULT,
    estimate_cost,
    is_known_model,
    normalize_model,
    rates_for,
)


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("claude-opus-5", "claude-opus-5"),
        ("claude-opus-5[1m]", "claude-opus-5"),            # Claude Code's context suffix
        ("anthropic.claude-opus-5", "claude-opus-5"),      # Bedrock prefix
        ("us.anthropic.claude-sonnet-5", "claude-sonnet-5"),
        ("claude-haiku-4-5-20251001", "claude-haiku-4-5"),  # dated snapshot
        ("CLAUDE-OPUS-5", "claude-opus-5"),
    ],
)
def test_normalize_model(raw, expected):
    assert normalize_model(raw) == expected
    assert is_known_model(raw)


def test_unknown_models_are_not_guessed():
    assert rates_for("<synthetic>") is None
    assert rates_for("some-local-llm") is None
    assert not is_known_model(None)
    # An unrecognised model must contribute nothing rather than a fabricated cost.
    assert estimate_cost(TokenUsage(input=1_000_000, output=1_000_000), "<synthetic>") == 0.0


def test_output_and_input_rates():
    # Opus 5: $5 in / $25 out per Mtok.
    assert estimate_cost(TokenUsage(input=1_000_000), "claude-opus-5") == pytest.approx(5.0)
    assert estimate_cost(TokenUsage(output=1_000_000), "claude-opus-5") == pytest.approx(25.0)
    # Sonnet 5: $2 / $10.
    assert estimate_cost(TokenUsage(input=1_000_000), "claude-sonnet-5") == pytest.approx(2.0)
    assert estimate_cost(TokenUsage(output=1_000_000), "claude-sonnet-5") == pytest.approx(10.0)


def test_cache_multipliers_apply_to_the_input_rate():
    m = 1_000_000
    base = 5.0                                     # Opus 5 input rate
    assert estimate_cost(TokenUsage(cache_write_5m=m), "claude-opus-5") == pytest.approx(
        base * CACHE_WRITE_5M_MULT)
    assert estimate_cost(TokenUsage(cache_write_1h=m), "claude-opus-5") == pytest.approx(
        base * CACHE_WRITE_1H_MULT)
    assert estimate_cost(TokenUsage(cache_read=m), "claude-opus-5") == pytest.approx(
        base * CACHE_READ_MULT)
    # Cache reads are the cheap bucket; that ordering is the whole point.
    assert CACHE_READ_MULT < 1.0 < CACHE_WRITE_5M_MULT < CACHE_WRITE_1H_MULT


def test_thinking_tokens_are_not_billed_twice():
    """thinking_tokens is a subset of output_tokens, reported for insight only."""
    with_thinking = TokenUsage(output=1000, thinking=800)
    without = TokenUsage(output=1000)
    assert estimate_cost(with_thinking, "claude-opus-5") == estimate_cost(
        without, "claude-opus-5")


def test_fast_mode_reprices_opus_5():
    u = TokenUsage(output=1_000_000)
    assert estimate_cost(u, "claude-opus-5") == pytest.approx(25.0)
    assert estimate_cost(u, "claude-opus-5", fast=True) == pytest.approx(50.0)
    # Sonnet has no fast tier, so the flag must not change anything.
    assert estimate_cost(u, "claude-sonnet-5", fast=True) == pytest.approx(10.0)


def test_real_transcript_turn():
    """A turn taken verbatim from a live Claude Code transcript."""
    u = TokenUsage(input=2, output=781, cache_write_1h=11_439, cache_read=19_658)
    # 2*5 + 11439*5*2 + 19658*5*0.1 + 781*25, all per million
    expected = (2 * 5 + 11_439 * 10 + 19_658 * 0.5 + 781 * 25) / 1_000_000
    assert estimate_cost(u, "claude-opus-5") == pytest.approx(expected)


def test_token_totals():
    u = TokenUsage(input=1, output=2, cache_write_5m=4, cache_write_1h=8, cache_read=16)
    assert u.total == 31
    assert u.context_tokens == 29          # everything read as prompt, excludes output
    assert (u + u).total == 62
