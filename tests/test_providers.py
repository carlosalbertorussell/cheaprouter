"""Tests for provider registry and BYOK key resolution."""

import os
from providers import (
    PROVIDERS, VALID_TIERS, resolve_api_key, configured_providers, get_provider
)


def test_eight_providers():
    assert len(PROVIDERS) == 8
    expected = {"anthropic", "openai", "gemini", "groq", "mistral", "deepseek", "qwen", "grok"}
    assert set(PROVIDERS.keys()) == expected


def test_every_provider_has_all_tiers():
    for pid, prov in PROVIDERS.items():
        assert set(prov.models.keys()) == VALID_TIERS, f"{pid} missing a tier"


def test_resolve_key_prefers_user_keys():
    key = resolve_api_key("anthropic", {"anthropic": "user-key"})
    assert key == "user-key"


def test_resolve_key_ignores_env_by_default(monkeypatch):
    # Default (HTTP / hosted): operator env keys never stand in for the caller's.
    import providers
    monkeypatch.setattr(providers, "_local_transport", False)
    monkeypatch.delenv("ARBITRAGE_ALLOW_ENV_KEYS", raising=False)
    monkeypatch.setenv("GROQ_API_KEY", "env-key")
    assert resolve_api_key("groq", {}) is None


def test_resolve_key_falls_back_to_env_when_allowed(monkeypatch):
    monkeypatch.setenv("ARBITRAGE_ALLOW_ENV_KEYS", "1")
    monkeypatch.setenv("GROQ_API_KEY", "env-key")
    key = resolve_api_key("groq", {})
    assert key == "env-key"


def test_resolve_key_user_overrides_env(monkeypatch):
    monkeypatch.setenv("ARBITRAGE_ALLOW_ENV_KEYS", "1")
    monkeypatch.setenv("GROQ_API_KEY", "env-key")
    key = resolve_api_key("groq", {"groq": "user-key"})
    assert key == "user-key"


def test_resolve_key_none_when_absent(monkeypatch):
    monkeypatch.delenv("MISTRAL_API_KEY", raising=False)
    assert resolve_api_key("mistral", {}) is None


def test_configured_providers_only_keyed():
    keys = {"openai": "k", "grok": "k"}
    configured = configured_providers(keys)
    assert set(configured.keys()) >= {"openai", "grok"}


def test_valid_pricing_positive():
    for prov in PROVIDERS.values():
        for model in (m for ms in prov.models.values() for m in ms):
            assert model.input_price_per_1m > 0
            assert model.output_price_per_1m > 0


def test_regions_valid():
    for prov in PROVIDERS.values():
        assert prov.region in ("us", "eu", "cn")


def test_protocols_valid():
    for prov in PROVIDERS.values():
        assert prov.protocol in ("anthropic", "openai", "gemini")


def test_get_provider():
    assert get_provider("grok").name == "xAI Grok"
    assert get_provider("nonexistent") is None


def test_groq_off_models_shut_down_2026_08_16():
    # SC1d: llama-3.1-8b-instant / llama-3.3-70b-versatile were shut down for
    # free and developer accounts (console.groq.com/docs/deprecations).
    ids = {m.model_id for ms in PROVIDERS["groq"].models.values() for m in ms}
    assert ids == {"openai/gpt-oss-20b", "openai/gpt-oss-120b"}
    assert PROVIDERS["groq"].model_for("tier_fast").model_id == "openai/gpt-oss-20b"
    for tier in ("tier_balanced", "tier_powerful"):
        m = PROVIDERS["groq"].model_for(tier)
        assert m.model_id == "openai/gpt-oss-120b"
        assert m.context_window == 131072
    # Prices are pinned in test_sc1f_groq_repriced_and_mistral_small_cache_dropped.


def test_sc1f_groq_repriced_and_mistral_small_cache_dropped():
    # SC1f (owner-checked 2026-12-08): Groq repriced on console.groq.com/docs/model/
    # openai/* - gpt-oss-20b 0.075/0.30/0.037 -> 0.17/0.36/0.09, gpt-oss-120b
    # 0.15/0.60/0.075 -> 0.33/0.71/0.17 (input/output/cached per 1M).
    fast = PROVIDERS["groq"].model_for("tier_fast")
    assert (fast.input_price_per_1m, fast.output_price_per_1m,
            fast.cached_input_price_per_1m) == (0.17, 0.36, 0.09)
    for tier in ("tier_balanced", "tier_powerful"):
        m = PROVIDERS["groq"].model_for(tier)
        assert (m.input_price_per_1m, m.output_price_per_1m,
                m.cached_input_price_per_1m) == (0.33, 0.71, 0.17)
    # Mistral Small 4's cached-input price now shows "-" on docs.mistral.ai, so no
    # cache rate is modelled: cached tokens bill at the full 0.15 input rate.
    small = PROVIDERS["mistral"].model_for("tier_fast")
    assert small.model_id == "mistral-small-latest"
    assert (small.input_price_per_1m, small.output_price_per_1m,
            small.cached_input_price_per_1m) == (0.15, 0.6, None)


