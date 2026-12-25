"""Tests for prompt-caching-aware cost modeling (S3)."""

import pytest
from providers import PROVIDERS
from pricing import estimate_all_providers, CostEstimate
from router import route


ALL_KEYS = {p: "k" for p in PROVIDERS}


def _est(pid, tier, inp, out, cached):
    prov = PROVIDERS[pid]
    return CostEstimate.compute(pid, prov, prov.model_for(tier), tier, inp, out, ALL_KEYS, cached)


# ─── cost model ───────────────────────────────────────────────────────────────

def test_no_cached_tokens_matches_plain_input():
    e = _est("deepseek", "tier_balanced", 1000, 500, 0)
    prov = PROVIDERS["deepseek"].model_for("tier_balanced")
    expected_in = (1000 / 1_000_000) * prov.input_price_per_1m
    assert abs(e.input_cost_usd - expected_in) < 1e-9


def test_cached_tokens_cheaper_for_cache_provider():
    plain = _est("deepseek", "tier_balanced", 10000, 100, 0)
    cached = _est("deepseek", "tier_balanced", 10000, 100, 9000)
    assert cached.total_cost_usd < plain.total_cost_usd
    assert cached.cache_supported is True
    assert cached.cached_input_tokens == 9000


def test_cache_provider_splits_fresh_and_cached():
    m = PROVIDERS["deepseek"].model_for("tier_balanced")
    e = _est("deepseek", "tier_balanced", 10000, 0, 4000)
    fresh = (6000 / 1_000_000) * m.input_price_per_1m
    cachd = (4000 / 1_000_000) * m.cached_input_price_per_1m
    assert abs(e.input_cost_usd - (fresh + cachd)) < 1e-9


def test_non_cache_provider_bills_cached_at_full_rate():
    # qwen-flash has no cache price modelled → cached tokens cost the same as fresh.
    plain = _est("qwen", "tier_fast", 10000, 100, 0)
    cached = _est("qwen", "tier_fast", 10000, 100, 9000)
    assert cached.input_cost_usd == plain.input_cost_usd
    assert cached.cache_supported is False


def test_openai_cache_now_cheaper():
    # SC1e: OpenAI cache-read is modelled (gpt-6-luna 0.01), so cached tokens are cheaper.
    plain = _est("openai", "tier_fast", 10000, 100, 0)
    cached = _est("openai", "tier_fast", 10000, 100, 9000)
    assert cached.cache_supported is True
    m = PROVIDERS["openai"].model_for("tier_fast")
    expected = (1000 / 1_000_000) * m.input_price_per_1m + (9000 / 1_000_000) * m.cached_input_price_per_1m
    assert abs(cached.input_cost_usd - expected) < 1e-12
    assert cached.input_cost_usd < plain.input_cost_usd


def test_cached_capped_at_input_tokens():
    # Asking for more cached than input must not go negative / overcount.
    e = _est("deepseek", "tier_fast", 1000, 10, 5000)
    assert e.cached_input_tokens == 1000   # capped


def test_cache_supported_flag_reported():
    # Providers with a verified cache-read rate in the table (SC1, 2026-09-05):
    assert _est("anthropic", "tier_fast", 100, 10, 0).cache_supported is True
    assert _est("deepseek", "tier_fast", 100, 10, 0).cache_supported is True
    assert _est("gemini", "tier_fast", 100, 10, 0).cache_supported is True   # Gemini cache = 10% input
    # Groq gpt-oss cache from console.groq.com model pages (SC1d, 2026-11-14):
    assert _est("groq", "tier_fast", 100, 10, 0).cache_supported is True
    # OpenAI cache-read rates published on developers.openai.com (SC1e, 2026-11-14):
    assert _est("openai", "tier_fast", 100, 10, 0).cache_supported is True
    # Providers with no cache offering as modelled — cached tokens bill at full input rate:
    assert _est("qwen", "tier_fast", 100, 10, 0).cache_supported is False
    assert _est("qwen", "tier_balanced", 100, 10, 0).cache_supported is False


# ─── routing impact ───────────────────────────────────────────────────────────

def test_heavy_caching_can_flip_winner():
    # tier_fast at 200K input: Qwen (no cache modelled) wins with no cache;
    # DeepSeek's cache read flips it under heavy caching. This is the whole point of S3.
    no_cache = route(PROVIDERS, "tier_fast", 200000, 500, user_keys=ALL_KEYS,
                     health_aware=False, cached_input_tokens=0)
    heavy = route(PROVIDERS, "tier_fast", 200000, 500, user_keys=ALL_KEYS,
                  health_aware=False, cached_input_tokens=190000)
    assert no_cache.winner.provider_id == "qwen"
    assert heavy.winner.provider_id == "deepseek"


def test_cache_heavy_fast_luna_haiku_tie_breaks_to_anthropic():
    # gpt-6-luna and claude-haiku-5-5 are both 0.10/0.50, cache 0.01 (SC1e), so a
    # cache-heavy fast request is an exact tie; equal latency, so provider_id decides.
    # qwen3.7-flash (SC1g, 0.03/0.13, no cache rate) is cheaper still, even with
    # every cached token at its full input rate: 0.000365 vs 0.00044.
    d = route(PROVIDERS, "tier_fast", 10000, 500, user_keys=ALL_KEYS,
              health_aware=False, cached_input_tokens=9000)
    assert (d.winner.provider_id, d.winner.model_id, d.winner.total_cost_usd) == \
        ("qwen", "qwen3.7-flash", 0.000365)
    assert d.ranked_pool[:3] == ["qwen", "anthropic", "openai"]
    a = _est("anthropic", "tier_fast", 10000, 500, 9000)
    o = _est("openai", "tier_fast", 10000, 500, 9000)
    assert abs(a.total_cost_usd - o.total_cost_usd) < 1e-12


def test_caching_does_not_change_winner_when_zero():
    a = route(PROVIDERS, "tier_balanced", 5000, 1000, user_keys=ALL_KEYS, health_aware=False)
    b = route(PROVIDERS, "tier_balanced", 5000, 1000, user_keys=ALL_KEYS,
              health_aware=False, cached_input_tokens=0)
    assert a.winner.provider_id == b.winner.provider_id


def test_estimate_all_threads_cached():
    ests = estimate_all_providers(PROVIDERS, "tier_balanced", 1000, 100, ALL_KEYS, 500)
    ds = next(e for e in ests if e.provider_id == "deepseek")
    assert ds.cached_input_tokens == 500


def test_to_dict_carries_cache_fields():
    d = _est("anthropic", "tier_fast", 100, 10, 50).to_dict()
    assert d["cached_input_tokens"] == 50
    assert d["cache_supported"] is True
