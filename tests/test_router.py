"""Tests for the routing decision engine."""

import json
import pytest
from providers import PROVIDERS
from router import route


ALL_KEYS = {p: "test-key" for p in PROVIDERS}


def test_winner_is_cheapest_eligible():
    d = route(PROVIDERS, "tier_fast", 1000, 500, user_keys=ALL_KEYS)
    assert d.winner is not None
    # Winner cost must be <= every other eligible estimate
    eligible = [e for e in d.all_estimates if e.is_configured]
    assert d.winner.total_cost_usd == min(e.total_cost_usd for e in eligible)


def test_no_keys_means_no_winner():
    d = route(PROVIDERS, "tier_fast", 1000, 500, user_keys={})
    assert d.winner is None
    # one exclusion row per provider (SC3a review fix 4), even though Gemini
    # (SC3b) and Qwen (SC1g) list two fast models; each row names both in model_ids,
    # cheapest first (qwen3.7-flash undercuts qwen-flash at 1000/500)
    assert len(d.excluded) == len(PROVIDERS) == 8
    assert [x["provider_id"] for x in d.excluded if "model_ids" in x] == ["qwen", "gemini"]
    gem = next(x for x in d.excluded if x["provider_id"] == "gemini")
    assert gem["model_id"] == "gemini-3.1-flash-lite"
    assert gem["model_ids"] == ["gemini-3.1-flash-lite", "gemini-3.5-flash-lite"]
    qw = next(x for x in d.excluded if x["provider_id"] == "qwen")
    assert qw["model_id"] == "qwen3.7-flash"
    assert qw["model_ids"] == ["qwen3.7-flash", "qwen-flash"]


def test_partial_keys_limits_pool():
    keys = {"groq": "k", "deepseek": "k"}
    d = route(PROVIDERS, "tier_balanced", 5000, 1000, user_keys=keys)
    assert d.winner.provider_id in ("groq", "deepseek")


def test_latency_sensitive_excludes_cn():
    d = route(PROVIDERS, "tier_fast", 1000, 500, user_keys=ALL_KEYS, latency_sensitive=True)
    latency_excluded = [e["provider_id"] for e in d.excluded if "latency" in e["reason"]]
    assert "deepseek" in latency_excluded
    assert "qwen" in latency_excluded


def test_excluded_providers_respected():
    d = route(PROVIDERS, "tier_fast", 1000, 500, user_keys=ALL_KEYS,
              excluded_providers=["groq"])
    assert d.winner.provider_id != "groq"


def test_allowed_regions_filter():
    d = route(PROVIDERS, "tier_powerful", 10000, 2000, user_keys=ALL_KEYS,
              allowed_regions=["eu"])
    assert d.winner.region == "eu"


def test_savings_present_with_multiple_providers():
    from pricing import compute_savings
    d = route(PROVIDERS, "tier_balanced", 5000, 1000, user_keys=ALL_KEYS, health_aware=False)
    eligible = [e for e in d.all_estimates if e.provider_id in d.ranked_pool]
    priciest = max(eligible, key=lambda e: e.total_cost_usd)
    assert d.savings == compute_savings(d.winner, priciest)
    assert d.savings["saved_usd"] == round(priciest.total_cost_usd - d.winner.total_cost_usd, 8)
    assert d.savings["saved_usd"] > 0


def test_keys_never_leak_into_routing_output():
    secret_keys = {"anthropic": "sk-ant-SECRET123", "groq": "gsk_SECRET456"}
    d = route(PROVIDERS, "tier_fast", 1000, 500, user_keys=secret_keys)
    output = json.dumps(d.to_dict())
    assert "SECRET123" not in output
    assert "SECRET456" not in output


def test_invalid_tier_raises():
    with pytest.raises(ValueError):
        route(PROVIDERS, "bogus_tier", 1000, 500, user_keys=ALL_KEYS)