def test_qwen_uses_singapore_endpoint():
    # SC1d: the table encodes Singapore prices; dashscope-intl is the Singapore
    # host, dashscope.aliyuncs.com is China (Beijing)
    # (alibabacloud.com/help/en/model-studio/base-url). client.py appends
    # /v1/chat/completions, giving the documented .../compatible-mode/v1 path.
    assert PROVIDERS["qwen"].base_url == "https://dashscope-intl.aliyuncs.com/compatible-mode"


def test_openai_cache_read_rates_modelled_sc1e():
    # SC1e (2026-11-14): developers.openai.com/api/docs/pricing publishes cache-read
    # rates; only cache-read is modelled (no cache-write). Prices unchanged.
    want = {"tier_fast": ("gpt-6-luna", 0.1, 0.5, 0.01),
            "tier_balanced": ("gpt-6.1-terra", 1.0, 5.0, 0.05),
            "tier_powerful": ("gpt-6.1-sol", 2.0, 10.0, 0.1)}
    for tier, row in want.items():
        m = PROVIDERS["openai"].model_for(tier)
        assert (m.model_id, m.input_price_per_1m, m.output_price_per_1m,
                m.cached_input_price_per_1m) == row


def test_context_windows_sc1e():
    # SC1e (2026-11-14), from each provider's model pages.
    want = {
        "anthropic": {"tier_fast": 1000000, "tier_balanced": 1000000, "tier_powerful": 1000000},
        "openai": {"tier_fast": 1050000, "tier_balanced": 1050000, "tier_powerful": 1050000},
        # Mistral Small 4 page says "256k"; 256000 is the conservative reading.
        "mistral": {"tier_fast": 256000, "tier_balanced": 1000000, "tier_powerful": 1000000},
        "grok": {"tier_fast": 1000000, "tier_balanced": 1000000, "tier_powerful": 500000},
        "gemini": {"tier_fast": 1048576, "tier_balanced": 1048576, "tier_powerful": 1048576},
    }
    for pid, tiers in want.items():
        for tier, ctx in tiers.items():
            assert PROVIDERS[pid].model_for(tier).context_window == ctx, (pid, tier)


def test_sc3b_models_owner_verified_2026_11_23():
    # SC3b: six models added beside the existing rows, which stay first and
    # unchanged. Prices (input, output, cache read) and context windows as the
    # owner checked them on the provider pricing pages on 2026-11-23.
    want = {
        ("anthropic", "tier_powerful"): [
            ("claude-opus-5-5", 4.0, 20.0, 0.2, 1000000),
            ("claude-fable-5-2", 8.0, 40.0, 0.2, 1000000)],
        ("openai", "tier_powerful"): [
            ("gpt-6.1-sol", 2.0, 10.0, 0.1, 1050000),
            ("gpt-6.2-sol", 2.0, 10.0, 0.1, 1050000),
            ("gpt-6.2-astra", 8.0, 40.0, 0.4, 1050000)],
        ("gemini", "tier_fast"): [
            ("gemini-3.1-flash-lite", 0.25, 1.5, 0.025, 1048576),
            ("gemini-3.5-flash-lite", 0.3, 2.5, 0.03, 1048576)],
        ("gemini", "tier_balanced"): [
            ("gemini-3.1-flash-lite", 0.25, 1.5, 0.025, 1048576),
            ("gemini-4-hydrogen", 1.5, 7.5, 0.075, 1048576)],
        ("gemini", "tier_powerful"): [
            ("gemini-3.1-pro-preview", 2.0, 12.0, 0.2, 1048576),
            ("gemini-4-neon", 3.0, 15.0, 0.15, 1048576)],
    }
    for (pid, tier), rows in want.items():
        got = [(m.model_id, m.input_price_per_1m, m.output_price_per_1m,
                m.cached_input_price_per_1m, m.context_window)
               for m in PROVIDERS[pid].models_for(tier)]
        assert got == rows, (pid, tier)
    # every other tier still lists one model
    multi = {(pid, tier) for pid, p in PROVIDERS.items()
             for tier, ms in p.models.items() if len(ms) > 1}
    assert multi == set(want)
    assert sum(len(ms) for p in PROVIDERS.values() for ms in p.models.values()) == 8 * 3 + 6


def test_sc3b_models_are_drift_checked_by_their_own_openrouter_ids():
    # SC3b: each list tier maps every model to its OpenRouter id (refresh.ids
    # {model_id: openrouter_id}); one-model tiers keep the plain string.
    from pricing_table import raw_table
    ids = {pid: p["refresh"].get("ids", {}) for pid, p in raw_table()["providers"].items()}
    assert ids["anthropic"]["tier_powerful"] == {
        "claude-opus-5-5": "anthropic/claude-opus-5.5",
        "claude-fable-5-2": "anthropic/claude-fable-5.2"}
    assert ids["openai"]["tier_powerful"] == {
        "gpt-6.1-sol": "openai/gpt-6.1-sol",
        "gpt-6.2-sol": "openai/gpt-6.2-sol",
        "gpt-6.2-astra": "openai/gpt-6.2-astra"}
    assert ids["gemini"]["tier_fast"] == {
        "gemini-3.1-flash-lite": "google/gemini-3.1-flash-lite",
        "gemini-3.5-flash-lite": "google/gemini-3.5-flash-lite"}
    assert ids["gemini"]["tier_balanced"] == {
        "gemini-3.1-flash-lite": "google/gemini-3.1-flash-lite",
        "gemini-4-hydrogen": "google/gemini-4-hydrogen"}
    assert ids["gemini"]["tier_powerful"] == {
        "gemini-3.1-pro-preview": "google/gemini-3.1-pro-preview",
        "gemini-4-neon": "google/gemini-4-neon"}
    assert isinstance(ids["anthropic"]["tier_fast"], str)


def test_mistral_refresh_ids_name_the_current_feed_models():
    # The undated ids (mistralai/mistral-small, mistralai/mistral-large) left the
    # OpenRouter feed or point at older models. Remapped 2026-11-28 to the models the
    # API aliases resolve to (notes.mistral), whose feed prices equal the table's.
    from pricing_table import raw_table
    ids = raw_table()["providers"]["mistral"]["refresh"]["ids"]
    assert ids == {"tier_fast": "mistralai/mistral-small-2603",
                   "tier_balanced": "mistralai/mistral-large-4-0",
                   "tier_powerful": "mistralai/mistral-large-4-0"}


def test_deepseek_drift_check_is_manual():
    # 2026-12-08: OpenRouter's DeepSeek entries carry third-party hosts' prices, not
    # DeepSeek's own, so the SC7 daily job raised false drift. DeepSeek is checked by
    # hand against its own pricing page, like Groq and Qwen.
    from pricing_table import raw_table
    refresh_cfg = raw_table()["providers"]["deepseek"]["refresh"]
    assert refresh_cfg["strategy"] == "manual"
    assert "ids" not in refresh_cfg
    assert set(refresh_cfg["sources"]) == {"tier_fast", "tier_balanced", "tier_powerful"}
    assert all(u == "https://api-docs.deepseek.com/quick_start/pricing"
               for u in refresh_cfg["sources"].values())


def test_deepseek_is_never_proposed_even_when_the_feed_disagrees(monkeypatch):
    # The exact feed values that raised the false drift on 2026-12-03..07.
    import refresh
    feed = {"data": [
        {"id": "deepseek/deepseek-v4.1-flash-1017",
         "pricing": {"prompt": "0.00000002", "completion": "0.0000002",
                     "input_cache_read": "0.000000001"}},
        {"id": "deepseek/deepseek-v4-pro",
         "pricing": {"prompt": "0.00000089", "completion": "0.0000015069",
                     "input_cache_read": "0.0000002"}},
    ]}
    monkeypatch.setattr(refresh, "_fetch_json", lambda url: feed)
    report = refresh.check_drift()
    deepseek = next(p for p in report["providers"] if p["provider_id"] == "deepseek")
    assert deepseek["status"] == "manual"
    assert not deepseek.get("changes")


def test_gpt_6_2_sol_ties_gpt_6_1_sol_and_the_older_id_ranks_first():
    # SC3b: same prices, so the ST6/SC3a tie-break (cost, latency, provider_id,
    # model_id) keeps gpt-6.1-sol first; gpt-6.2-sol is its same-price failover.
    from router import route
    d = route(PROVIDERS, "tier_powerful", 1000, 500, user_keys={"openai": "k"},
              health_aware=False)
    assert [e["model_id"] for e in d.ranked_entries] == ["gpt-6.1-sol", "gpt-6.2-sol",
                                                          "gpt-6.2-astra"]
    sol = {e.model_id: e.total_cost_usd for e in d.all_estimates if e.provider_id == "openai"}
    assert d.winner.model_id == "gpt-6.1-sol" and sol["gpt-6.1-sol"] == sol["gpt-6.2-sol"]
